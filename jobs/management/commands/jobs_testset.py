"""Make a fresh dataset from a test set kept on the server (no download, no copy).

A test set is a folder with read files and a sample sheet `samples.tsv` (columns file, name, annotations), e.g.
SCRATCH_DIR/testdata/lymphoma/. The files are hard-linked into the new dataset, so the dataset can expire and be
cleaned up without touching the test set.
"""
import os
import shutil
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from jobs import datasets, samplesheet
from jobs.readfiles import sniff

SHEET = "samples.tsv"


class Command(BaseCommand):
    help = "Make a new dataset from a test set folder (default location SCRATCH_DIR/testdata/<name>)."

    def add_arguments(self, parser):
        parser.add_argument("name", help="test set name or folder path")
        parser.add_argument("--app", default="srnatoolbox")

    def handle(self, name, app, **options):
        folder = Path(name) if "/" in name else Path(settings.SCRATCH_DIR) / "testdata" / name
        sheet = folder / SHEET
        if not sheet.is_file():
            raise CommandError(f"{sheet} not found")
        rows = samplesheet.parse(sheet.read_bytes(), SHEET)
        files = sorted({f.strip() for r in rows[1:] for f in r[0].split(";") if f.strip()})
        ds = datasets.create_dataset(app, "", f"Test set {folder.name}")
        for fname in files:
            src = folder / fname
            if not src.is_file() or src.name != fname:
                raise CommandError(f"{fname}: not a file in {folder}")
            tmp = ds.files_dir() / f".link_{fname}"
            try:
                os.link(src, tmp)
            except OSError:  # another file system
                shutil.copyfile(src, tmp)
            datasets.register_file(ds, tmp, fname, "link", origin=f"testset:{folder.name}", file_format=sniff(tmp))
        p = samplesheet.plan(ds, rows)
        if p["errors"]:
            raise CommandError(f"dataset {ds.slug}: sheet errors {p['errors'][:5]}")
        samplesheet.apply(ds, p)
        self.stdout.write(f"{ds.slug}: {ds.samples.count()} samples, columns {ds.columns}")
