"""Quality features of small RNA-seq samples (the "Quality (mirnaQC)" tab).

One function, `features()`, computes the features both for the samples of a web sRNAbench job and for the miSRA
experiments of the background, so the percentiles compare like with like. Inputs are normalised into `SampleData`
by `from_job_sample()` (web) or by the background builder (miSRA rows); both read the same sRNAbench outputs
(results.json, stat/mapping_stat.tsv, stat/reads_length.tsv, <sp>_mgdb.tsv, <sp>_mgdb_isosummary.json).
Plan: ~/claude_projects/www/mirnaqc/plan.md.
"""
from __future__ import annotations

import json
import math
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

# settings that change the features; the miSRA background used these (= web defaults). The microRNA database
# (mirdb) is not among them: background rows keep their mirdb and a job is compared with rows of its own mirdb.
MIRNA_DBS = ("mgdb", "mirbase", "pmiren", "mircarta")  # = misradb2 table names
REFERENCE_SETTINGS = {"mm": 1, "mirna_align_type_bowtie": "n", "mirna_align_seed_length": 20,
                      "min_read_length": 15, "min_read_count": 1}
MISRA_PREPROC_KEYS = ("raw_reads", "adapter_trimmed_reads", "not_adapter_trimmed_reads", "adapter_filtered_reads",
                      "adapter_dimer_reads", "ultra_short_reads", "low_complexity_filtered",
                      "quality_filtered_reads", "length_filtered_reads", "umi_filtered_reads")
MIRNA_FEATURES_SETTINGS = ("mirdb", "mm", "mirna_align_type_bowtie", "mirna_align_seed_length")

LONG_RNA = ("rRNA", "mRNA", "lnc_RNA", "antisense_RNA", "pseudogene", "intron")  # degradation fragments
HEMOLYSIS = ("Mir-451_5p", "Mir-23-P3_3p")  # miR-451a / miR-23a-3p (MIMAT0000078), species prefix added


@dataclass(frozen=True)
class Feature:
    key: str
    label: str
    section: str
    good: str | None          # "high", "low" or None (neutral: percentile without colour)
    floor_abs: float = 0.0    # minimal meaningful difference from the background median (absolute)
    floor_rel: float = 0.0    # ... or relative to the median
    unit: str = ""


def _pct(key, label, section, good):
    return Feature(key, label, section, good, floor_abs=2.0, unit="%")


def _cnt(key, label, section, good, unit=""):
    return Feature(key, label, section, good, floor_rel=0.10, unit=unit)


FEATURES = [
    _cnt("raw_reads", "Raw reads", "Yield", "high"),
    _pct("reads_pct", "Reads in analysis", "Yield", "high"),
    _pct("mirna_pct", "microRNA reads", "Yield", "high"),
    _cnt("mirnas_detected", "microRNAs detected (≥ 1 read)", "Yield", "high"),
    _cnt("mirnas_detected10", "microRNAs detected (≥ 10 reads)", "Yield", "high"),
    _pct("dimers_pct", "Adapter dimers", "Library quality", "low"),
    _pct("ultrashort_pct", "Ultra-short reads (< 15 nt)", "Library quality", "low"),
    _pct("short_pct", "Short reads (15–17 nt)", "Library quality", "low"),
    _pct("rrna_pct", "rRNA", "Library quality", "low"),
    _pct("trna_pct", "tRNA", "Library quality", None),
    _pct("unassigned_pct", "Unassigned", "Library quality", "low"),
    _pct("no_adapter_pct", "Reads without adapter", "Library quality", "low"),
    _cnt("reads_per_unique", "Reads per unique read", "Complexity", None),
    _pct("top1_pct", "Top microRNA", "Complexity", "low"),
    _pct("top5_pct", "Top 5 microRNAs", "Complexity", "low"),
    _pct("top20_pct", "Top 20 microRNAs", "Complexity", "low"),
    _cnt("n50", "microRNAs for 50 % of microRNA reads", "Complexity", "high"),
    _cnt("n75", "microRNAs for 75 %", "Complexity", "high"),
    _cnt("n95", "microRNAs for 95 %", "Complexity", "high"),
    _pct("peak_pct", "microRNA peak (21–23 nt)", "Length", "high"),
    Feature("length_mode", "Modal read length", "Length", None, floor_abs=1.0, unit="nt"),
    _pct("umi_dup_pct", "PCR duplicates (UMI)", "Library quality", "low"),
    _pct("fragment_pct", "Short fragments (15–19 nt of 15–24 nt)", "Integrity", "low"),
    _pct("long_rna_pct", "Long-RNA fragments", "Integrity", "low"),
    _pct("lv3p_pct", "microRNA 3′ length variants", "Integrity", "low"),
    _pct("lv5p_pct", "microRNA 5′ variants", "Integrity", "low"),
    _pct("nucvar_pct", "microRNA nucleotide variants (error proxy)", "Integrity", "low"),
    _pct("nta_a_pct", "Non-templated 3′ A", "isomiRs", None),
    _pct("nta_u_pct", "Non-templated 3′ U", "isomiRs", None),
    _pct("mirna_antisense_pct", "Antisense microRNA reads", "Strand", "low"),
    _pct("long_antisense_pct", "Antisense long-RNA fragments", "Strand", None),
    Feature("hemolysis", "Hemolysis ratio log2(miR-451a / miR-23a-3p)", "Biofluid", "low", floor_abs=0.15),
    _pct("genome_pct", "Genome", "Contamination", "high"),
    _pct("bacteria_pct", "Bacteria", "Contamination", "low"),
    _pct("virus_pct", "Virus", "Contamination", "low"),
]
FEATURE = {f.key: f for f in FEATURES}
# derived from the percentiles of INTEGRITY_PARTS (not by features()): 0 = most degraded, 100 = least
INTEGRITY = Feature("integrity", "Integrity index (0 = most degraded)", "Integrity", "high", floor_abs=5.0)
FEATURE[INTEGRITY.key] = INTEGRITY
INTEGRITY_PARTS = ("fragment_pct", "long_rna_pct", "lv3p_pct", "lv5p_pct")
CORE = ("reads_pct", "mirna_pct", "dimers_pct", "mirnas_detected", "integrity")  # the "failed" rule


@dataclass
class SampleData:
    """The sRNAbench numbers of one sample (web) or experiment (miSRA), as the features need them."""
    results: dict                                         # results.json (rc, ur, preproc, mirna, parameters)
    classes: dict[str, float] = field(default_factory=dict)   # rna_type (with _+/_-) -> rc
    lengths: dict[int, float] = field(default_factory=dict)   # read length -> rc (reads in analysis)
    mature: dict[str, float] = field(default_factory=dict)    # mature microRNA -> RCadj
    iso: dict[str, dict] = field(default_factory=dict)        # mature microRNA -> {isomiR class: reads}
    contamination: dict[str, float] = field(default_factory=dict)  # {"genome"|"bacteria"|"virus": %}
    species: str = ""                                     # microRNA name prefix, e.g. "Hsa"


def _num(value) -> float:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return 0.0
    return x if math.isfinite(x) else 0.0


def _share(part: float, total: float) -> float | None:
    return 100.0 * part / total if total > 0 else None


def _strand_split(classes: dict[str, float], bases: tuple[str, ...]) -> tuple[float, float]:
    sense = anti = 0.0
    for rna_type, rc in classes.items():
        base, _, strand = rna_type.rpartition("_")
        if base in bases:
            if strand == "+":
                sense += rc
            elif strand == "-":
                anti += rc
    return sense, anti


def features(d: SampleData) -> dict[str, float | None]:
    """All features of one sample; None where the input does not allow it (e.g. no UMIs, no genome)."""
    res, pre = d.results, d.results.get("preproc") or {}
    raw, reads, unique = _num(pre.get("raw_reads")), _num(res.get("rc")), _num(res.get("ur"))
    mirna = next(iter((res.get("mirna") or {}).values()), {}) or {}
    mirna_reads = _num(mirna.get("rcadj_mature", mirna.get("rcadj")))
    f: dict[str, float | None] = {
        "raw_reads": raw or None,
        "reads_pct": _share(reads, raw),
        "mirna_pct": _share(mirna_reads, reads),
        "dimers_pct": _share(_num(pre.get("adapter_dimer_reads")), raw),
        "ultrashort_pct": _share(_num(pre.get("ultra_short_reads")), raw),
        "no_adapter_pct": _share(_num(pre.get("not_adapter_trimmed_reads")), raw),
        "reads_per_unique": reads / unique if unique else None,
        "umi_dup_pct": _share(_num(pre.get("umi_filtered_reads")), _num(pre.get("adapter_trimmed_reads")))
        if _num(pre.get("umi_filtered_reads")) else None,
    }
    # RNA classes (% of reads in analysis)
    by_base: dict[str, float] = {}
    for rna_type, rc in d.classes.items():
        base = rna_type.rpartition("_")[0] if rna_type.endswith(("_+", "_-")) else rna_type
        by_base[base] = by_base.get(base, 0.0) + rc
    f["rrna_pct"] = _share(by_base.get("rRNA", 0.0) + by_base.get("mt_rRNA", 0.0), reads)
    f["trna_pct"] = _share(by_base.get("tRNA", 0.0) + by_base.get("mt_tRNA", 0.0), reads)
    f["unassigned_pct"] = _share(by_base.get("unassigned", 0.0), reads) if d.classes else None
    f["long_rna_pct"] = _share(sum(by_base.get(b, 0.0) for b in LONG_RNA), reads) if d.classes else None
    sense, anti = _strand_split(d.classes, LONG_RNA)
    f["long_antisense_pct"] = _share(anti, sense + anti)
    m_plus, m_minus = _num(mirna.get("rcadj_plus")), _num(mirna.get("rcadj_minus"))
    f["mirna_antisense_pct"] = _share(m_minus, m_plus + m_minus)
    # read lengths
    total = sum(d.lengths.values())
    span = lambda lo, hi: sum(rc for n, rc in d.lengths.items() if lo <= n <= hi)  # noqa: E731
    f["short_pct"] = _share(span(15, 17), total)
    f["peak_pct"] = _share(span(21, 23), total)
    f["fragment_pct"] = _share(span(15, 19), span(15, 24))
    f["length_mode"] = float(max(d.lengths, key=d.lengths.get)) if total else None
    # microRNA complexity
    counts = sorted((v for v in d.mature.values() if v > 0), reverse=True)
    f["mirnas_detected"] = float(len(counts)) if d.mature else None
    f["mirnas_detected10"] = float(sum(v >= 10 for v in counts)) if d.mature else None
    msum = sum(counts)
    for n in (1, 5, 20):
        f[f"top{n}_pct"] = _share(sum(counts[:n]), msum)
    for q in (50, 75, 95):
        f[f"n{q}"] = None
        if msum:
            run = 0.0
            for i, v in enumerate(counts, 1):
                run += v
                if run >= msum * q / 100:
                    f[f"n{q}"] = float(i)
                    break
    # isomiRs (the classes partition each microRNA's reads)
    iso_tot: dict[str, float] = {}
    for parts in d.iso.values():
        for k, v in (parts or {}).items():
            iso_tot[k] = iso_tot.get(k, 0.0) + _num(v)
    itotal = sum(iso_tot.values())
    f["lv3p_pct"] = _share(iso_tot.get("lv3p", 0.0), itotal)
    f["lv5p_pct"] = _share(iso_tot.get("lv5p", 0.0), itotal)
    f["nucvar_pct"] = _share(iso_tot.get("NucVar", 0.0), itotal)
    f["nta_a_pct"] = _share(iso_tot.get("nta#A", 0.0), itotal)
    f["nta_u_pct"] = _share(iso_tot.get("nta#T", 0.0) + iso_tot.get("nta#U", 0.0), itotal)
    # hemolysis; miSRA's mgdb keeps only detected microRNAs, so a missing one counts as 0 reads
    a, b = (d.mature.get(f"{d.species}-{n}", 0.0) for n in HEMOLYSIS)
    f["hemolysis"] = math.log2((a + 1) / (b + 1)) if d.species and a + b > 0 else None
    for k in ("genome", "bacteria", "virus"):
        f[f"{k}_pct"] = d.contamination.get(k)
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in f.items()}


def _tsv_rows(path: Path | None) -> list[dict]:
    if not path or not path.is_file():
        return []
    import csv
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def lengths_from_rows(rows: list[dict]) -> dict[int, float]:
    """stat/reads_length.tsv rows (web) or experiment_analysis.read_lengths["read_length"] (miSRA)."""
    out = {}
    for r in rows:
        try:
            n = int(float(r.get("Read length", r.get("read_length"))))
        except (TypeError, ValueError):
            continue
        if _num(r.get("rc")) > 0:
            out[n] = _num(r.get("rc"))
    return out


def classes_from_rows(rows: list[dict]) -> dict[str, float]:
    """stat/mapping_stat.tsv rows (web) or experiment_analysis.profiling_results (miSRA)."""
    return {str(r["rna_type"]): _num(r.get("rc")) for r in rows if r.get("rna_type")}


def from_job_sample(directory: Path, res: dict, contamination: dict | None = None) -> SampleData:
    """SampleData of one sample of a web sRNAbench job (`res` = its results.json)."""
    from .summary import job_path
    files = lambda section: (res.get(section) or {}).get("files") or {}  # noqa: E731
    classes = classes_from_rows(_tsv_rows(job_path(directory, (files("postproc").get("mapping_stat_total") or {}).get("name"))))
    lengths = lengths_from_rows(_tsv_rows(job_path(directory, (files("preproc").get("read_length") or {}).get("name"))))
    mature: dict[str, float] = {}
    iso: dict[str, dict] = {}
    species = ""
    key, section = next(iter((res.get("mirna") or {}).items()), ("", {}))
    if key:
        species = key.split("_", 1)[0]
        mfiles = (section or {}).get("files") or {}
        for r in _tsv_rows(job_path(directory, (mfiles.get("mature_MA") or {}).get("name"))):
            name = r.get("name") or next(iter(r.values()), "")
            mature[name] = mature.get(name, 0.0) + _num(r.get("RCadj"))
        iso_path = None
        for k, v in mfiles.items():
            if "iso" in k.lower() and str((v or {}).get("name", "")).endswith("isosummary.json"):
                iso_path = job_path(directory, v["name"])
        if iso_path is None and (mfiles.get("mature_MA") or {}).get("name"):
            p = job_path(directory, mfiles["mature_MA"]["name"])
            iso_path = p.with_name(f"{key}_isosummary.json") if p else None
        if iso_path and iso_path.is_file():
            try:
                iso = json.loads(iso_path.read_text())
            except ValueError:
                iso = {}
    return SampleData(results=res, classes=classes, lengths=lengths, mature=mature, iso=iso,
                      contamination=contamination or {}, species=species)


def from_misra(preproc_results: dict, profiling_results: list[dict], read_lengths: dict,
               mature_rows: list[tuple[str, float, str | dict | None]], contamination: dict | None = None,
               ) -> SampleData:
    """SampleData of a miSRA experiment from misradb2: experiment_analysis (preproc_results = its results.json,
    profiling_results, read_lengths) and its mgdb rows (mirna_name, rc_adj, iso_mirs)."""
    mature: dict[str, float] = {}
    iso: dict[str, dict] = {}
    for name, rc_adj, iso_mirs in mature_rows:
        mature[name] = mature.get(name, 0.0) + _num(rc_adj)
        if iso_mirs:
            iso[name] = json.loads(iso_mirs) if isinstance(iso_mirs, str) else iso_mirs
    key = next(iter(preproc_results.get("mirna") or {}), "")
    # miSRA trims adapters and removes UMI duplicates itself, then runs sRNAbench on the trimmed reads, so the
    # preproc counts of its results.json start after that step. Its own counts from the raw reads are in
    # "misra_preproc"; use them, as a web job's sRNAbench counts from the raw reads too.
    own = preproc_results.get("misra_preproc") or {}
    if own.get("raw_reads"):
        pre = dict(preproc_results.get("preproc") or {})
        pre.update({k: own[k] for k in MISRA_PREPROC_KEYS if k in own})
        preproc_results = dict(preproc_results, preproc=pre)
    return SampleData(results=preproc_results, classes=classes_from_rows(profiling_results or []),
                      lengths=lengths_from_rows((read_lengths or {}).get("read_length") or []),
                      mature=mature, iso=iso, contamination=contamination or {},
                      species=key.split("_", 1)[0] if key else "")


# --- settings guard ----------------------------------------------------------------------------------------------

def settings_differences(results: dict) -> dict[str, tuple]:
    """Settings of a job sample that differ from the background's: {key: (job value, background value)}.

    Different microRNA settings (MIRNA_FEATURES_SETTINGS) make the microRNA features incomparable; different length
    or count filters affect all features."""
    params = results.get("parameters") or {}
    return {k: (params[k], ref) for k, ref in REFERENCE_SETTINGS.items()
            if k in params and str(params[k]).strip().lower() != str(ref).lower()}


# --- percentiles against a background ----------------------------------------------------------------------------

WORST = 10.0  # score below which a core feature counts for the "failed" rule (worst 10 %)
FAILED_MIN = 3  # failed = at least this many CORE features in the worst 10 %
SMALL_PCT = 1.0       # % features with a background median below this ...
SMALL_PCT_REL = 0.10  # ... use only a relative minimal difference


def study_weights(studies: list[str]) -> list[float]:
    """1/sqrt(samples of the study in this set): a study's total weight grows with sqrt(n)."""
    n = Counter(studies)
    return [1.0 / math.sqrt(n[s]) for s in studies]


def _ok(v) -> bool:
    return v is not None and not (isinstance(v, float) and math.isnan(v))


class Distribution:
    """The weighted values of one feature in a background (missing values left out)."""

    def __init__(self, values: list, weights: list[float]):
        pairs = sorted((float(v), w) for v, w in zip(values, weights) if _ok(v))
        self.values = [v for v, _ in pairs]
        self.cum = [0.0]
        for _, w in pairs:
            self.cum.append(self.cum[-1] + w)
        self.total = self.cum[-1]

    def __len__(self):
        return len(self.values)

    def percentile(self, x) -> float | None:
        """Weighted ECDF with mid-rank for ties: % of the weight below x plus half of the weight equal to x."""
        if not _ok(x) or not self.total:
            return None
        lo, hi = bisect_left(self.values, x), bisect_right(self.values, x)
        return 100.0 * (self.cum[lo] + (self.cum[hi] - self.cum[lo]) / 2) / self.total

    def quantile(self, q: float) -> float | None:
        """Smallest value whose cumulative weight reaches q of the total."""
        if not self.total:
            return None
        i = bisect_left(self.cum, q * self.total - 1e-12, 1)
        return self.values[min(i, len(self.values)) - 1]


def score(feature: Feature, pct: float | None) -> float | None:
    """The percentile oriented so that 100 is best; None for neutral features."""
    if pct is None or feature.good is None:
        return None
    return pct if feature.good == "high" else 100.0 - pct


def quartile(s: float | None) -> str | None:
    if s is None:
        return None
    return "good" if s >= 75 else "fair" if s >= 50 else "poor" if s >= 25 else "bad"


@dataclass
class Assessment:
    value: float | None
    pct: float | None = None      # raw percentile in the background (0-100)
    score: float | None = None    # oriented: 100 = best
    quartile: str | None = None   # good / fair / poor / bad; None when neutral, typical or missing
    typical: bool = False         # within the minimal meaningful difference of the background median
    median: float | None = None
    p25: float | None = None
    p75: float | None = None
    n: int = 0                    # background samples with a value


class Background:
    """One comparison set. `rows`: dicts with "study" and the feature values of each background sample.

    Percentiles are computed once on the full set; samples with FAILED_MIN or more CORE features in the worst
    WORST % are then left out and the distributions rebuilt (one pass)."""

    def __init__(self, rows: list[dict], exclude_failed: bool = True):
        rows = [dict(r) for r in rows]
        self._build(rows)
        failed = [self._failed(r) for r in rows]
        self.n_all = len(rows)
        self.n_failed = sum(failed) if exclude_failed else 0
        self.left_out = failed if exclude_failed else [False] * len(rows)  # per input row
        if self.n_failed:
            rows = [r for r, f in zip(rows, failed) if not f]
            self._build(rows)
        self.n = len(rows)
        self.n_studies = len({r.get("study") for r in rows})

    def _build(self, rows: list[dict]):
        weights = study_weights([r.get("study") or "" for r in rows])
        self.dist = {k: Distribution([r.get(k) for r in rows], weights) for k in FEATURE if k != INTEGRITY.key}
        for r in rows:
            r[INTEGRITY.key] = self.integrity(r)
        self.dist[INTEGRITY.key] = Distribution([r[INTEGRITY.key] for r in rows], weights)

    def integrity(self, feats: dict) -> float | None:
        """Mean score of the degradation features (needs at least two of them)."""
        scores = [score(FEATURE[k], self.dist[k].percentile(feats.get(k))) for k in INTEGRITY_PARTS]
        scores = [s for s in scores if s is not None]
        return sum(scores) / len(scores) if len(scores) >= 2 else None

    def _failed(self, r: dict) -> bool:
        worst = 0
        for k in CORE:
            s = score(FEATURE[k], self.dist[k].percentile(r.get(k)))
            worst += s is not None and s < WORST
        return worst >= FAILED_MIN

    def assess_one(self, key: str, value) -> Assessment:
        f, d = FEATURE[key], self.dist[key]
        a = Assessment(value, n=len(d))
        if not _ok(value) or not len(d):
            return a
        a.pct = d.percentile(value)
        a.score = score(f, a.pct)
        a.median, a.p25, a.p75 = d.quantile(0.5), d.quantile(0.25), d.quantile(0.75)
        floor = max(f.floor_abs, f.floor_rel * abs(a.median))
        if f.unit == "%" and abs(a.median) < SMALL_PCT:  # e.g. virus %: 2 points would make every sample typical
            floor = SMALL_PCT_REL * abs(a.median)
        a.typical = abs(value - a.median) <= floor
        a.quartile = None if a.typical else quartile(a.score)
        return a

    def assess(self, feats: dict) -> dict[str, Assessment]:
        """All features of one sample (output of features()), plus the integrity index."""
        feats = dict(feats, **{INTEGRITY.key: self.integrity(feats)})
        return {k: self.assess_one(k, feats.get(k)) for k in FEATURE}


def worst_quartile_count(assessments: dict[str, Assessment]) -> int:
    return sum(a.quartile == "bad" for a in assessments.values())


# --- background files --------------------------------------------------------------------------------------------

BACKGROUND_META = ("exp_id", "study", "organism", "taxon_id", "sample_class", "primary_entity", "protocol", "mirdb")
BACKGROUND_COLUMNS = BACKGROUND_META + tuple(f.key for f in FEATURES)


def background_files(directory: Path) -> list[Path]:
    """background_<date>.tsv.gz files, newest first."""
    return sorted(Path(directory).glob("background_*.tsv.gz"), reverse=True)


def read_background(path: Path) -> list[dict]:
    """Rows of a background file: metadata as strings, features as floats or None."""
    import csv
    import gzip
    rows = []
    with gzip.open(path, "rt", newline="") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            for k in FEATURE:
                if k in r:
                    r[k] = float(r[k]) if r[k] not in ("", None) else None
            rows.append(r)
    return rows
