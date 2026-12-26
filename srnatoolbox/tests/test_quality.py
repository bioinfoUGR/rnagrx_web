import csv
import gzip
import json
import shutil
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from jobs.models import Job
from srnatoolbox import protocol_check, qc, quality

TRUSEQ, NEB, QIA = "TGGAATTCTCGGGTGCCAAGGG", "AGATCGGAAGAGCACACGTCT", "AACTGTAGGCACCATCAAT"
KITS = {"T": {"protocol_name": "TrueSeq", "adapter_sequence": TRUSEQ},
        "NF": {"protocol_name": "NextFlex v.2/3", "adapter_sequence": TRUSEQ},
        "N": {"protocol_name": "NEB", "adapter_sequence": NEB},
        "Q": {"protocol_name": "Qiaseq", "adapter_sequence": QIA},
        "S": {"protocol_name": "SMARTer", "adapter_sequence": "AAAAAAAAAAAAAAA"}}
MIR = "TAGCTTATCAGACTGATGTTGA"


class ProtocolCheckTests(SimpleTestCase):
    def test_families(self):
        fam = protocol_check.families(KITS)
        self.assertEqual(fam[TRUSEQ[:10]], ["TrueSeq", "NextFlex v.2/3"])
        self.assertNotIn("AAAAAAAAAA", fam)

    def test_first_adapter_wins(self):
        # QIAseq reads: microRNA + QIAseq adapter + UMI + universal (NEB-like) adapter later in the read
        reads = [MIR + QIA + "ACGTACGTACGT" + NEB] * 9 + [MIR + "CCCC"]
        n, counts = protocol_check.first_adapters(reads, [QIA[:10], NEB[:10], TRUSEQ[:10]])
        self.assertEqual(n, 10)
        self.assertEqual(counts[QIA[:10]], 9)
        self.assertEqual(counts[""], 1)

    def test_mismatch(self):
        fam = protocol_check.families(KITS)
        samples = {f"s{i}": {"reads": 5000, "first": {QIA[:10]: 0.8, NEB[:10]: 0.05, "": 0.15}} for i in range(3)}
        result = {"used": "NEB", "used_prefix": NEB[:10], "families": fam, "samples": samples}
        w = protocol_check.mismatch(result)
        self.assertEqual((w["n"], w["of"], w["found_kits"]), (3, 3, ["Qiaseq"]))
        self.assertEqual(w["used_share"], 0.05)
        result["used_prefix"] = QIA[:10]
        self.assertIsNone(protocol_check.mismatch(result))
        result["used_prefix"] = ""  # trimmed input: nothing to check
        self.assertIsNone(protocol_check.mismatch(result))

    def test_run_on_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            fq = Path(tmp) / "a.fastq.gz"
            with gzip.open(fq, "wt") as fh:
                for i in range(1200):
                    fh.write(f"@r{i}\n{MIR}{TRUSEQ}\n+\n{'I' * 44}\n")
            r = protocol_check.run(Path(tmp), [("a", [fq])], "NEB", "", KITS)
            self.assertEqual(r["samples"]["a"]["reads"], 1200)
            self.assertEqual(protocol_check.load(Path(tmp))["used_prefix"], NEB[:10])
            self.assertEqual(protocol_check.mismatch(r)["found_kits"], ["TrueSeq", "NextFlex v.2/3"])

    def test_guessed_adapter_with_random_3p(self):
        # sRNAbench "guess" may take index + P7 as adapter and cut 34 bases before it: same cut as TruSeq
        tail = "AACTCCAGTCACC"  # rest of the TruSeq adapter before the index (33 + 1 = 34 bases with TRUSEQ)
        p7 = "GATGTATCTCGTATGCCGTCTTCTGCTTGT"
        reads = [MIR + TRUSEQ[:21] + tail + p7] * 10
        self.assertEqual(len(TRUSEQ[:21] + tail), 34)
        n, counts = protocol_check.first_adapters(reads, sorted({TRUSEQ[:10], NEB[:10], p7[:10]}), p7[:10], 34)
        self.assertEqual(counts[p7[:10]], 10)
        n, counts = protocol_check.first_adapters(reads, sorted({TRUSEQ[:10], NEB[:10], p7[:10]}), p7[:10], 0)
        self.assertEqual(counts[TRUSEQ[:10]], 10)  # without the offset TruSeq would look like the right kit
        res = {"parameters": {"protocol": "guess"},
               "preproc": {"protocol": {"name": "Customized", "adapter_sequence": p7, "random_3p": 34}}}
        self.assertEqual(protocol_check.detected(res), {"name": "Customized", "adapter": p7, "random_3p": 34})
        with tempfile.TemporaryDirectory() as tmp:
            fq = Path(tmp) / "a.fastq.gz"
            with gzip.open(fq, "wt") as fh:
                for i in range(1200):
                    fh.write(f"@r{i}\n{reads[0]}\n+\n{'I' * len(reads[0])}\n")
            r = protocol_check.run(Path(tmp), [("a", [fq])], "Customized", "", KITS,
                                   {"a": protocol_check.detected(res)})
            self.assertEqual(r["samples"]["a"]["used_prefix"], p7[:10])
            self.assertIsNone(protocol_check.mismatch(r))
            r = protocol_check.run(Path(tmp), [("a", [fq])], "NEB", "", KITS)  # a wrong kit is still caught
            self.assertEqual(protocol_check.mismatch(r)["found_kits"], ["TrueSeq", "NextFlex v.2/3"])


def bg_values(i, good=True):
    v = i % 10
    return {"raw_reads": 1e6 * (1 + v), "reads_pct": 60 + v if good else 5, "mirna_pct": 40 + v if good else 1,
            "dimers_pct": 5 + v if good else 80, "mirnas_detected": 300 + 10 * v if good else 3,
            "fragment_pct": 10 + v if good else 70, "long_rna_pct": 5 + v if good else 60,
            "lv3p_pct": 20 + v, "lv5p_pct": 2 + v / 10, "top1_pct": 20 + v, "bacteria_pct": 0.5 + v / 10}


def write_background(directory: Path):
    """Human/mgdb: 60 serum (6 studies, TrueSeq), 40 plasma (2 studies), 40 tissue, 3 failed serum samples."""
    groups = [("biofluid", "serum", "TrueSeq", 60, 6), ("biofluid", "plasma", "NEB", 40, 2),
              ("tissue_or_organ", "liver", "TrueSeq", 40, 5)]
    with gzip.open(directory / "background_2026-12-21.tsv.gz", "wt", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(qc.BACKGROUND_COLUMNS)
        n = 0
        for cls, entity, protocol, count, studies in groups + [("biofluid", "serum", "TrueSeq", 3, 1)]:
            for i in range(count):
                n += 1
                vals = bg_values(i, good=count != 3)
                meta = [f"SRX{n}", f"SRP{entity}{i % studies}{'F' if count == 3 else ''}", "Homo sapiens", "9606",
                        cls, entity, protocol, "mgdb"]
                w.writerow(meta + [vals.get(f.key, "") for f in qc.FEATURES])


class QualityTests(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        write_background(self.tmp)
        self.override = override_settings(SRNATOOLBOX_QC_DIR=self.tmp)
        self.override.enable()
        self.job = Job.objects.create(app="srnatoolbox", tool="srnabench", status=Job.DONE,
                                      params={"species": "taxon:9606", "mirdb": "mg"},
                                      inputs={"samples": [{"name": "good"}, {"name": "bad"}, {"name": "short"}]})
        qc_dir = self.job.directory() / "qc"
        qc_dir.mkdir(parents=True)
        samples = {
            "good": {"features": bg_values(4), "settings": {}, "protocol": "TrueSeq"},
            "bad": {"features": bg_values(0, good=False), "settings": {}, "protocol": "TrueSeq"},
            "short": {"features": bg_values(4), "settings": {"min_read_length": [18, 15]}, "protocol": "TrueSeq"},
        }
        (qc_dir / quality.FEATURES_FILE).write_text(json.dumps(
            {"version": quality.VERSION, "contamination": 0.0, "samples": samples}))

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.job.directory(), ignore_errors=True)

    def test_types_and_sets(self):
        t = quality.table()
        self.assertEqual(t.size, 143)
        types = {x["key"]: x["n"] for x in quality.sample_types(t, {"taxon_id": "9606"})}
        self.assertEqual(types["biofluid"], 103)
        self.assertEqual(types["biofluid:serum"], 63)
        self.assertEqual(types["biofluid:plasma"], 40)
        sets = quality.comparison_sets(t, {"taxon_id": "9606", "mirdb": "mgdb"}, "Homo sapiens", "biofluid:plasma",
                                       "NEB")
        rec = [s for s in sets if s.recommended]
        self.assertEqual(len(rec), 1)
        self.assertGreaterEqual(rec[0].studies, quality.MIN_STUDIES)  # plasma alone has only 2 studies

    def test_no_set_for_mixed_protocol(self):
        sets = quality.comparison_sets(quality.table(), {"taxon_id": "9606", "mirdb": "mgdb"}, "Homo sapiens",
                                       "biofluid:plasma", "Customized")
        self.assertFalse([s for s in sets if "protocol" in s.filters])
        sets = quality.comparison_sets(quality.table(), {"taxon_id": "9606"}, "Homo sapiens", "", "AdapterTrimmed")
        self.assertFalse([s for s in sets if "protocol" in s.filters])
        sets = quality.comparison_sets(quality.table(), {"taxon_id": "9606"}, "Homo sapiens", "", "NEB")
        self.assertTrue([s for s in sets if "protocol" in s.filters])

    def test_assess(self):
        q = quality.assess(self.job, {"type": "biofluid:serum", "set": ""})
        self.assertEqual(q["choice"]["type"], "biofluid:serum")
        self.assertEqual(q["background"].n_failed, 3)
        rows = {r["name"]: r for r in q["rows"]}
        self.assertTrue(rows["bad"]["failed"])
        self.assertFalse(rows["good"]["failed"])
        self.assertEqual(len(rows["short"]["not_comparable"]), len(qc.FEATURE))
        self.assertIsNone(rows["short"]["assess"]["mirna_pct"].quartile)
        d = quality.display(q)
        self.assertEqual(d["rows"][0]["name"], "bad")  # most worst-quarter features first
        self.assertEqual(d["n_failed"], 1)
        self.assertTrue(d["any_nc"])

    def test_tab_and_choice(self):
        url = reverse("srnatoolbox:quality", args=[self.job.slug])
        page = self.client.get(url)
        self.assertContains(page, "Compare with")
        self.assertContains(page, "q-bad")
        self.assertContains(page, "gkaa452")
        page = self.client.post(url, {"type": "biofluid:serum", "set": "nonsense"})
        self.assertContains(page, "Biofluid · serum")
        self.assertEqual(quality.load_choice(self.job)["type"], "biofluid:serum")
        page = self.client.post(url, {"type": "no-such-type"})
        self.assertEqual(page.status_code, 200)
        self.assertEqual(quality.load_choice(self.job)["type"], "")

    def test_plot_data(self):
        q = quality.assess(self.job, {"type": "biofluid:serum", "set": ""})
        d = quality.plot_data(q, self.job, lambda n: f"/s/{n}")
        self.assertEqual(len(d["samples"]), 3)
        f = {x["key"]: x for x in d["features"]}["mirna_pct"]
        self.assertEqual(len(f["q"]), 5)
        self.assertLessEqual(f["q"][1], f["q"][3])
        self.assertEqual(d["samples"][0]["name"], "bad")
        self.assertEqual(d["samples"][0]["c"]["mirna_pct"], "bad")
        json.dumps(d, allow_nan=False)  # valid JSON for the browser
        page = self.client.get(reverse("srnatoolbox:quality", args=[self.job.slug]))
        self.assertContains(page, 'id="quality-plot-data"')

    def test_sample_quality(self):
        url = reverse("srnatoolbox:sample_quality", args=[self.job.slug, "bad"])
        page = self.client.get(url)
        self.assertContains(page, "Use job setting")
        self.assertContains(page, "looks failed")  # hints
        self.assertContains(page, "Score (100 = best)")
        page = self.client.post(url, {"type": "biofluid:plasma"})
        self.assertContains(page, "Biofluid · plasma")
        self.assertEqual(quality.load_choice(self.job)["samples"], {"bad": "biofluid:plasma"})
        q = quality.assess_sample(self.job, "bad")
        self.assertEqual(q["choice"]["type"], "biofluid:plasma")
        self.assertEqual(q["row"]["name"], "bad")
        # the job form keeps the sample's own type
        self.client.post(reverse("srnatoolbox:quality", args=[self.job.slug]), {"type": "biofluid:serum"})
        self.assertEqual(quality.load_choice(self.job)["samples"], {"bad": "biofluid:plasma"})
        self.client.post(url, {"type": "job"})
        self.assertEqual(quality.load_choice(self.job).get("samples", {}), {})
        self.assertEqual(quality.assess_sample(self.job, "bad")["choice"]["type"], "biofluid:serum")
        r = self.client.get(reverse("srnatoolbox:sample_quality", args=[self.job.slug, "nosuch"]))
        self.assertEqual(r.status_code, 404)

    def test_hints_good_sample(self):
        q = quality.assess_sample(self.job, "good")
        self.assertFalse(any("failed" in h for h in quality.hints(q)))
        rows = [r for s in quality.sample_table(q) for r in s["rows"]]
        self.assertEqual(len(rows), len(qc.FEATURES) + 1)

    def test_srnade_flags(self):
        from unittest import mock
        from srnatoolbox import de
        summary = {"samples": [{"name": n, "reads": 1e6, "mirna_pct": 40.0, "flags": []}
                               for n in ("good", "bad", "short")]}
        with mock.patch.object(de, "load_summary", return_value=summary):
            parent = de.Parent(self.job)
        flags = {s["name"]: s["flags"] for s in parent.samples}
        self.assertEqual(flags["bad"], ["failed (mirnaQC)"])
        self.assertEqual(flags["good"], [])
        with mock.patch.object(de, "load_summary", return_value=summary), \
                override_settings(SRNATOOLBOX_QC_DIR=self.tmp / "none"):
            self.assertEqual(de.Parent(self.job).samples[1]["flags"], [])  # no background: no flags

    def test_downloads(self):
        for kind in quality_downloads():
            r = self.client.get(reverse("srnatoolbox:quality_download", args=[self.job.slug, kind]))
            self.assertEqual(r.status_code, 200, kind)
            text = r.content.decode()
            if kind == "background.tsv":
                lines = [x for x in text.splitlines() if not x.startswith("#")]
                self.assertTrue(lines[0].endswith("left_out"))
                self.assertGreater(len(lines), 30)
            if kind == "mirnaqc_mqc.tsv":
                self.assertIn("# plot_type: 'generalstats'", text)
        r = self.client.get(reverse("srnatoolbox:quality_download", args=[self.job.slug, "x.tsv"]))
        self.assertEqual(r.status_code, 404)

    def test_not_done_job(self):
        self.job.status = Job.RUNNING
        self.job.save()
        self.assertEqual(self.client.get(reverse("srnatoolbox:quality", args=[self.job.slug])).status_code, 404)

    def test_no_background(self):
        with override_settings(SRNATOOLBOX_QC_DIR=self.tmp / "none"):
            self.assertIn("error", quality.assess(self.job))


def quality_downloads():
    from srnatoolbox.views_quality import DOWNLOADS
    return list(DOWNLOADS)
