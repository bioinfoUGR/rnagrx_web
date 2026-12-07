import logging
import os

from celery import Celery
from celery.signals import worker_ready

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("rnagrx")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@worker_ready.connect
def _fail_interrupted_jobs(**kwargs):
    """A worker that starts (e.g. after a restart) marks the jobs whose worker was killed as failed."""
    from django.db import connections

    from jobs.running import fail_interrupted

    try:
        n = fail_interrupted()
        if n:
            logging.getLogger("jobs.running").warning("%d interrupted job(s) marked failed", n)
    except Exception:  # the worker must start anyway
        logging.getLogger("jobs.running").exception("checking for interrupted jobs failed")
    finally:
        connections.close_all()  # do not keep a DB connection in the worker's main process
