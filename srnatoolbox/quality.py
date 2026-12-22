"""Quality (mirnaQC) tab: the features of a job's samples placed in a background of miSRA samples (qc.py).

- The background file (mirnaqc_build_background) is loaded once per process and reloaded when a newer one appears.
- Comparison sets are filters on it (species, microRNA reference, sample type, protocol); each set's Background
  (sorted distributions) is cached.
- The features of a job's samples are computed once and kept in JOB_DIR/qc/features.json.
- The sample type and set chosen on the page are kept in JOB_DIR/qc/choice.json.
"""
from __future__ import annotations

import json
import math
import os
import sys
import threading
from array import array
from collections import Counter, OrderedDict
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

from . import contamination, protocol_check, qc, species
from .contamination import QC_DIR
from .summary import results_json

VERSION = 2                 # of features.json; raise when qc.features() changes
FEATURES_FILE = "features.json"
CHOICE_FILE = "choice.json"
MIN_SET = 30                # smaller sets are shown greyed out
MIN_STUDIES = 5             # the recommended set needs samples from at least this many studies
MAX_CACHED = 12             # Background objects kept per process
KEY_COLUMNS = ("raw_reads", "reads_pct", "mirna_pct", "mirnas_detected", "dimers_pct", "integrity", "hemolysis",
               "bacteria_pct")
MIRDB_TABLE = {"mg": "mgdb", "mb": "mirbase", "pm": "pmiren", "mc": "mircarta"}
# features that depend on the microRNA reference and mapping settings
MIRNA_FEATURES = {"mirna_pct", "mirnas_detected", "mirnas_detected10", "top1_pct", "top5_pct", "top20_pct", "n50",
                  "n75", "n95", "peak_pct", "lv3p_pct", "lv5p_pct", "nucvar_pct", "nta_a_pct", "nta_u_pct",
                  "mirna_antisense_pct", "hemolysis", "integrity"}
CLASS_LABELS = {"biofluid": "Biofluid", "primary_cell": "Primary cells", "tissue_or_organ": "Tissue or organ",
                "cell_line": "Cell line", "organoid_or_tissue_model": "Organoid or tissue model",
                "environmental_sample": "Environmental sample", "other_or_unknown": "Other or unknown"}
NAN = float("nan")


# --- background table --------------------------------------------------------------------------------------------

class Table:
    """The background file in compact form: metadata as lists of strings, features as arrays (NaN = missing)."""

    def __init__(self, path: Path):
        rows = qc.read_background(path)
        self.path = path
        self.date = path.name.removeprefix("background_").removesuffix(".tsv.gz")
        self.meta = {k: [sys.intern(r.get(k) or "") for r in rows] for k in qc.BACKGROUND_META}
        self.values = {k: array("d", (NAN if r.get(k) is None else r[k] for r in rows))
                       for k in qc.FEATURE if k != qc.INTEGRITY.key}
        self.size = len(rows)

    def select(self, filters: dict[str, str]) -> list[int]:
        cols = [(self.meta[k], v) for k, v in filters.items()]
        return [i for i in range(self.size) if all(c[i] == v for c, v in cols)]

    def rows(self, idx: list[int]) -> list[dict]:
        out = []
        for i in idx:
            r = {k: col[i] for k, col in self.meta.items()}
            for k, col in self.values.items():
                v = col[i]
                r[k] = None if math.isnan(v) else v
            out.append(r)
        return out


_lock = threading.Lock()
_table: tuple[tuple, Table] | None = None
_backgrounds: OrderedDict = OrderedDict()


def table() -> Table | None:
    """The newest background file, or None if there is none."""
    global _table
    files = qc.background_files(settings.SRNATOOLBOX_QC_DIR)
    if not files:
        return None
    stamp = (str(files[0]), files[0].stat().st_mtime)
    with _lock:
        if _table is None or _table[0] != stamp:
            _table = (stamp, Table(files[0]))
            _backgrounds.clear()
        return _table[1]


def background(t: Table, filters: dict[str, str]) -> qc.Background:
    key = (str(t.path), tuple(sorted(filters.items())))
    with _lock:
        if key in _backgrounds:
            _backgrounds.move_to_end(key)
            return _backgrounds[key]
    bg = qc.Background(t.rows(t.select(filters)))
    with _lock:
        _backgrounds[key] = bg
        while len(_backgrounds) > MAX_CACHED:
            _backgrounds.popitem(last=False)
    return bg


# --- sample types and comparison sets ------------------------------------------------------------------------------

def type_label(key: str) -> str:
    if not key:
        return "Not specified"
    cls, _, entity = key.partition(":")
    label = CLASS_LABELS.get(cls, cls.replace("_", " ").capitalize())
    return f"{label} · {entity}" if entity else label


def type_filters(key: str) -> dict[str, str]:
    cls, _, entity = key.partition(":")
    out = {"sample_class": cls} if cls else {}
    if entity:
        out["primary_entity"] = entity
    return out


def sample_types(t: Table, base: dict[str, str]) -> list[dict]:
    """The sample types of the species' background: classes, and biofluids by entity when it has MIN_SET samples."""
    idx = t.select(base)
    classes = Counter(t.meta["sample_class"][i] for i in idx)
    entities = Counter(t.meta["primary_entity"][i] for i in idx if t.meta["sample_class"][i] == "biofluid")
    out = [{"key": "", "label": "Not specified (compare with all samples)", "n": len(idx)}]
    for cls, n in sorted(classes.items(), key=lambda x: -x[1]):
        if not cls:
            continue
        out.append({"key": cls, "label": type_label(cls) + (" (any)" if cls == "biofluid" else ""), "n": n})
        if cls == "biofluid":
            out += [{"key": f"biofluid:{e}", "label": type_label(f"biofluid:{e}"), "n": m}
                    for e, m in sorted(entities.items(), key=lambda x: -x[1]) if e and m >= MIN_SET]
    return out


@dataclass
class CompSet:
    key: str
    label: str
    filters: dict
    n: int
    studies: int
    recommended: bool = False

    @property
    def usable(self) -> bool:
        return self.n >= MIN_SET


def comparison_sets(t: Table, base: dict[str, str], species_name: str, stype: str, protocol: str) -> list[CompSet]:
    tf = type_filters(stype)
    tl = type_label(stype)
    candidates = []
    if stype:
        candidates.append(("type", f"{species_name} · {tl}", tf))
        if protocol:
            candidates.append(("type_protocol", f"{species_name} · {tl} · {protocol}", {**tf, "protocol": protocol}))
    if protocol:
        candidates.append(("protocol", f"{species_name} · protocol {protocol}", {"protocol": protocol}))
    if "primary_entity" in tf:
        candidates.append(("class", f"{species_name} · {type_label(tf['sample_class'])} (any)",
                           {"sample_class": tf["sample_class"]}))
    candidates.append(("species", f"{species_name} · all samples", {}))
    sets = []
    for key, label, f in candidates:
        idx = t.select({**base, **f})
        sets.append(CompSet(key, label, {**base, **f}, len(idx), len({t.meta["study"][i] for i in idx})))
    if sets[-1].n < MIN_SET and "mirdb" in base:  # few samples of this species
        f = {"mirdb": base["mirdb"]}
        idx = t.select(f)
        sets.append(CompSet("all", "All species with this microRNA reference", f, len(idx),
                            len({t.meta["study"][i] for i in idx})))
    best = next((s for s in sets if s.usable and s.studies >= MIN_STUDIES), None) or \
        next((s for s in sets if s.usable), None)
    if best:
        best.recommended = True
    return sets


# --- the job's features --------------------------------------------------------------------------------------------

def _qc_dir(job) -> Path:
    return job.directory() / QC_DIR


def _stamp(job) -> float:
    p = _qc_dir(job) / contamination.RESULT
    return p.stat().st_mtime if p.is_file() else 0.0


def job_features(job) -> dict[str, dict]:
    """{sample: {"features": {...}, "settings": {key: [job, reference]}, "protocol": name}} of the job's finished
    samples, computed once and kept in qc/features.json (redone when contamination.json changes)."""
    path = _qc_dir(job) / FEATURES_FILE
    stamp = _stamp(job)
    try:
        cached = json.loads(path.read_text())
        if cached.get("version") == VERSION and cached.get("contamination") == stamp:
            return cached["samples"]
    except (OSError, ValueError):
        pass
    directory = job.directory()
    cont = contamination.load(directory)
    out = {}
    for s in job.inputs.get("samples", []):
        res = results_json(directory, s["name"])
        if res is None:
            continue
        d = qc.from_job_sample(directory, res, cont.get(s["name"]))
        out[s["name"]] = {"features": qc.features(d),
                          "settings": {k: list(v) for k, v in qc.settings_differences(res).items()},
                          "protocol": protocol_check.detected(res)["name"]}
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    tmp.write_text(json.dumps({"version": VERSION, "contamination": stamp, "samples": out}))
    os.replace(tmp, path)
    return out


def load_choice(job) -> dict:
    try:
        c = json.loads((_qc_dir(job) / CHOICE_FILE).read_text())
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def save_choice(job, choice: dict) -> None:
    d = _qc_dir(job)
    d.mkdir(exist_ok=True)
    (d / CHOICE_FILE).write_text(json.dumps(choice))


def not_comparable(sample: dict, mirdb: str) -> set[str]:
    """Features whose values the job's settings make incomparable with the background."""
    diffs = sample.get("settings") or {}
    if {"min_read_length", "min_read_count"} & diffs.keys():
        return set(qc.FEATURE)
    if mirdb == "own" or set(qc.MIRNA_FEATURES_SETTINGS) & diffs.keys():
        return set(MIRNA_FEATURES)
    return set()


# --- the page ------------------------------------------------------------------------------------------------------

def failed(assessments: dict[str, qc.Assessment]) -> bool:
    """The rule that removes failed samples from the backgrounds: FAILED_MIN core features in the worst WORST %."""
    return sum(a.score is not None and a.score < qc.WORST for k, a in assessments.items() if k in qc.CORE) \
        >= qc.FAILED_MIN


def assess(job, choice: dict | None = None) -> dict:
    """Everything the Quality tab shows; {"error": text} when it cannot be shown."""
    t = table()
    if t is None:
        return {"error": "No background has been built on this server yet."}
    samples = job_features(job)
    if not samples:
        return {"error": "No sample of this job has results."}
    p = job.params or {}
    key = str(p.get("species") or "")
    sp = species.get(key)
    taxon = sp.taxon if sp else key.removeprefix("taxon:") if key.startswith("taxon:") else ""
    species_name = sp.name if sp else (taxon and f"taxon {taxon}")
    mirdb = p.get("mirdb", "")
    base = {"taxon_id": taxon} if taxon else {}
    if mirdb in MIRDB_TABLE:
        base["mirdb"] = MIRDB_TABLE[mirdb]
    protocol = Counter(s["protocol"] for s in samples.values() if s["protocol"]).most_common(1)
    protocol = protocol[0][0] if protocol else ""

    choice = dict(load_choice(job) if choice is None else choice)
    types = sample_types(t, base)
    if choice.get("type") not in {x["key"] for x in types}:
        choice["type"] = ""
    sets = comparison_sets(t, base, species_name or "This species", choice["type"], protocol)
    chosen = next((s for s in sets if s.key == choice.get("set") and s.n), None) or \
        next((s for s in sets if s.recommended), None)
    if chosen is None:
        return {"error": f"The background has fewer than {MIN_SET} samples of {species_name or 'this species'} "
                         f"with this microRNA reference.", "types": types, "choice": choice, "sets": sets}
    choice["set"] = chosen.key
    bg = background(t, chosen.filters)

    rows = []
    for name, s in samples.items():
        a = bg.assess(s["features"])
        nc = not_comparable(s, mirdb)
        for k in nc:
            a[k] = qc.Assessment(a[k].value, n=a[k].n, median=a[k].median)
        rows.append({"name": name, "assess": a, "not_comparable": sorted(nc),
                     "worst": qc.worst_quartile_count(a), "failed": failed(a)})
    worst_by_feature = Counter(k for r in rows for k, a in r["assess"].items() if a.quartile == "bad")
    return {"background": bg, "table": t, "set": chosen, "sets": sets, "types": types, "choice": choice,
            "protocol": protocol, "rows": rows, "species": species_name, "mirdb": mirdb,
            "worst_by_feature": worst_by_feature.most_common(),
            "protocol_warning": protocol_check.mismatch(protocol_check.load(job.directory()))}


# --- display -------------------------------------------------------------------------------------------------------

WORDS = {"good": "best quarter", "fair": "second quarter", "poor": "third quarter", "bad": "worst quarter"}


def fmt(key: str, v) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "–"
    f = qc.FEATURE[key]
    if key == "raw_reads":
        return f"{v / 1e6:.1f} M" if v >= 1e5 else f"{v:,.0f}"
    if f.unit == "nt":
        return f"{v:.0f} nt"
    if f.unit == "%":
        return f"{v:.2f} %" if abs(v) < 1 else f"{v:.1f} %"
    if key == "hemolysis":
        return f"{v:.2f}"
    return f"{v:,.0f}" if float(v).is_integer() or abs(v) >= 100 else f"{v:.1f}"


def describe(key: str, a: qc.Assessment, nc: bool, set_label: str, n: int) -> tuple[str, str]:
    """(css class, sentence) of one assessment."""
    f = qc.FEATURE[key]
    if nc:
        return "q-nc", f"{f.label}: not comparable (the job's settings differ from the background's)"
    if a.pct is None:
        return "q-none", f"{f.label}: no value"
    where = f"{n:,} samples ({set_label}); median {fmt(key, a.median)}"
    if a.score is None:
        return "q-neutral", f"{f.label}: higher than {a.pct:.0f} % of {where}"
    if a.typical:
        return "q-typ", f"{f.label}: typical, percentile {a.pct:.0f} of {where}"
    side = f"worse than {100 - a.score:.0f} %" if a.score < 50 else f"better than {a.score:.0f} %"
    return f"q-{a.quartile}", f"{f.label}: {WORDS[a.quartile]}, {side} of {where}"


def display(q: dict) -> dict:
    """Table rows for the template: key columns and all features, sorted by worst-quarter count."""
    if "rows" not in q:
        return {}
    bg, label = q["background"], q["set"].label
    keys_all = [f.key for f in qc.FEATURES] + [qc.INTEGRITY.key]
    keys_all.sort(key=lambda k: [f.section for f in qc.FEATURES].index(qc.FEATURE[k].section))

    def cells(r, keys):
        out = []
        for k in keys:
            a = r["assess"][k]
            cls, tip = describe(k, a, k in r["not_comparable"], label, bg.n)
            sub = "n/c" if cls == "q-nc" else ("" if a.pct is None else f"P{a.pct:.0f}")
            out.append({"value": fmt(k, a.value), "sub": sub, "cls": cls, "tip": tip,
                        "sort": "" if a.value is None else a.value})
        return out

    rows = sorted(q["rows"], key=lambda r: (-r["worst"], r["name"]))
    return {"key_columns": [qc.FEATURE[k] for k in KEY_COLUMNS], "all_columns": [qc.FEATURE[k] for k in keys_all],
            "rows": [{"name": r["name"], "worst": r["worst"], "failed": r["failed"], "key": cells(r, KEY_COLUMNS),
                      "all": cells(r, keys_all)} for r in rows],
            "n_failed": sum(r["failed"] for r in rows),
            "worst_features": [(qc.FEATURE[k], n) for k, n in q["worst_by_feature"][:4]],
            "any_nc": any(r["not_comparable"] for r in rows)}
