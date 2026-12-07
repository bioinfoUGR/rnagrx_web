import fcntl
import io
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from jobs.models import Job
from jobs.registry import Tool, register
from jobs.running import INTERRUPTED, fail_interrupted, is_alive, lock_path
from jobs.tasks import run_job

SEEN = {}


def watching_runner(job, directory: Path, log):
    """Records what a checker would see while the job runs."""
    SEEN["alive"] = is_alive(job)
    SEEN["status"] = Job.objects.get(pk=job.pk).status
    SEEN["failed_now"] = fail_interrupted()
    return []


register(Tool(app="testrun", key="watch", label="Watch", title="Watching tool", description="",
              runner="jobs.tests.test_running.watching_runner"))


class HeldBy:
    """Hold a job's run lock as if another worker process ran it (flock locks belong to the open file)."""

    def __init__(self, job):
        self.path = lock_path(job)

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "a")
        fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return self

    def __exit__(self, *exc):
        self.fh.close()


def dead_lock(job):
    """The lock file a killed worker leaves behind: present, nobody holds it."""
    path = lock_path(job)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


class RunLockTests(TestCase):
    def test_lock_held_while_running_and_removed_after(self):
        job = Job.objects.create(app="testrun", tool="watch")
        SEEN.clear()
        run_job(job.pk)
        self.assertEqual(SEEN, {"alive": True, "status": Job.RUNNING, "failed_now": 0})
        job.refresh_from_db()
        self.assertEqual(job.status, Job.DONE)
        self.assertFalse(lock_path(job).exists())
        self.assertIsNone(is_alive(job))

    def test_second_delivery_does_not_run_again(self):
        job = Job.objects.create(app="testrun", tool="watch")
        with HeldBy(job):  # another worker got the lock first
            run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, Job.QUEUED)
        Job.objects.filter(pk=job.pk).update(status=Job.RUNNING)
        with HeldBy(job):
            run_job(job.pk)
            self.assertEqual(Job.objects.get(pk=job.pk).status, Job.RUNNING)

    def test_dead_worker_is_detected(self):
        job = Job.objects.create(app="testapp", tool="ok", status=Job.RUNNING)
        job.directory().mkdir(parents=True, exist_ok=True)
        with HeldBy(job):
            self.assertTrue(is_alive(job))
            self.assertEqual(fail_interrupted(), 0)
        self.assertFalse(is_alive(job))  # the holder is gone, the file stays
        self.assertEqual(fail_interrupted(), 1)
        job.refresh_from_db()
        self.assertEqual((job.status, job.message), (Job.FAILED, INTERRUPTED))
        self.assertIsNotNone(job.finished_at)
        self.assertIn(INTERRUPTED, (job.directory() / "job.log").read_text())
        self.assertFalse(lock_path(job).exists())

    def test_running_without_lock_file_is_left_alone(self):
        job = Job.objects.create(app="testapp", tool="ok", status=Job.RUNNING)  # e.g. started by older code
        self.assertIsNone(is_alive(job))
        self.assertEqual(fail_interrupted(), 0)
        self.assertEqual(Job.objects.get(pk=job.pk).status, Job.RUNNING)

    def test_job_that_just_finished_is_not_failed(self):
        job = Job.objects.create(app="testapp", tool="ok", status=Job.RUNNING)
        dead_lock(job)
        Job.objects.filter(pk=job.pk).update(status=Job.DONE)  # finished after `job` was read
        self.assertEqual(fail_interrupted([job]), 0)
        self.assertEqual(Job.objects.get(pk=job.pk).status, Job.DONE)

    def test_job_page_shows_interrupted_job_as_failed(self):
        job = Job.objects.create(app="misra", tool="matrix", status=Job.RUNNING)
        dead_lock(job)
        response = self.client.get(reverse("misra:job", args=[job.slug]))
        self.assertContains(response, INTERRUPTED)
        self.assertNotContains(response, 'hx-trigger="every 3s"')
        self.assertEqual(Job.objects.get(pk=job.pk).status, Job.FAILED)

    def test_cleanup_and_status_commands(self):
        dead = Job.objects.create(app="testapp", tool="ok", status=Job.RUNNING)
        dead_lock(dead)
        alive = Job.objects.create(app="testapp", tool="ok", status=Job.RUNNING)
        Job.objects.create(app="testapp", tool="ok")  # waiting
        done = Job.objects.create(app="testapp", tool="ok", status=Job.DONE)
        dead_lock(done)  # stale lock file of a finished job
        with HeldBy(alive):
            out = io.StringIO()
            call_command("jobs_status", stdout=out)
            text = out.getvalue()
            self.assertIn(f"{dead.slug}  testapp/ok", text)
            self.assertIn("DEAD (worker gone)", text)
            self.assertIn("2 running, 1 waiting", text)
            self.assertIn("BUSY, a restart kills 1 job(s)", text)
            call_command("jobs_cleanup", stdout=io.StringIO())
            self.assertEqual(Job.objects.get(pk=dead.pk).status, Job.FAILED)
            self.assertEqual(Job.objects.get(pk=alive.pk).status, Job.RUNNING)
            self.assertFalse(lock_path(done).exists())
            self.assertTrue(lock_path(alive).exists())
        out = io.StringIO()
        Job.objects.filter(pk=alive.pk).update(status=Job.DONE)
        call_command("jobs_status", stdout=out)
        self.assertIn("rnagrx_celery: idle, safe to restart", out.getvalue())
