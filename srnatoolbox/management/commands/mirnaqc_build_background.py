"""Build the mirnaQC background: quality features of all miSRA experiments, one row each.

Reads misradb2 (read-only): experiment_analysis (results.json, RNA classes, read lengths) and the microRNA
tables mgdb / mirbase / pmiren / mircarta (mature microRNA RCadj and isomiR classes), plus the misra index (study, organism, sample type, protocol, contamination %).
Writes SRNATOOLBOX_QC_DIR/background_<date>.tsv.gz. Experiments run with other settings than
qc.REFERENCE_SETTINGS are left out; the microRNA rows come from the table of each experiment's mirdb
("none" for species without a microRNA reference: only the other features).
Percentiles, study weights and the "failed" rule are applied when a comparison
set is chosen (qc.Background), not here.
"""
import csv
import gzip
import os
import time
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connections

from misra.models import ExperimentRow
from misradb.models import ExperimentAnalysis
from srnatoolbox import qc

META = ("exp_id", "study", "organism", "taxon_id", "sample_class", "primary_entity", "protocol")


def mature_rows(table: str, ids: list[str]) -> dict[str, list]:
    """Mature microRNA rows of the experiments from the misradb2 table of their microRNA database."""
    if table not in qc.MIRNA_DBS:  # the table name goes into the SQL, so only known names
        raise ValueError(table)
    out: dict[str, list] = {i: [] for i in ids}
    marks = ",".join(["%s"] * len(ids))
    with connections["misra"].cursor() as cur:
        cur.execute(f"SELECT exp_id, mirna_name, rc_adj, iso_mirs FROM {table} WHERE exp_id IN ({marks})", ids)
        for exp_id, name, rc_adj, iso in cur.fetchall():
            out.setdefault(exp_id, []).append((name, rc_adj, iso))
    return out


class Command(BaseCommand):
    help = "Build the mirnaQC background file from misradb2."

    def add_arguments(self, parser):
        parser.add_argument("--organism", help="only this organism (as in the misra index), for tests")
        parser.add_argument("--limit", type=int, default=0, help="stop after this many experiments")
        parser.add_argument("--chunk", type=int, default=200)
        parser.add_argument("--out", help="output file (default SRNATOOLBOX_QC_DIR/background_<date>.tsv.gz)")

    def handle(self, *args, **opts):
        out = Path(opts["out"] or Path(settings.SRNATOOLBOX_QC_DIR) / f"background_{date.today():%Y-%m-%d}.tsv.gz")
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".part")
        index = ExperimentRow.objects.order_by("exp_id")
        if opts["organism"]:
            index = index.filter(organism=opts["organism"])
        if opts["limit"]:
            index = index[:opts["limit"]]
        fields = list(META) + ["genome_pct", "bacteria_pct", "virus_pct"]
        rows = list(index.values(*fields))
        counts = {"written": 0, "no_analysis": 0, "other_settings": 0, "error": 0}
        started = time.time()
        with gzip.open(tmp, "wt", newline="") as fh:
            w = csv.writer(fh, delimiter="\t", lineterminator="\n")
            w.writerow(qc.BACKGROUND_COLUMNS)
            for start in range(0, len(rows), opts["chunk"]):
                chunk = rows[start:start + opts["chunk"]]
                ids = [r["exp_id"] for r in chunk]
                analyses = {a.experiment_id: a for a in ExperimentAnalysis.objects.using("misra")
                            .filter(experiment_id__in=ids)
                            .only("experiment_id", "preproc_results", "profiling_results", "read_lengths")}
                mirdb = {i: str((a.preproc_results.get("parameters") or {}).get("mirdb") or "none").lower()
                         if isinstance(a.preproc_results, dict) else "" for i, a in analyses.items()}
                mature: dict[str, list] = {}
                for table in qc.MIRNA_DBS:
                    t_ids = [i for i in ids if mirdb.get(i) == table]
                    if t_ids:
                        mature.update(mature_rows(table, t_ids))
                for r in chunk:
                    a = analyses.get(r["exp_id"])
                    if not a or not isinstance(a.preproc_results, dict):
                        counts["no_analysis"] += 1
                        continue
                    if qc.settings_differences(a.preproc_results) or mirdb.get(r["exp_id"]) not in qc.MIRNA_DBS + ("none",):
                        counts["other_settings"] += 1
                        continue
                    try:
                        cont = {k: r[f"{k}_pct"] for k in ("genome", "bacteria", "virus")
                                if r[f"{k}_pct"] is not None}
                        d = qc.from_misra(a.preproc_results, a.profiling_results or [], a.read_lengths or {},
                                          mature.get(r["exp_id"], []), cont)
                        f = qc.features(d)
                    except Exception as exc:  # one bad row must not stop the build
                        counts["error"] += 1
                        self.stderr.write(f"{r['exp_id']}: {exc!r}")
                        continue
                    meta = dict(r, mirdb=mirdb[r["exp_id"]])
                    w.writerow([meta[k] or "" for k in qc.BACKGROUND_META]
                               + ["" if f.get(k) is None else f[k] for k in qc.BACKGROUND_COLUMNS[len(qc.BACKGROUND_META):]])
                    counts["written"] += 1
                done = min(start + opts["chunk"], len(rows))
                self.stdout.write(f"{done}/{len(rows)} experiments, {time.time() - started:.0f} s", ending="\r")
                self.stdout.flush()
        os.replace(tmp, out)
        self.stdout.write("")
        self.stdout.write(f"{out}: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
