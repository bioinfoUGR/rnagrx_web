"""Contamination check of a finished sRNAbench job, computed as miSRA does it (misra lib/genome_mapping.py).

The reads in analysis of each sample (rebuilt from reads_annot.json + unassigned_reads.fa, i.e. the collapsed clean
reads) are mapped in turn to the species genome, the bacterial genus collection and the combined virus collection
(bowtie -v 0 -k 1). Each stage gets only the reads that the earlier stages left unmapped; percentages are of all
reads in analysis. One bowtie run per stage for all samples of the job (the read name carries the sample), so each
index is loaded once per job; --mm lets concurrent jobs share it.

Result: <job>/qc/contamination.json, {sample: {"genome": %, "bacteria": %, "virus": %}}; None = no reference.
"""
from __future__ import annotations

import json
import os
import subprocess
from collections import defaultdict
from pathlib import Path

from django.conf import settings

from .species import BOWTIE_INDEX

QC_DIR = "qc"
RESULT = "contamination.json"
STAGES = ("genome", "bacteria", "virus")
COLLECTIONS = {"bacteria": "COLL_BACTERIA_GENUS", "virus": "COLL_VIRUS_ALL"}


def _index_exists(base: Path) -> bool:
    return any(all(Path(f"{base}{part}.{ext}").is_file() for part in BOWTIE_INDEX) for ext in ("ebwt", "ebwtl"))


def index_base(accession: str, files: dict | None = None) -> Path | None:
    """Bowtie index base of a species or collection accession of SRNATOOLBOX_DB, or None."""
    root = Path(settings.SRNATOOLBOX_DB)
    if files is None:
        try:
            files = json.loads((root / "files.json").read_text())
        except (OSError, ValueError):
            files = {}
    genomes = (files.get(accession) or {}).get("genome") or [] if isinstance(files, dict) else []
    first = genomes[0] if genomes and isinstance(genomes[0], dict) else {}
    for rel in (first.get("bowtie"), first.get("file"), f"sequences/{accession}/{accession}_canon.fa",
                f"sequences/{accession}/{accession}.fa"):
        if rel:
            base = Path(rel) if Path(rel).is_absolute() else root / rel
            if _index_exists(base):
                return base
    return None


def sample_reads(sample_dir: Path):
    """(sequence, count) of the reads in analysis of one sample."""
    annot = sample_dir / "reads_annot.json"
    if annot.is_file():
        with annot.open() as fh:
            for line in fh:
                line = line.strip()
                if line:
                    r = json.loads(line)
                    yield r["sequence"], float(r["count"])
    unassigned = sample_dir / "unassigned_reads.fa"
    if unassigned.is_file():
        with unassigned.open() as fh:
            count = None
            for line in fh:
                line = line.strip()
                if line.startswith(">"):
                    count = float(line.rpartition("#")[2])
                elif line and count is not None:
                    yield line, count
                    count = None


def write_reads(bench: Path, samples: list[str], out: Path) -> dict[int, float]:
    """All samples' reads into one FASTA (>sampleindex_n#count); returns the total reads per sample index."""
    totals: dict[int, float] = {}
    with out.open("w") as fh:
        for i, name in enumerate(samples):
            if not (bench / name / "reads_annot.json").is_file():
                continue
            total = 0.0
            for j, (seq, count) in enumerate(sample_reads(bench / name)):
                fh.write(f">{i}_{j}#{count:g}\n{seq}\n")
                total += count
            totals[i] = total
    return totals


def map_stage(index: Path, reads: Path, unmapped: Path, threads: int, env: dict, errlog: Path) -> dict[int, float]:
    """Mapped reads per sample index; the unmapped reads go to `unmapped` (input of the next stage)."""
    bowtie = str(Path(settings.SRNATOOLBOX_ENV) / "bin" / "bowtie")
    cmd = [bowtie, "-x", str(index), "-f", "-v", "0", "-k", "1", "-e", "20000", "--chunkmbs", "512",
           "-p", str(threads), "--mm", "--quiet", "--suppress", "2,3,4,5,6,7,8", "--un", str(unmapped), str(reads)]
    mapped: dict[int, float] = defaultdict(float)
    with errlog.open("a") as err, subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True,
                                                   env=env) as proc:
        for line in proc.stdout:
            name = line.strip()
            if name:
                idx, _, rest = name.partition("_")
                mapped[int(idx)] += float(rest.rpartition("#")[2])
    if proc.returncode:
        raise RuntimeError(f"bowtie failed (exit {proc.returncode}) on {index.name}; see {errlog.name}")
    return mapped


def run(job_dir: Path, bench: Path, samples: list[str], accession: str | None, log, threads: int = 4,
        env: dict | None = None) -> dict:
    """Map the job's reads stage by stage and write qc/contamination.json."""
    qc = job_dir / QC_DIR
    qc.mkdir(exist_ok=True)
    env = env or os.environ.copy()
    try:
        files = json.loads((Path(settings.SRNATOOLBOX_DB) / "files.json").read_text())
    except (OSError, ValueError):
        files = {}
    refs = {"genome": index_base(accession, files) if accession else None,
            **{stage: index_base(acc, files) for stage, acc in COLLECTIONS.items()}}
    current = qc / "reads_0.fa"
    totals = write_reads(bench, samples, current)
    result = {samples[i]: {stage: None for stage in STAGES} for i in totals}
    try:
        for n, stage in enumerate(STAGES, 1):
            if refs[stage] is None:
                log(f"contamination: no bowtie index for {stage}, skipped")
                continue
            nxt = qc / f"reads_{n}.fa"
            mapped = (map_stage(refs[stage], current, nxt, threads, env, qc / "bowtie.log")
                      if current.is_file() and current.stat().st_size else {})
            for i, total in totals.items():
                result[samples[i]][stage] = round(100.0 * mapped.get(i, 0.0) / total, 4) if total else None
            log(f"contamination: {stage} done")
            current.unlink(missing_ok=True)
            current = nxt
    finally:
        for f in qc.glob("reads_*.fa"):
            f.unlink(missing_ok=True)
    tmp = qc / (RESULT + ".part")
    tmp.write_text(json.dumps(result, indent=1))
    tmp.replace(qc / RESULT)
    return result


def load(job_dir: Path) -> dict:
    """{sample: {"genome"|"bacteria"|"virus": %}} of a job, {} when not computed."""
    try:
        return json.loads((job_dir / QC_DIR / RESULT).read_text())
    except (OSError, ValueError):
        return {}
