"""Turning a pasted list of SRA accessions, or any file that contains them, into the experiments
of the miSRA index."""
from __future__ import annotations

import gzip
import io
import re
from dataclasses import dataclass, field

from .engine import Catalog

SPLIT_RE = re.compile(r"[\s,;]+")
EXPERIMENT_RE = re.compile(r"^[SED]RX\d+$")
STUDY_RE = re.compile(r"^[SED]RP\d+$")
MAX_TOKENS = 100_000
# accessions anywhere in a file (also inside "SRX123_trimmed.fa" or JSON strings)
FILE_EXPERIMENT_RE = re.compile(r"(?<![A-Za-z0-9])([SED]RX\d+)(?!\d)", re.IGNORECASE)
FILE_STUDY_RE = re.compile(r"(?<![A-Za-z0-9])([SED]RP\d+)(?!\d)", re.IGNORECASE)
FILE_MAX_BYTES = 50 * 1024 * 1024  # after decompression


class FileError(ValueError):
    pass


@dataclass
class Resolved:
    exp_ids: list[str] = field(default_factory=list)  # found, sorted, unique
    n_from_experiments: int = 0
    n_from_studies: int = 0
    unknown_experiments: list[str] = field(default_factory=list)  # well-formed but not in miSRA
    unknown_studies: list[str] = field(default_factory=list)
    invalid: list[str] = field(default_factory=list)  # not an SRX/ERX/DRX or SRP/ERP/DRP accession

    @property
    def problems(self) -> int:
        return len(self.unknown_experiments) + len(self.unknown_studies) + len(self.invalid)


def tokens(text: str) -> list[str]:
    return [t.upper() for t in SPLIT_RE.split(text or "") if t][:MAX_TOKENS]


def resolve(text: str, catalog: Catalog) -> Resolved:
    exps, studies, invalid = [], [], []
    for t in dict.fromkeys(tokens(text)):
        if EXPERIMENT_RE.match(t):
            exps.append(t)
        elif STUDY_RE.match(t):
            studies.append(t)
        else:
            invalid.append(t)
    found = set()
    res = Resolved(invalid=invalid)
    if exps:
        pos = catalog.positions_of(exps)
        known = {str(x) for x in catalog.exp_id[pos]}
        res.unknown_experiments = [e for e in exps if e not in known]
        res.n_from_experiments = len(known)
        found |= known
    if studies:
        known_studies = [s for s in studies if s in catalog.vocab_index["study"]]
        res.unknown_studies = [s for s in studies if s not in catalog.vocab_index["study"]]
        from_studies = set(catalog.exp_ids(catalog.mask_of_studies(known_studies)))
        res.n_from_studies = len(from_studies - found)
        found |= from_studies
    res.exp_ids = sorted(found)
    return res


def read_upload(upload) -> str:
    """Text of an uploaded file (plain or gzip-compressed), at most FILE_MAX_BYTES."""
    head = upload.read(2)
    upload.seek(0)
    fh = gzip.GzipFile(fileobj=upload) if head == b"\x1f\x8b" else upload
    try:
        data = fh.read(FILE_MAX_BYTES + 1)
    except (OSError, EOFError) as exc:
        raise FileError("The file could not be read (damaged gzip file?).") from exc
    if len(data) > FILE_MAX_BYTES:
        raise FileError(f"The file is too large (more than {FILE_MAX_BYTES // 2**20} MB of text).")
    if b"\0" in data[:4096]:
        raise FileError("This is not a text file. Use a list of accessions (txt, tsv, csv, json; gzip is fine).")
    return io.TextIOWrapper(io.BytesIO(data), encoding="utf-8", errors="replace").read()


def resolve_file(text: str, catalog: Catalog) -> Resolved:
    """Experiments named anywhere in a file of any format (one accession per line, a table such as
    miSRA's experiments_metadata.tsv, JSON, ...). Experiment accessions (SRX/ERX/DRX) are used; study
    accessions (SRP/ERP/DRP) only when the file has no experiment accessions, so that the study column
    of a metadata table does not add whole studies. Everything else in the file is ignored."""
    found = list(dict.fromkeys(FILE_EXPERIMENT_RE.findall(text)))
    if not found:
        found = list(dict.fromkeys(FILE_STUDY_RE.findall(text)))
    return resolve(" ".join(found[:MAX_TOKENS]), catalog)
