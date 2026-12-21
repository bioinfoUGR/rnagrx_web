import json
import math
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from srnatoolbox import qc

PRE = {"raw_reads": 1000, "adapter_trimmed_reads": 900, "not_adapter_trimmed_reads": 50,
       "adapter_dimer_reads": 100, "ultra_short_reads": 50, "umi_filtered_reads": 0}
CLASSES = [("Hsa-mgdb_+", 500), ("Hsa-mgdb_-", 10), ("rRNA_+", 60), ("rRNA_-", 20), ("mRNA_+", 20),
           ("tRNA_+", 40), ("unassigned", 150)]
LENGTHS = {15: 50, 18: 50, 20: 100, 22: 500, 23: 100, 30: 0}
MATURE = [("Hsa-Mir-451_5p", 255, "Hsa-Mir-451"), ("Hsa-Mir-23-P3_3p", 63, "Hsa-Mir-23"), ("Hsa-Mir-21_5p", 150, "x"),
          ("Hsa-Mir-16_5p", 30, "x"), ("Hsa-Let-7-P1_5p", 2, "x")]
ISO = {"Hsa-Mir-21_5p": {"canonical": 100, "lv3p": 30, "lv5p": 5, "nta#A": 10, "nta#T": 3, "NucVar": 2}}
MIRNA = {"Hsa_mgdb": {"rcadj_mature": 500, "rcadj_plus": 500, "rcadj_minus": 10}}


def web_sample(tmp: Path) -> qc.SampleData:
    (tmp / "stat").mkdir()
    (tmp / "stat/mapping_stat.tsv").write_text(
        "rna_type\trc\trc_perc\n" + "".join(f"{t}\t{rc}\t0\n" for t, rc in CLASSES))
    (tmp / "stat/reads_length.tsv").write_text(
        "Read length\tur\trc\n" + "".join(f"{n}\t1\t{rc}\n" for n, rc in LENGTHS.items()))
    (tmp / "Hsa_mgdb.tsv").write_text(
        "name\tUR\tRC\tRCadj\tpreMiRNA\n" + "".join(f"{n}\t1\t{rc}\t{rc}\t{p}\n" for n, rc, p in MATURE))
    (tmp / "Hsa_mgdb_isosummary.json").write_text(json.dumps(ISO))
    res = {"rc": 800, "ur": 200, "preproc": PRE,
           "preproc_files": None,
           "mirna": {"Hsa_mgdb": dict(MIRNA["Hsa_mgdb"], files={"mature_MA": {"name": "Hsa_mgdb.tsv"}})},
           "postproc": {"files": {"mapping_stat_total": {"name": "stat/mapping_stat.tsv"}}}}
    res["preproc"] = dict(PRE, files={"read_length": {"name": "stat/reads_length.tsv"}})
    return qc.from_job_sample(tmp, res, {"genome": 90.0, "bacteria": 1.0, "virus": 0.0})


def misra_sample() -> qc.SampleData:
    # sRNAbench ran on reads miSRA had trimmed: its preproc starts later; misra_preproc has the raw counts
    res = {"rc": 800, "ur": 200, "mirna": MIRNA, "misra_preproc": PRE,
           "preproc": {"raw_reads": 850, "adapter_trimmed_reads": 850, "adapter_dimer_reads": 0}}
    profiling = [{"rna_type": t, "ur": "1", "rc": str(rc), "rc_perc": "0"} for t, rc in CLASSES]
    lengths = {"read_length": [{"Read length": n, "rc": rc} for n, rc in LENGTHS.items()]}
    rows = [(n, rc, json.dumps(ISO[n]) if n in ISO else None) for n, rc, _ in MATURE]
    return qc.from_misra(res, profiling, lengths, rows, {"genome": 90.0, "bacteria": 1.0, "virus": 0.0})


class FeatureTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.web = qc.features(web_sample(Path(self.tmp.name)))
        self.misra = qc.features(misra_sample())

    def tearDown(self):
        self.tmp.cleanup()

    def test_web_and_misra_agree(self):
        self.assertEqual(self.web, self.misra)
        self.assertEqual(set(self.web), {f.key for f in qc.FEATURES})

    def test_values(self):
        f = self.web
        self.assertEqual(f["raw_reads"], 1000)
        self.assertEqual(f["reads_pct"], 80.0)
        self.assertEqual(f["mirna_pct"], 62.5)
        self.assertEqual(f["dimers_pct"], 10.0)
        self.assertEqual(f["rrna_pct"], 10.0)
        self.assertEqual(f["long_rna_pct"], 12.5)  # rRNA 80 + mRNA 20 of 800
        self.assertEqual(f["long_antisense_pct"], 20.0)
        self.assertAlmostEqual(f["mirna_antisense_pct"], 100 * 10 / 510, places=3)
        self.assertEqual(f["peak_pct"], 75.0)
        self.assertEqual(f["fragment_pct"], 12.5)  # 15-19 nt: 100 of 15-24 nt: 800
        self.assertEqual(f["length_mode"], 22.0)
        self.assertEqual(f["mirnas_detected"], 5)
        self.assertEqual(f["mirnas_detected10"], 4)
        self.assertEqual(f["n50"], 1)  # miR-451 alone: 255 of 500
        self.assertEqual(f["n75"], 2)
        self.assertEqual(f["hemolysis"], 2.0)  # log2(256 / 64)
        self.assertEqual(f["lv3p_pct"], 20.0)
        self.assertIsNone(f["umi_dup_pct"])
        self.assertEqual(f["bacteria_pct"], 1.0)


class PercentileTests(SimpleTestCase):
    def test_weighted_midrank(self):
        d = qc.Distribution([1, 2, 2, 3, None], [1, 1, 1, 1, 1])
        self.assertEqual(len(d), 4)
        self.assertEqual(d.percentile(2), 50.0)
        self.assertEqual(d.percentile(1), 12.5)
        self.assertEqual(d.percentile(0), 0.0)
        self.assertEqual(d.percentile(9), 100.0)
        self.assertEqual(d.quantile(0.5), 2)
        self.assertIsNone(d.percentile(None))

    def test_study_weights(self):
        w = qc.study_weights(["a"] * 4 + ["b"])
        self.assertEqual(w, [0.5] * 4 + [1.0])
        # study a (4 samples at 10) weighs 2, study b (1 sample at 20) weighs 1
        d = qc.Distribution([10] * 4 + [20], w)
        self.assertAlmostEqual(d.percentile(15), 100 * 2 / 3)

    def test_score_and_quartile(self):
        self.assertEqual(qc.score(qc.FEATURE["dimers_pct"], 90), 10)
        self.assertEqual(qc.score(qc.FEATURE["mirna_pct"], 90), 90)
        self.assertIsNone(qc.score(qc.FEATURE["trna_pct"], 90))
        self.assertEqual([qc.quartile(s) for s in (80, 60, 30, 5)], ["good", "fair", "poor", "bad"])

    def test_settings_differences(self):
        self.assertEqual(qc.settings_differences({"parameters": dict(qc.REFERENCE_SETTINGS)}), {})
        diff = qc.settings_differences({"parameters": {"mirdb": "mirbase", "mm": "0", "min_read_length": "15"}})
        self.assertEqual(diff, {"mm": ("0", 1)})  # the microRNA database is matched, not required


def bg_row(i, study, good=True):
    v = i % 10
    return {"study": study, "reads_pct": 60 + v if good else 5, "mirna_pct": 40 + v if good else 1,
            "dimers_pct": 5 + v if good else 80, "mirnas_detected": 300 + 10 * v if good else 3,
            "fragment_pct": 10 + v if good else 70, "long_rna_pct": 5 + v if good else 60,
            "lv3p_pct": 20 + v, "lv5p_pct": 2 + v / 10, "top1_pct": 20 + v}


class BackgroundTests(SimpleTestCase):
    def setUp(self):
        rows = [bg_row(i, f"S{i % 5}") for i in range(100)] + [bg_row(i, "BAD", good=False) for i in range(5)]
        self.bg = qc.Background(rows)

    def test_failed_samples_left_out(self):
        self.assertEqual(self.bg.n_all, 105)
        self.assertEqual(self.bg.n_failed, 5)
        self.assertEqual(self.bg.n, 100)
        self.assertEqual(self.bg.n_studies, 5)

    def test_assess(self):
        a = self.bg.assess({"reads_pct": 64.5, "mirna_pct": 20.0, "dimers_pct": 60.0, "top1_pct": 24.5,
                            "fragment_pct": 19.5, "long_rna_pct": 14.5, "lv3p_pct": 29.5, "lv5p_pct": 3.0})
        self.assertTrue(a["reads_pct"].typical)          # median 64, within 2 points
        self.assertIsNone(a["reads_pct"].quartile)
        self.assertEqual(a["mirna_pct"].quartile, "bad")  # below all background samples
        self.assertEqual(a["mirna_pct"].pct, 0.0)
        self.assertEqual(a["dimers_pct"].quartile, "bad")
        self.assertEqual(a["top1_pct"].n, 100)
        integrity = a["integrity"]
        self.assertIsNotNone(integrity.value)
        self.assertLess(integrity.value, 10)              # all four parts at the bad end
        self.assertIsNone(a["hemolysis"].pct)             # no value
        self.assertEqual(qc.worst_quartile_count(a), sum(x.quartile == "bad" for x in a.values()))

    def test_keep_failed(self):
        rows = [bg_row(i, "A") for i in range(20)] + [bg_row(0, "B", good=False)]
        self.assertEqual(qc.Background(rows, exclude_failed=False).n, 21)
        self.assertTrue(math.isfinite(qc.Background(rows).dist["mirna_pct"].total))


class FileAndEdgeTests(SimpleTestCase):
    def test_read_background(self):
        import csv
        import gzip
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "background_2026-12-21.tsv.gz"
            with gzip.open(p, "wt", newline="") as fh:
                w = csv.writer(fh, delimiter="\t", lineterminator="\n")
                w.writerow(qc.BACKGROUND_COLUMNS)
                w.writerow(["SRX1", "SRP1", "Homo sapiens", "9606", "biofluid", "plasma", "NEB", "mgdb"]
                           + ["1.5"] + [""] * (len(qc.FEATURES) - 1))
            self.assertEqual(qc.background_files(Path(tmp)), [p])
            row = qc.read_background(p)[0]
        self.assertEqual(row["study"], "SRP1")
        self.assertEqual(row["raw_reads"], 1.5)
        self.assertIsNone(row["mirna_pct"])

    def test_hemolysis_missing_microrna(self):
        d = qc.SampleData(results={}, mature={"Hsa-Mir-23-P3_3p": 3.0}, species="Hsa")
        self.assertEqual(qc.features(d)["hemolysis"], -2.0)  # miR-451 absent = 0 reads
        d = qc.SampleData(results={}, mature={"Hsa-Mir-21_5p": 3.0}, species="Hsa")
        self.assertIsNone(qc.features(d)["hemolysis"])
