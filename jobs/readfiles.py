"""Recognising read files (FASTQ, FASTA, read/count tables, SAM; plain or compressed with gzip/bz2) and BAM."""
from __future__ import annotations

import bz2
import gzip
import io
import os
import re
import tarfile
import zipfile
from pathlib import Path

SUFFIXES = (".fastq", ".fq", ".fasta", ".fa", ".fna", ".txt", ".tsv", ".csv", ".sam", ".bam")
COMPRESSED = (".gz", ".bz2")
ARCHIVES = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tbz", ".tar.xz", ".txz")
SAMPLE_RECORDS = 50
SEQ_RE = re.compile(r"^[ACGTUN.]+$", re.IGNORECASE)
COUNT_RE = re.compile(r"^[ACGTUN]+[\t,;]\s*\d+(\.\d+)?$", re.IGNORECASE)
SAM_HEADER_RE = re.compile(r"^@(HD|SQ|RG|PG|CO)(\t|$)")
SAM_HEADER_MAX_LINES = 1_000_000  # assemblies with many contigs have long @SQ headers
BAM_MAGIC = b"BAM\x01"
CRAM_MAGIC = b"CRAM"


class NotReads(ValueError):
    """The file is not a read file; the message is meant for the user."""


def allowed_name(name: str) -> bool:
    low = name.lower()
    for c in COMPRESSED:
        if low.endswith(c):
            low = low[: -len(c)]
    return low.endswith(SUFFIXES)


def archive_name(name: str) -> bool:
    return name.lower().endswith(ARCHIVES)


def is_archive(path: Path) -> bool:
    """ZIP or tar (plain or gzip/bzip2/xz compressed), judged by the content."""
    try:
        return zipfile.is_zipfile(path) or tarfile.is_tarfile(path)
    except (OSError, EOFError):
        return False


def safe_name(name: str) -> str:
    """A file name without folders and with only harmless characters, for storing on disk."""
    base = os.path.basename(name.replace("\\", "/"))
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base).lstrip(".")[-120:]
    return base or "reads"


def strip_suffixes(name: str) -> str:
    """'S1_R1.fastq.gz' -> 'S1_R1'"""
    low = name.lower()
    for group in (COMPRESSED, SUFFIXES):
        for c in group:
            if low.endswith(c):
                name, low = name[: -len(c)], low[: -len(c)]
                break
    return name


def compression(path: Path) -> str:
    with open(path, "rb") as fh:
        magic = fh.read(3)
    if magic[:2] == b"\x1f\x8b":
        return "gz"
    if magic == b"BZh":
        return "bz2"
    return ""


def open_text(path: Path):
    comp = compression(path)
    if comp == "gz":
        raw = gzip.open(path, "rb")
    elif comp == "bz2":
        raw = bz2.open(path, "rb")
    else:
        raw = open(path, "rb")
    return io.TextIOWrapper(raw, encoding="utf-8", errors="strict")


def _head(path: Path, n: int) -> list[str]:
    lines = []
    try:
        with open_text(path) as fh:
            for line in fh:
                line = line.rstrip("\r\n")
                if line.strip():
                    lines.append(line)
                if len(lines) >= n:
                    break
    except UnicodeDecodeError:
        raise NotReads("This is not a text file (or a gzip/bz2 compressed text file).")
    except (OSError, EOFError) as exc:
        raise NotReads(f"The file cannot be read: {exc}")
    return lines


def _is_sam_record(line: str) -> bool:
    f = line.split("\t")
    return len(f) >= 11 and f[1].isdigit() and f[3].isdigit() and (f[9] == "*" or bool(SEQ_RE.match(f[9])))


def _check_sam(path: Path) -> None:
    """The header lines are followed by alignment lines (reading past long @SQ headers); raises NotReads."""
    records = 0
    try:
        with open_text(path) as fh:
            for i, line in enumerate(fh):
                line = line.rstrip("\r\n")
                if not line.strip():
                    continue
                if line.startswith("@"):
                    if not SAM_HEADER_RE.match(line):
                        raise NotReads(f"This looks like SAM, but header line {i + 1} is malformed.")
                    if i >= SAM_HEADER_MAX_LINES:
                        return  # only header so far; sRNAbench will tell
                    continue
                if not _is_sam_record(line):
                    raise NotReads(f"This looks like SAM, but line {i + 1} is not an alignment line.")
                records += 1
                if records >= SAMPLE_RECORDS:
                    return
    except UnicodeDecodeError:
        raise NotReads("This is not a text file (or a gzip/bz2 compressed text file).")
    except (OSError, EOFError) as exc:
        raise NotReads(f"The file cannot be read: {exc}")
    if not records:
        raise NotReads("This SAM file has header lines but no reads.")


def _binary_format(path: Path) -> str:
    """'bam' for BAM (gzip/BGZF with the BAM magic), 'cram' for CRAM, else ''."""
    try:
        with open(path, "rb") as fh:
            magic = fh.read(4)
        if magic == CRAM_MAGIC:
            return "cram"
        if magic[:2] == b"\x1f\x8b":
            with gzip.open(path, "rb") as fh:
                if fh.read(4) == BAM_MAGIC:
                    return "bam"
    except (OSError, EOFError):
        pass
    return ""


def sniff(path: Path) -> str:
    """'fastq', 'fasta', 'counts' or 'sam', with '.gz'/'.bz2' appended when compressed, or 'bam';
    raises NotReads."""
    binary = _binary_format(path)
    if binary == "bam":
        return "bam"
    if binary == "cram":
        raise NotReads("CRAM files are not supported; convert the file to BAM (samtools view -b).")
    lines = _head(path, 4 * SAMPLE_RECORDS)
    if not lines:
        raise NotReads("The file is empty.")
    first = lines[0]
    if first.lstrip().lower().startswith(("<!doctype", "<html")):
        raise NotReads("This is a web page, not a sequence file. If it came from a link, check that the file is "
                       "shared publicly and that the link points to the file itself.")
    comp = compression(path)
    suffix = f".{comp}" if comp else ""
    if SAM_HEADER_RE.match(first):
        _check_sam(path)
        return "sam" + suffix
    if _is_sam_record(first):
        raise NotReads("This is SAM without header lines; sRNAbench needs them (write the file with samtools view -h).")
    if first.startswith("@"):
        full = lines[: len(lines) - len(lines) % 4] or lines
        for i in range(0, len(full) - 3, 4):
            head, seq, plus, qual = full[i:i + 4]
            if not head.startswith("@") or not plus.startswith("+") or not SEQ_RE.match(seq) or len(qual) != len(seq):
                raise NotReads(f"This looks like FASTQ, but record {i // 4 + 1} is malformed.")
        return "fastq" + suffix
    if first.startswith(">"):
        for line in lines:
            if not line.startswith(">") and not SEQ_RE.match(line.strip()):
                raise NotReads("This looks like FASTA, but it contains a line that is not a nucleotide sequence.")
        return "fasta" + suffix
    rows = lines[1:] if not COUNT_RE.match(first.strip()) else lines  # a table may start with a header line
    if rows and all(COUNT_RE.match(line.strip()) for line in rows):
        return "counts" + suffix
    raise NotReads("The file is not FASTQ, FASTA, SAM/BAM or a read/count table (sequence and count per line).")
