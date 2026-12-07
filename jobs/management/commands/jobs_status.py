"""What the Celery workers are doing right now; run it before restarting a worker (deploy/README.md)."""
from django.core.management.base import BaseCommand
from django.utils import timezone

from jobs.datasets import transfer_running
from jobs.models import DataFile, Job
from jobs.running import is_alive


class Command(BaseCommand):
    help = ("List waiting and running jobs (worker rnagrx_celery) and dataset transfers (worker "
            "rnagrx_celery_transfer). Restarting a worker kills what it is running.")

    def handle(self, *args, **opts):
        now = timezone.now()
        running = Job.objects.filter(status=Job.RUNNING).order_by("started_at")
        queued = Job.objects.filter(status=Job.QUEUED).order_by("created_at")
        transfers = DataFile.objects.filter(status__in=[DataFile.TRANSFERRING, DataFile.UNPACKING]) \
            .select_related("dataset")
        state = {True: "running", False: "DEAD (worker gone)", None: "running? (no run lock)"}
        busy_jobs = busy_transfers = 0
        self.stdout.write(f"rnagrx_celery: {running.count()} running, {queued.count()} waiting")
        for job in running:
            alive = is_alive(job)
            busy_jobs += alive is not False
            minutes = (now - job.started_at).total_seconds() / 60 if job.started_at else 0
            self.stdout.write(f"  {job.slug}  {job.app}/{job.tool}  {job.n_items} items  "
                              f"{minutes:.0f} min  {state[alive]}")
        for job in queued:
            self.stdout.write(f"  {job.slug}  {job.app}/{job.tool}  waiting since {timezone.localtime(job.created_at):%d.%m %H:%M}")
        self.stdout.write(f"rnagrx_celery_transfer: {transfers.count()} transfers")
        for df in transfers:
            alive = transfer_running(df)
            busy_transfers += alive
            self.stdout.write(f"  dataset {df.dataset.slug}  {df.name}  {df.get_status_display()}  "
                              f"{'active' if alive else 'not active (waits for redelivery or cleanup)'}")
        self.stdout.write("")
        self.stdout.write(f"rnagrx_celery: {'BUSY, a restart kills ' + str(busy_jobs) + ' job(s)' if busy_jobs else 'idle, safe to restart'}")
        self.stdout.write(f"rnagrx_celery_transfer: {'BUSY, ' + str(busy_transfers) + ' transfer(s) start again after a restart' if busy_transfers else 'idle, safe to restart'}")
