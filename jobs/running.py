"""Which jobs are really running: a lock held by the worker process for as long as it runs the job.

The worker that runs a job holds an flock on JOB_DIR/.locks/<slug>.lock (taken before the job is marked
running, released after it is marked done/failed; the file is then removed). The kernel releases the lock
when the process dies, so a job that is 'running' in the database while nobody holds its lock was killed:
by a restart of the Celery worker (supervisor stops the whole process group, sRNAbench included), an
out-of-memory kill or a crash. Such jobs are marked failed by fail_interrupted(), which is called when a
worker starts (config/celery.py), when the job page is shown and by jobs_cleanup.

A 'running' job without a lock file (started before this mechanism, 2026-12-07) is left alone; jobs_cleanup
fails it after two days. The web server and the workers must run on the same machine (JOB_DIR is on a local
disk), or JOB_DIR must be on a file system with shared flock.
"""
import contextlib
import fcntl
import logging
import os
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from .models import Job

log = logging.getLogger(__name__)

LOCK_DIR = ".locks"
INTERRUPTED = "The job was interrupted (server restart or crash). Please submit it again."


def lock_path(job: Job) -> Path:
    return Path(settings.JOB_DIR) / LOCK_DIR / f"{job.slug}.lock"


@contextlib.contextmanager
def run_lock(job: Job):
    """Yield True while this process holds the job's run lock; False if another process holds it."""
    path = lock_path(job)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            path.unlink(missing_ok=True)  # before unlocking: a later check finds no file, not a free lock
            fcntl.flock(fh, fcntl.LOCK_UN)


def is_alive(job: Job) -> bool | None:
    """True: a process holds the job's lock. False: the lock file exists but nobody holds it (the worker died).
    None: no lock file (the job is not running, or was started before run locks existed)."""
    try:
        fd = os.open(lock_path(job), os.O_RDONLY)
    except FileNotFoundError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)  # also releases a lock taken just now
    return False


def fail_interrupted(jobs=None) -> int:
    """Mark the running jobs (default: all) whose worker died as failed; returns how many."""
    if jobs is None:
        jobs = Job.objects.filter(status=Job.RUNNING)
    n = 0
    for job in jobs:
        if job.status != Job.RUNNING or is_alive(job) is not False:
            continue
        now = timezone.now()
        # only if still running: the worker may have finished between the check and now
        if Job.objects.filter(pk=job.pk, status=Job.RUNNING).update(status=Job.FAILED, message=INTERRUPTED,
                                                                     finished_at=now):
            lock_path(job).unlink(missing_ok=True)
            try:
                with open(job.directory() / "job.log", "a") as fh:
                    fh.write(f"{timezone.localtime(now):%H:%M:%S}  FAILED: {INTERRUPTED}\n")
            except OSError:
                pass
            job.status, job.message, job.finished_at = Job.FAILED, INTERRUPTED, now
            log.warning("job %s: worker gone, marked failed", job.slug)
            n += 1
    return n
