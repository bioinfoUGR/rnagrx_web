"""Genome / bacteria / virus mapping for finished sRNAbench jobs that do not have it yet (jobs from before the
step was added to the runner, or where it failed). Run with umask 002, as the job directories are shared with the
web server."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from jobs.models import Job
from srnatoolbox import contamination
from srnatoolbox.runners import BENCH_DIR, check_contamination


class Command(BaseCommand):
    help = "Compute the contamination features (qc/contamination.json) of finished sRNAbench jobs."

    def add_arguments(self, parser):
        parser.add_argument("slugs", nargs="*", help="jobs to do (default: all finished jobs without the file)")
        parser.add_argument("--redo", action="store_true", help="also jobs that have the file")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **opts):
        jobs = Job.objects.filter(app="srnatoolbox", tool="srnabench", status=Job.DONE).order_by("id")
        if opts["slugs"]:
            jobs = jobs.filter(slug__in=opts["slugs"])
            missing = set(opts["slugs"]) - set(jobs.values_list("slug", flat=True))
            if missing:
                raise CommandError(f"not finished sRNAbench jobs: {', '.join(sorted(missing))}")
        todo = [j for j in jobs if (j.directory() / BENCH_DIR).is_dir()
                and (opts["redo"] or not contamination.load(j.directory()))]
        self.stdout.write(f"{len(todo)} jobs to do")
        if opts["dry_run"]:
            for j in todo:
                self.stdout.write(f"  {j.slug} ({j.n_items} samples)")
            return
        for j in todo:
            log = lambda m, slug=j.slug: self.stdout.write(f"{slug}: {m}")  # noqa: E731
            check_contamination(j, j.directory(), log)
        if not settings.SRNATOOLBOX_CONTAMINATION:
            self.stdout.write("note: SRNATOOLBOX_CONTAMINATION is off, new jobs do not compute it")
