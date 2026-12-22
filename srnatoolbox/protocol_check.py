"""Does the job's library protocol fit the reads? (warning on the Quality tab)

For the first reads of each sample's input, find which known 3' adapter occurs first in the read (the start of the
adapter is enough). If most reads of a sample show another kit's adapter than the one the job used, the protocol was
probably wrong: microRNAs then keep adapter or UMI bases and do not map. Kits with the same adapter (TruSeq and
NEXTflex, which differ only in random bases) cannot be told apart this way.

Result: JOB_DIR/qc/protocol.json {"used": label, "used_prefix": ..., "samples": {name: {"reads": n, "first":
{prefix: fraction}}}}.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from jobs.readfiles import open_text

from .contamination import QC_DIR

FILE = "protocol.json"
PREFIX = 10          # adapter start searched in the reads
READS = 20000        # reads per sample (from the start of its first file)
MIN_READS = 1000
MOSTLY = 0.5         # share of reads with another kit's adapter first ...
RARELY = 0.2         # ... while the job's adapter comes first in fewer than this share -> warning


def families(kits: dict[str, dict]) -> dict[str, list[str]]:
    """Adapter start -> kit names using it. Poly-A adapters (SMARTer, Dplex) are left out: poly-A tails would match."""
    out: dict[str, list[str]] = {}
    for key, kit in kits.items():
        seq = (kit.get("adapter_sequence") or "").upper()
        if len(seq) >= PREFIX and not seq.startswith("AAAAA"):
            name = kit.get("protocol_name", key)
            out.setdefault(seq[:PREFIX], [])
            if name not in out[seq[:PREFIX]]:
                out[seq[:PREFIX]].append(name)
    return out


def read_sequences(path: Path, n: int = READS):
    """The first n sequences of a FASTQ or FASTA file (one-line FASTA records)."""
    with open_text(path) as fh:
        first = fh.readline()
        if not first:
            return
        fastq = first.startswith("@")
        count = 0
        line_no = 0
        for line in fh:
            line_no += 1
            if fastq and line_no % 4 == 1 or not fastq and not line.startswith(">"):
                yield line.strip().upper()
                count += 1
                if count >= n:
                    return


def first_adapters(sequences, prefixes: list[str], used: str = "", offset: int = 0) -> tuple[int, Counter]:
    """(reads, Counter of the adapter start found first in each read; "" = none found). The job's adapter `used`
    is cut `offset` bases before where it is found (sRNAbench random_3p), and wins ties."""
    counts: Counter = Counter()
    reads = 0
    for seq in sequences:
        reads += 1
        best, pos = "", len(seq) + 1
        for p in prefixes:
            i = seq.find(p)
            if i < 0:
                continue
            if p == used:
                i -= offset
            if i < pos or (i == pos and p == used):
                best, pos = p, i
        counts[best] += 1
    return reads, counts


def detected(res: dict | None) -> dict:
    """The protocol sRNAbench used for a sample (also when it guessed): {"name", "adapter", "random_3p"}."""
    res = res or {}
    used = (res.get("preproc") or {}).get("protocol") or {}
    name = str((res.get("parameters") or {}).get("protocol") or "")
    if name in ("", "guess") and used.get("name"):
        name = str(used["name"])
    try:
        offset = max(0, int(used.get("random_3p") or 0))
    except (TypeError, ValueError):
        offset = 0
    return {"name": name, "adapter": str(used.get("adapter_sequence") or "").upper(), "random_3p": offset}


def check_files(samples: list[tuple[str, list[Path]]], prefixes: list[str], used: dict[str, tuple[str, int]]) -> dict:
    """used: {sample: (adapter start, random_3p)} of the samples whose own adapter differs from the job's."""
    out = {}
    for name, paths in samples:
        if not paths:
            continue
        prefix, offset = used.get(name, ("", 0))
        try:
            reads, counts = first_adapters(read_sequences(paths[0]), prefixes, prefix, offset)
        except (OSError, UnicodeDecodeError, EOFError, ValueError):
            continue
        out[name] = {"reads": reads, "first": {p: round(c / reads, 4) for p, c in counts.items()} if reads else {}}
        if name in used:
            out[name].update(used_prefix=prefix, random_3p=offset)
    return out


def used_prefix(protocol_name: str, adapter: str, kits: dict[str, dict]) -> str:
    """Adapter start of the protocol the job used ("" if unknown or reads were trimmed)."""
    if adapter:
        return adapter.upper()[:PREFIX]
    for key, kit in kits.items():
        if protocol_name in (key, kit.get("protocol_name")):
            return (kit.get("adapter_sequence") or "").upper()[:PREFIX]
    return ""


def run(job_dir: Path, samples: list[tuple[str, list[Path]]], protocol_name: str, adapter: str,
        kits: dict[str, dict], per_sample: dict[str, dict] | None = None) -> dict:
    """per_sample: {sample: detected(results.json)}; a sample's own adapter (e.g. guessed) replaces the job's."""
    fam = families(kits)
    used = used_prefix(protocol_name, adapter, kits)
    own = {}
    for name, d in (per_sample or {}).items():
        prefix = d.get("adapter", "")[:PREFIX]
        if len(prefix) == PREFIX and not prefix.startswith("AAAAA") and (prefix != used or d.get("random_3p")):
            own[name] = (prefix, int(d.get("random_3p") or 0))
    prefixes = sorted(set(fam) | ({used} if used else set()) | {p for p, _ in own.values()})
    result = {"used": protocol_name, "used_prefix": used, "families": fam,
              "samples": check_files(samples, prefixes, own)}
    out = Path(job_dir) / QC_DIR
    out.mkdir(exist_ok=True)
    (out / FILE).write_text(json.dumps(result, indent=1))
    return result


def load(job_dir: Path) -> dict | None:
    try:
        return json.loads((Path(job_dir) / QC_DIR / FILE).read_text())
    except (OSError, ValueError):
        return None


def mismatch(result: dict | None) -> dict | None:
    """A warning if most samples show another kit's adapter first: {"n", "of", "found", "found_kits", "found_share",
    "used", "used_share"} (shares = medians over the mismatching samples), else None."""
    if not result:
        return None
    checked = {k: v for k, v in result.get("samples", {}).items()
               if v.get("reads", 0) >= MIN_READS and (v.get("used_prefix") or result.get("used_prefix"))}
    bad = {}
    for name, s in checked.items():
        used = s.get("used_prefix") or result["used_prefix"]
        first = {p: f for p, f in s.get("first", {}).items() if p}
        if first.get(used, 0.0) >= RARELY:
            continue
        other = max(((p, f) for p, f in first.items() if p != used), key=lambda x: x[1], default=("", 0.0))
        if other[1] >= MOSTLY:
            bad[name] = other
    if not checked or len(bad) * 2 < len(checked):
        return None
    found = Counter(p for p, _ in bad.values()).most_common(1)[0][0]
    med = lambda xs: sorted(xs)[len(xs) // 2]  # noqa: E731
    return {"n": len(bad), "of": len(checked), "found": found,
            "found_kits": result.get("families", {}).get(found, []),
            "found_share": med([f for p, f in bad.values() if p == found]),
            "used": result.get("used", ""),
            "used_share": med([checked[n]["first"].get(checked[n].get("used_prefix") or result["used_prefix"], 0.0)
                               for n in bad])}
