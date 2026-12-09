"""The "Heatmap and PCA" page of a finished sRNAbench job: clustered heatmap, PCA / classical MDS and
sample-sample correlation of the job's expression tables (microRNAs, tRNAs, other libraries).

Everything is computed per request from the job's matrices (at most SRNABENCH_MAX_SAMPLES samples and MAX_ROWS
rows in a heatmap), so there is no background job. Settings come from the page's form as a query string; parse()
checks them against fixed choices, so nothing from the request reaches a path or a numpy call unchecked.
"""
from __future__ import annotations

import io
import json
import os
import re
import statistics
import tempfile
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import dendrogram, linkage
from scipy.spatial.distance import pdist, squareform
from scipy.stats import rankdata

from jobs.models import Job

from .de import Parent, load_de_summary
from .summary import BENCH_DIR, job_path, results_json

TABLES = {
    "rpm_total": ("mirna_RPM_total_adj.tsv", "microRNAs · RPM (reads in analysis)"),
    "rpm_lib": ("mirna_RPM_lib_adj.tsv", "microRNAs · RPM (microRNA reads)"),
}
# tRNA and other library tables: built on first use from the samples' sense expression files (reads that map
# to several references shared out, RPM of the reads in analysis) and kept in the job's CACHE_DIR
LIBRARY_SECTIONS = {"trna": "tRNAs", "libs": "Other RNAs"}
LIBRARY_COLUMN = "RPM_total_adj"
REFERENCE_RE = re.compile(r"^[A-Za-z0-9._-]{1,150}$")
CACHE_DIR = "explore"
DISCOVER_SAMPLES = 5
ROW_COUNTS = (10, 20, 30, 50, 100, 200, 500)
FEATURE_COUNTS = (50, 100, 200, 500, 0)  # 0 = all
MAX_ROWS = 500
MAX_NAMES = 500
DISTANCES = {"euclidean": "Euclidean distance", "manhattan": "Manhattan distance",
             "pearson": "Pearson correlation distance (1 − r)", "spearman": "Spearman correlation distance (1 − ρ)",
             "cosine": "cosine distance"}
MDS_DISTANCES = ("euclidean", "manhattan", "pearson", "spearman")
SHORT_DISTANCES = {"euclidean": "Euclidean", "manhattan": "Manhattan", "pearson": "Pearson (1 − r)",
                   "spearman": "Spearman (1 − ρ)", "cosine": "Cosine (1 − cos)"}
VALUE_LABELS = {"z": "z-score per row", "log": "log2(RPM + 1)", "rpm": "RPM"}
LINKAGES = {"complete": "complete", "average": "average", "single": "single", "ward": "Ward"}
VALUES = {"z": "z-scores of log2(RPM + 1) per row", "log": "log2(RPM + 1)", "rpm": "RPM"}
MAX_COMPONENTS = 10
FLAG_FACTOR = 3.0  # correlation tab: mean r within the group below median - FLAG_FACTOR x scaled MAD ...
FLAG_MIN_GAP = 0.01  # ... and at least this far below the median (small groups often have a MAD near 0)
Z_CLIP = 3.0


class ExploreError(ValueError):
    """A setting or a selection the page cannot draw; the message is shown to the user."""


# ---------------------------------------------------------------------------
# what the page offers for a job

def available_tables(job: Job) -> list[tuple[str, str]]:
    d = job.directory()
    return [(key, label) for key, (name, label) in TABLES.items() if (d / name).is_file()] + library_tables(job)


def table_group(table: str) -> str:
    """Tables with the same rows: both microRNA tables are "mirna", a library table is its own group."""
    return "mirna" if table in TABLES else table


def nouns(table: str) -> tuple[str, str]:
    if table in TABLES:
        return "microRNA", "microRNAs"
    if table.startswith("trna:"):
        return "tRNA", "tRNAs"
    return "feature", "features"


def _sample_names(job: Job) -> list[str]:
    return [s["name"] for s in job.inputs.get("samples", []) if isinstance(s, dict) and s.get("name")]


def _write_atomic(path, text: str) -> None:
    """Cache files are written by the web server; a failure only means the next request computes again."""
    try:
        path.parent.mkdir(exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError:
        pass


def library_tables(job: Job) -> list[tuple[str, str]]:
    """(key, label) of the tRNA and other library references of a finished job ("trna:<ref>", "libs:<ref>")."""
    cache = job.directory() / CACHE_DIR / "tables.json"
    try:
        return [(k, v) for k, v in json.loads(cache.read_text())]
    except (OSError, ValueError, TypeError):
        pass
    found = {}
    for name in _sample_names(job)[:DISCOVER_SAMPLES]:
        res = results_json(job.directory(), name) or {}
        for section, word in LIBRARY_SECTIONS.items():
            for ref, sec in (res.get(section) or {}).items():
                if not REFERENCE_RE.match(str(ref)) or not isinstance(sec, dict):
                    continue
                if not (((sec.get("files") or {}).get("senseMA") or {}).get("name")):
                    continue
                desc = (sec.get("reference") or {}).get("short_desc") or ref
                found.setdefault(f"{section}:{ref}", f"{word} · {desc}")
    out = sorted(found.items(), key=lambda kv: (not kv[0].startswith("trna:"), kv[1].lower()))
    _write_atomic(cache, json.dumps(out))
    return out


def _sample_library_column(job: Job, name: str, section: str, ref: str) -> pd.Series:
    """RPM per reference of one sample; empty when the sample has no reads (or no file) for this library."""
    directory = job.directory()
    res = results_json(directory, name) or {}
    sec = (res.get(section) or {}).get(ref) or {}
    path = job_path(directory, (((sec.get("files") or {}).get("senseMA") or {}).get("name")))
    if path is None:
        return pd.Series(dtype=float)
    try:
        path = path.resolve()
        if not path.is_relative_to((directory / BENCH_DIR / name).resolve()) or not path.stat().st_size:
            return pd.Series(dtype=float)
        df = pd.read_csv(path, sep="\t")
    except (OSError, ValueError):
        return pd.Series(dtype=float)
    if LIBRARY_COLUMN not in df.columns or not len(df.columns):
        return pd.Series(dtype=float)
    values = pd.to_numeric(df[LIBRARY_COLUMN], errors="coerce").fillna(0)
    return values.groupby(df.iloc[:, 0].astype(str)).sum()


def library_matrix(job: Job, table: str) -> pd.DataFrame:
    """References x samples RPM table of a library, from the cache or built from the samples' files."""
    section, ref = table.split(":", 1)
    cache = job.directory() / CACHE_DIR / f"{section}__{ref}.tsv"
    try:
        return pd.read_csv(cache, sep="\t", index_col=0)
    except (OSError, ValueError):
        pass
    names = _sample_names(job)
    m = pd.DataFrame({n: _sample_library_column(job, n, section, ref) for n in names}).fillna(0)
    m = m.reindex(columns=names, fill_value=0)
    m.index.name = "name"
    _write_atomic(cache, m.to_csv(sep="\t"))
    return m


def de_sources(job: Job) -> list[dict]:
    """Comparisons of the finished sRNAde jobs on this job: rows for the heatmap ("group": the table they fit)."""
    out = []
    for child in job.children.filter(tool="srnade", status=Job.DONE).order_by("-id"):
        summary = load_de_summary(child)
        if not summary:
            continue
        by_id = {a["id"]: a for a in summary["analyses"]}
        for i, c in enumerate(summary["comparisons"]):
            if c["library"] == "mirna":
                group = "mirna"
            elif c["library"] in LIBRARY_SECTIONS and c.get("strand", "") in ("", "sense"):
                group = f"{c['library']}:{c['reference']}"
            else:
                continue
            label = f"{c['a']} vs {c['b']}" + (f" · {c['reference_label']}" if c.get("reference_label") else "")
            methods = [by_id[a] for a in c["analyses"] if a in by_id]
            with_stats = [a for a in methods if a["stats"]]
            if len(with_stats) > 1:
                out.append({"key": f"{child.slug}:{i}:consensus", "job": child.slug, "group": group,
                            "label": f"{label} · consensus of {len(with_stats)} methods"})
            for a in with_stats:
                out.append({"key": f"{child.slug}:{i}:{a['method']}", "job": child.slug, "group": group,
                            "label": f"{label} · {a['method']}"})
    return out


def de_rows(job: Job, key: str, group: str = "mirna") -> tuple[list[str], str]:
    """(names, description) of the significant references of one sRNAde comparison of this job."""
    try:
        slug, index, method = key.split(":", 2)
        index = int(index)
    except ValueError:
        raise ExploreError("Choose an sRNAde result.")
    child = job.children.filter(tool="srnade", status=Job.DONE, slug=slug).first()
    summary = load_de_summary(child) if child else None
    if not summary or not 0 <= index < len(summary["comparisons"]):
        raise ExploreError("This sRNAde result is no longer available.")
    c = summary["comparisons"][index]
    if group != ("mirna" if c["library"] == "mirna" else f"{c['library']}:{c['reference']}"):
        raise ExploreError("This sRNAde result is about another table; choose one that fits the expression table.")
    fdr, lfc_min = summary["fdr"], summary["log2fc"]
    if method == "consensus":
        names = list(c["consensus_up"]) + list(c["consensus_down"])
        what = "consensus of all methods"
    else:
        a = next((x for x in summary["analyses"] if x["id"] in c["analyses"] and x["method"] == method), None)
        if a is None:
            raise ExploreError("This sRNAde result is no longer available.")
        names = [r[0] for r in a["rows"] if r[5] is not None and r[5] < fdr and abs(r[3] or 0) >= lfc_min]
        what = method
    return names, f"significant in sRNAde job {slug} ({c['a']} vs {c['b']}, {what})"


# ---------------------------------------------------------------------------
# settings

@dataclass
class Settings:
    view: str = "heatmap"
    table: str = "rpm_total"
    samples: list[str] = field(default_factory=list)
    # heatmap
    rows: str = "top"
    n: int = 50
    de: str = ""
    names: list[str] = field(default_factory=list)
    values: str = "z"
    color_scale: str = "linear"
    cluster_rows: bool = True
    row_dist: str = "euclidean"
    row_link: str = "complete"
    row_tree: bool = True
    cluster_cols: bool = True
    col_dist: str = "pearson"
    col_link: str = "average"
    col_tree: bool = True
    order_by: str = ""
    anno: list[str] = field(default_factory=list)
    # PCA / MDS
    method: str = "pca"
    pca_n: int = 500
    scale: bool = False
    mds_dist: str = "euclidean"
    # correlation
    corr_n: int = 0
    corr_method: str = "pearson"
    corr_cluster: bool = True
    group_by: str = ""


def _choice(value, allowed, default):
    return value if value in allowed else default


def _int_choice(value, allowed, default):
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return v if v in allowed else default


def parse(q, parent: Parent, tables: list[tuple[str, str]]) -> Settings:
    """Settings from a QueryDict; unknown values fall back to the defaults. Checkboxes count only when the
    form says it sent them (field "form"), so a bare link gets the defaults."""
    s = Settings()
    columns = parent.columns
    names = [x["name"] for x in parent.samples]
    form = q.get("form") == "1"

    def flag(key, default):
        return key in q if form else default

    s.view = _choice(q.get("view"), ("heatmap", "pca", "corr"), "heatmap")
    s.table = _choice(q.get("table"), [k for k, _ in tables], tables[0][0] if tables else "")
    chosen = set(q.getlist("s"))
    s.samples = [n for n in names if n in chosen] if chosen else names
    s.rows = _choice(q.get("rows"), ("top", "de", "list"), "top")
    s.n = _int_choice(q.get("n"), ROW_COUNTS, 50)
    s.de = q.get("de", "")[:200]
    s.names = [x for x in (q.get("names", "")[:40000]).replace(",", "\n").replace(";", "\n").split() if x][:MAX_NAMES]
    s.values = _choice(q.get("values"), VALUES, "z")
    s.color_scale = _choice(q.get("color_scale"), ("linear", "log"), "linear")
    s.cluster_rows = flag("cluster_rows", True)
    s.row_dist = _choice(q.get("row_dist"), DISTANCES, "euclidean")
    s.row_link = _choice(q.get("row_link"), LINKAGES, "complete")
    s.row_tree = flag("row_tree", True)
    s.cluster_cols = flag("cluster_cols", True)
    s.col_dist = _choice(q.get("col_dist"), DISTANCES, "pearson")
    s.col_link = _choice(q.get("col_link"), LINKAGES, "average")
    s.col_tree = flag("col_tree", True)
    s.order_by = _choice(q.get("order_by"), ["name"] + columns, columns[0] if columns else "name")
    s.anno = [c for c in q.getlist("anno") if c in columns] if form else columns[:2]
    s.method = _choice(q.get("method"), ("pca", "mds"), "pca")
    s.pca_n = _int_choice(q.get("pca_n"), FEATURE_COUNTS, 500)
    s.scale = flag("scale", False)
    s.mds_dist = _choice(q.get("mds_dist"), MDS_DISTANCES, "euclidean")
    s.corr_n = _int_choice(q.get("corr_n"), FEATURE_COUNTS, 0)
    s.corr_method = _choice(q.get("corr_method"), ("pearson", "spearman"), "pearson")
    s.corr_cluster = flag("corr_cluster", True)
    s.group_by = _choice(q.get("group_by"), columns, columns[0] if columns else "")
    # Ward is defined for Euclidean distances only
    if s.row_link == "ward" and s.row_dist != "euclidean":
        s.row_link = "average"
    if s.col_link == "ward" and s.col_dist != "euclidean":
        s.col_link = "average"
    return s


# ---------------------------------------------------------------------------
# computation

def load_rpm(job: Job, table: str, samples: list[str]) -> pd.DataFrame:
    """RPM table (rows x selected samples), rows without reads in the selection dropped."""
    try:
        if table in TABLES:
            m = pd.read_csv(job.directory() / TABLES[table][0], sep="\t", index_col=0)
        elif table in dict(library_tables(job)):
            m = library_matrix(job, table)
        else:
            raise ExploreError("This job has no expression table to show.")
    except (OSError, ValueError) as e:
        if isinstance(e, ExploreError):
            raise
        raise ExploreError("The expression table of this job could not be read.")
    m = m.apply(pd.to_numeric, errors="coerce").fillna(0).clip(lower=0)
    m = m[~m.index.duplicated()]
    cols = [n for n in samples if n in m.columns]
    if len(cols) < 2:
        raise ExploreError("Select at least two samples.")
    m = m[cols]
    return m[(m > 0).any(axis=1)]


def _top_variable(rpm: pd.DataFrame, n: int) -> list[str]:
    var = np.log2(rpm + 1).var(axis=1).sort_values(ascending=False, kind="stable")
    return list(var.index[:n] if n else var.index)


def _distances(x: np.ndarray, kind: str) -> np.ndarray:
    """Condensed distance matrix between the rows of x."""
    if kind == "spearman":
        x, kind = rankdata(x, axis=1), "pearson"
    metric = {"euclidean": "euclidean", "manhattan": "cityblock", "pearson": "correlation", "cosine": "cosine"}[kind]
    with np.errstate(invalid="ignore", divide="ignore"):
        d = pdist(x, metric=metric)
    return np.nan_to_num(d, nan=1.0, posinf=1.0)  # constant or empty rows: correlation/cosine undefined


def _tree(x: np.ndarray, dist: str, link: str):
    """(leaf order, dendrogram coordinates) of a hierarchical clustering of the rows of x."""
    if len(x) < 2:
        return list(range(len(x))), None
    z = linkage(_distances(x, dist), method=link)
    d = dendrogram(z, no_plot=True)
    return [int(i) for i in d["leaves"]], {"icoord": _round(d["icoord"], 2), "dcoord": _round(d["dcoord"], 4)}


def _round(a, digits: int):
    arr = np.asarray(a, dtype=float)
    out = np.round(arr, digits).astype(object)
    out[~np.isfinite(arr)] = None
    return out.tolist()


def _annotations(parent: Parent, columns: list[str], samples: list[str]) -> list[dict]:
    ann = {s["name"]: s["annotations"] for s in parent.samples}
    return [{"column": c, "values": [str(ann.get(n, {}).get(c, "")) for n in samples]} for c in columns]


def _sorted_samples(parent: Parent, samples: list[str], by: str) -> list[str]:
    if by == "name" or not by:
        return sorted(samples)
    ann = {s["name"]: s["annotations"] for s in parent.samples}
    return sorted(samples, key=lambda n: (str(ann.get(n, {}).get(by, "")) == "", str(ann.get(n, {}).get(by, "")), n))


def heatmap(job: Job, parent: Parent, s: Settings) -> dict:
    rpm = load_rpm(job, s.table, s.samples)
    one, many = nouns(s.table)
    note = ""
    if s.rows == "top":
        rows = _top_variable(rpm, s.n)
        what = f"The {len(rows)} most variable {many}"
    elif s.rows == "de":
        wanted, source = de_rows(job, s.de, table_group(s.table))
        rows = [r for r in wanted if r in rpm.index]
        what = f"{len(rows)} {many} {source}"
        if len(rows) < len(wanted):
            note = f"{len(wanted) - len(rows)} of them have no reads in the selected samples."
        rows = rows[:MAX_ROWS]
    else:
        rows, missing = [], []
        for name in s.names:
            (rows if name in rpm.index else missing).append(name)
        rows = list(dict.fromkeys(rows))
        what = f"{len(rows)} {many} from your list"
        if missing:
            note = f"Not in this table or without reads: {', '.join(missing[:20])}" + (" …" if len(missing) > 20 else "")
    if len(rows) < 2:
        raise ExploreError((note + ". " if note else "") + f"The heatmap needs at least two {many}.")

    sub = rpm.loc[rows]
    logv = np.log2(sub.to_numpy(dtype=float) + 1)
    if s.values == "rpm":
        vals = sub.to_numpy(dtype=float)
    elif s.values == "log":
        vals = logv
    else:
        sd = logv.std(axis=1, ddof=1, keepdims=True)
        sd[sd == 0] = 1
        vals = np.clip((logv - logv.mean(axis=1, keepdims=True)) / sd, -Z_CLIP, Z_CLIP)

    samples = list(sub.columns)
    row_order, row_tree = list(range(len(rows))), None
    if s.cluster_rows:
        row_order, row_tree = _tree(vals, s.row_dist, s.row_link)
    if s.cluster_cols:
        col_order, col_tree = _tree(vals.T, s.col_dist, s.col_link)
    else:
        ordered = _sorted_samples(parent, samples, s.order_by)
        col_order, col_tree = [samples.index(n) for n in ordered], None
    vals = vals[np.ix_(row_order, col_order)]
    rpm_shown = sub.to_numpy(dtype=float)[np.ix_(row_order, col_order)]
    rows = [rows[i] for i in row_order]
    samples = [samples[j] for j in col_order]

    parts = []
    if s.cluster_rows:
        parts.append(f"{many}: {LINKAGES[s.row_link]} linkage, {DISTANCES[s.row_dist]}")
    if s.cluster_cols:
        parts.append(f"samples: {LINKAGES[s.col_link]} linkage, {DISTANCES[s.col_dist]}")
    method = f"Colours show {VALUES[s.values]}" + (f" (clipped at ±{Z_CLIP:g})" if s.values == "z" else "") + ". "
    method += f"Hierarchical clustering of {'; '.join(parts)}." if parts else "No clustering."
    return {
        "view": "heatmap", "title": what, "noun": one, "note": note, "method": method,
        "rows": rows, "samples": samples, "values": s.values, "color_scale": s.color_scale,
        "z": _round(vals, 3), "rpm": _round(rpm_shown, 2),
        "row_tree": row_tree if s.cluster_rows and s.row_tree else None,
        "col_tree": col_tree if s.cluster_cols and s.col_tree else None,
        "annotations": _annotations(parent, s.anno, samples),
    }


def _classical_mds(d: np.ndarray):
    n = len(d)
    j = np.eye(n) - np.ones((n, n)) / n
    b = -0.5 * j @ (d ** 2) @ j
    w, v = np.linalg.eigh(b)
    order = np.argsort(w)[::-1]
    return w[order], v[:, order]


def pca(job: Job, parent: Parent, s: Settings) -> dict:
    rpm = load_rpm(job, s.table, s.samples)
    if rpm.shape[1] < 3:
        raise ExploreError("PCA and MDS need at least three samples.")
    one, many = nouns(s.table)
    rows = _top_variable(rpm, s.pca_n)
    if len(rows) < 2:
        raise ExploreError(f"Too few {many} with reads in the selected samples.")
    x = np.log2(rpm.loc[rows].to_numpy(dtype=float).T + 1)  # samples x microRNAs
    centred = x - x.mean(axis=0)
    if s.scale:
        sd = x.std(axis=0, ddof=1)
        sd[sd == 0] = 1
        centred = centred / sd
    k = min(MAX_COMPONENTS, len(x) - 1)
    loadings = {}
    if s.method == "pca":
        u, sv, vt = np.linalg.svd(centred, full_matrices=False)
        eig = sv ** 2
        share = eig / max(float(eig.sum()), 1e-12)
        coords = u[:, :k] * sv[:k]
        for c in range(min(k, len(vt))):
            top = np.argsort(-np.abs(vt[c]))[:10]
            loadings[str(c + 1)] = [[rows[i], round(float(vt[c][i]), 4)] for i in top]
        prefix = "PC"
        method = (f"PCA of log2(RPM + 1) of {'all ' + str(len(rows)) if not s.pca_n or len(rows) < s.pca_n else 'the ' + str(len(rows)) + ' most variable'} "
                  f"{many}, centred{' and scaled to unit variance' if s.scale else ''} per {one}. "
                  "Percentages: share of the total variance.")
    else:
        data = centred if s.scale else x
        d = squareform(_distances(data, s.mds_dist))
        w, v = _classical_mds(d)
        pos = np.clip(w, 0, None)
        share = pos / max(float(pos.sum()), 1e-12)
        coords = v[:, :k] * np.sqrt(pos[:k])
        prefix = "MDS"
        method = (f"Classical MDS (principal coordinates) on {DISTANCES[s.mds_dist]}s between samples, "
                  f"log2(RPM + 1) of {'all ' + str(len(rows)) if not s.pca_n or len(rows) < s.pca_n else 'the ' + str(len(rows)) + ' most variable'} {many}"
                  f"{', scaled per ' + one if s.scale else ''}. Percentages: share of the positive eigenvalues.")
    samples = list(rpm.columns)
    return {
        "view": "pca", "noun": one, "method_name": s.method, "prefix": prefix, "method": method, "features": len(rows),
        "samples": samples, "coords": _round(coords.T, 4), "share": _round(share[:k], 4),
        "loadings": loadings, "annotations": _annotations(parent, parent.columns, samples),
    }


def _outliers(within, group_of):
    """Samples whose mean within-group correlation is far below the median of their group (groups of >= 3)."""
    flagged = set()
    for g in set(group_of.values()):
        names = [n for n in within if group_of[n] == g]
        if len(names) < 3:
            continue
        vals = [within[n] for n in names]
        med = statistics.median(vals)
        mad = statistics.median(abs(v - med) for v in vals) * 1.4826
        limit = med - max(FLAG_FACTOR * mad, FLAG_MIN_GAP)
        flagged |= {n for n in names if within[n] < limit}
    return flagged


def correlation(job: Job, parent: Parent, s: Settings) -> dict:
    rpm = load_rpm(job, s.table, s.samples)
    one, many = nouns(s.table)
    rows = _top_variable(rpm, s.corr_n)
    if len(rows) < 3:
        raise ExploreError(f"Too few {many} with reads in the selected samples.")
    x = np.log2(rpm.loc[rows].to_numpy(dtype=float).T + 1)
    if s.corr_method == "spearman":
        x = rankdata(x, axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.nan_to_num(np.corrcoef(x), nan=0.0)
    np.fill_diagonal(r, 1.0)
    samples = list(rpm.columns)
    order, tree = list(range(len(samples))), None
    if s.corr_cluster:
        z = linkage(squareform(np.clip(1 - r, 0, None), checks=False), method="average")
        d = dendrogram(z, no_plot=True)
        order = [int(i) for i in d["leaves"]]
        tree = {"icoord": _round(d["icoord"], 2), "dcoord": _round(d["dcoord"], 4)}
    else:
        ordered = _sorted_samples(parent, samples, s.order_by)
        order = [samples.index(n) for n in ordered]

    # mean correlation with the other samples of the same group; flag the ones far below their group
    ann = {p["name"]: p["annotations"] for p in parent.samples}
    group_of = {n: str(ann.get(n, {}).get(s.group_by, "")) if s.group_by else "" for n in samples}
    idx = {n: i for i, n in enumerate(samples)}
    within = {}
    for n in samples:
        mates = [m for m in samples if m != n and group_of[m] == group_of[n]]
        if mates:
            within[n] = float(np.mean([r[idx[n], idx[m]] for m in mates]))
    flagged = _outliers(within, group_of)
    similar = sorted(({"name": n, "group": group_of[n], "r": round(within[n], 4), "flag": n in flagged}
                      for n in within), key=lambda x: x["r"])

    shown = [samples[i] for i in order]
    word = "Pearson" if s.corr_method == "pearson" else "Spearman"
    return {
        "view": "corr", "noun": one, "samples": shown, "r": _round(r[np.ix_(order, order)], 4), "tree": tree,
        "symbol": "r" if s.corr_method == "pearson" else "ρ",
        "title": f"{word} correlation between samples (log2(RPM + 1), "
                 f"{'all ' + str(len(rows)) if not s.corr_n or len(rows) < s.corr_n else str(len(rows)) + ' most variable'} {many})",
        "method": ("Samples clustered with average linkage on 1 − r. " if s.corr_cluster else "")
                  + (f"Mean correlation within the groups of “{s.group_by}”." if s.group_by else ""),
        "group_by": s.group_by, "similar": similar, "flagged": len(flagged),
        "annotations": _annotations(parent, s.anno, shown),
    }


VIEWS = {"heatmap": heatmap, "pca": pca, "corr": correlation}


def compute(job: Job, parent: Parent, s: Settings) -> dict:
    return VIEWS[s.view](job, parent, s)


def as_tsv(data: dict) -> str:
    """The numbers behind the current view, as a TSV file."""
    buf = io.StringIO()
    if data["view"] == "heatmap":
        pd.DataFrame(data["z"], index=data["rows"], columns=data["samples"]).to_csv(
            buf, sep="\t", index_label=f"{data['noun']} ({data['values']})")
    elif data["view"] == "pca":
        cols = [f"{data['prefix']}{i + 1}" for i in range(len(data["coords"]))]
        frame = pd.DataFrame(np.array(data["coords"], dtype=float).T, index=data["samples"], columns=cols)
        for a in data["annotations"]:
            frame[a["column"]] = a["values"]
        frame.to_csv(buf, sep="\t", index_label="sample")
    else:
        pd.DataFrame(data["r"], index=data["samples"], columns=data["samples"]).to_csv(
            buf, sep="\t", index_label="sample")
    return buf.getvalue()
