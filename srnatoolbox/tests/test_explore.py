import json
from unittest import mock

import numpy as np
from django.test import TestCase, override_settings
from django.urls import reverse

from jobs.models import Job
from srnatoolbox import explore
from srnatoolbox.summary import job_path, results_json

from .test_srnabench import DB
from . import test_srnade

SAMPLES = ["A1", "A2", "A3", "B1", "B2", "B3", "C1"]  # bad_1 failed in sRNAbench


def write_matrix(job):
    """A controlled RPM table: Hsa-Mir-0..4_5p (the names of the fake sRNAde) higher in A, others noise;
    A3 is the odd one out of group A (reversed profile)."""
    rng = np.random.default_rng(1)
    names = [f"Hsa-Mir-{k}_5p" for k in range(5)] + [f"Hsa-Mir-{k}_3p" for k in range(10, 25)] + ["Hsa-Mir-99_3p"]
    rows = []
    for k, name in enumerate(names):
        base = 2 ** (4 + (k % 7))
        vals = []
        for s in SAMPLES:
            v = base * np.exp(rng.normal(0, 0.15))
            if k < 5 and s.startswith("A"):
                v *= 6
            if s == "A3":
                v = base * (1 + 25 * ((k * 7) % 11))  # unrelated profile
            vals.append(0.0 if name == "Hsa-Mir-99_3p" else round(float(v), 2))  # one row without reads
        rows.append(name + "\t" + "\t".join(str(v) for v in vals))
    text = "microRNA\t" + "\t".join(SAMPLES) + "\n" + "\n".join(rows) + "\n"
    for f in ("mirna_RPM_total_adj.tsv", "mirna_RPM_lib_adj.tsv"):
        (job.directory() / f).write_text(text)


@override_settings(SRNATOOLBOX_DB=str(DB), SRNATOOLBOX_ENV="/opt/fake_env")
class ExploreTests(TestCase):
    setUp = test_srnade.SrnadeTests.setUp
    tearDown = test_srnade.SrnadeTests.tearDown
    post_de = test_srnade.SrnadeTests.post
    form_url = test_srnade.SrnadeTests.form_url

    def page_url(self):
        return reverse("srnatoolbox:explore", args=[self.bench.slug])

    def data(self, verb="get", **q):
        q.setdefault("form", "1")
        url = reverse("srnatoolbox:explore_data", args=[self.bench.slug])
        return getattr(self.client, verb)(url, q)

    def test_page(self):
        write_matrix(self.bench)
        r = self.client.get(self.page_url())
        self.assertContains(r, "Heatmap and PCA")
        self.assertContains(r, "explore-config")
        self.assertContains(r, 'name="s" value="A1" checked')
        self.assertNotContains(r, 'value="bad_1"')
        self.assertContains(r, "RPM (microRNA reads)")  # both tables offered
        self.assertContains(r, "no sRNAde job yet")
        config = json.loads(r.content.decode().split('id="explore-config" type="application/json">')[1].split("</script>")[0])
        self.assertEqual([s["name"] for s in config["samples"]], SAMPLES)
        # the job page links here; a link keeps settings
        self.assertContains(self.client.get(self.bench.get_absolute_url()), self.page_url())
        r = self.client.get(self.page_url(), {"view": "pca", "s": ["A1", "B1", "C1"], "n": "999"})
        self.assertContains(r, 'name="s" value="A2">')  # not checked
        self.assertContains(r, "3 of 7 samples")

    def test_unavailable(self):
        self.bench.status = Job.RUNNING
        self.bench.save()
        self.assertContains(self.client.get(self.page_url()), "running", status_code=409)
        self.assertEqual(self.data().status_code, 404)

    def test_heatmap(self):
        write_matrix(self.bench)
        trees = {"cluster_rows": "on", "row_tree": "on", "cluster_cols": "on", "col_tree": "on"}
        d = self.data(n="10", **trees).json()
        self.assertEqual(len(d["rows"]), 10)
        self.assertEqual(sorted(d["samples"]), SAMPLES)
        self.assertEqual(len(d["z"]), 10)
        self.assertEqual(len(d["z"][0]), 7)
        self.assertTrue(all(-3 <= v <= 3 for row in d["z"] for v in row))
        self.assertEqual(len(d["row_tree"]["icoord"]), 9)  # n - 1 merges
        self.assertEqual(len(d["col_tree"]["icoord"]), 6)
        self.assertEqual(d["annotations"], [])  # form sent, no bar ticked
        self.assertIn("Pearson correlation distance", d["method"])
        # rows without reads never appear
        d = self.data(n="500", **trees).json()
        self.assertEqual(len(d["rows"]), 20)
        self.assertNotIn("Hsa-Mir-99_3p", d["rows"])
        # samples ordered by annotation, values in RPM, Ward falls back to average with a correlation distance
        d = self.data(n="20", values="rpm", cluster_rows="on", row_dist="pearson", row_link="ward", anno="group",
                      order_by="group", s=["A1", "B1", "C1", "A2"]).json()
        self.assertEqual(d["samples"], ["B1", "C1", "A1", "A2"])  # control, other, tumour
        self.assertIsNone(d["col_tree"])
        self.assertIsNone(d["row_tree"])  # tree not ticked
        self.assertIn("average linkage", d["method"])
        self.assertEqual(d["annotations"], [{"column": "group", "values": ["control", "other", "tumour", "tumour"]}])
        self.assertEqual(d["z"], d["rpm"])
        # a bare link (no "form") gets the defaults: clustered, trees, first columns as bars
        d = self.data(form="", n="10").json()
        self.assertIsNotNone(d["row_tree"])
        self.assertEqual(d["annotations"][0]["column"], "group")

    def test_heatmap_own_list(self):
        write_matrix(self.bench)
        d = self.data("post", rows="list", names="Hsa-Mir-0_5p\nHsa-Mir-1_5p, nope; Hsa-Mir-99_3p\nHsa-Mir-0_5p").json()
        self.assertEqual(sorted(d["rows"]), ["Hsa-Mir-0_5p", "Hsa-Mir-1_5p"])
        self.assertIn("nope, Hsa-Mir-99_3p", d["note"])
        r = self.data(rows="list", names="Hsa-Mir-0_5p nope")
        self.assertEqual(r.status_code, 400)
        self.assertIn("at least two microRNAs", r.json()["error"])
        r = self.data(s=["A1"])
        self.assertEqual(r.status_code, 400)
        self.assertIn("at least two samples", r.json()["error"])

    def test_pca_and_mds(self):
        write_matrix(self.bench)
        d = self.data(view="pca").json()
        self.assertEqual(d["prefix"], "PC")
        self.assertEqual(len(d["coords"]), 6)  # 7 samples -> 6 components
        self.assertEqual(len(d["coords"][0]), 7)
        self.assertAlmostEqual(sum(d["share"]), 1.0, places=3)
        self.assertGreaterEqual(d["share"][0], d["share"][1])
        self.assertEqual(len(d["loadings"]["1"]), 10)
        self.assertEqual(d["annotations"][0]["column"], "group")
        d = self.data(view="pca", method="mds", mds_dist="spearman", scale="on").json()
        self.assertEqual(d["prefix"], "MDS")
        self.assertIn("Spearman", d["method"])
        self.assertEqual(d["loadings"], {})
        # classical MDS with Euclidean distance = PCA (up to the sign of each axis)
        a = np.abs(np.array(self.data(view="pca").json()["coords"][0]))
        b = np.abs(np.array(self.data(view="pca", method="mds").json()["coords"][0]))
        np.testing.assert_allclose(a, b, atol=1e-3)
        r = self.data(view="pca", s=["A1", "B1"])
        self.assertEqual(r.status_code, 400)

    def test_correlation(self):
        write_matrix(self.bench)
        d = self.data(view="corr", corr_cluster="on", anno="group", group_by="group").json()
        n = len(d["samples"])
        self.assertEqual(n, 7)
        self.assertTrue(all(abs(d["r"][i][i] - 1) < 1e-6 for i in range(n)))
        self.assertEqual(len(d["tree"]["icoord"]), 6)
        self.assertEqual(d["similar"][0]["name"], "A3")
        self.assertTrue(d["similar"][0]["flag"])
        self.assertEqual(d["flagged"], 1)
        self.assertNotIn("C1", [x["name"] for x in d["similar"]])  # alone in its group
        d = self.data(view="corr", corr_method="spearman", order_by="name").json()
        self.assertEqual(d["samples"], sorted(SAMPLES))
        self.assertEqual(d["symbol"], "ρ")

    def test_tsv(self):
        write_matrix(self.bench)
        for view, first in (("heatmap", "microRNA (z)"), ("pca", "sample\tPC1"), ("corr", "sample\t")):
            r = self.data(view=view, format="tsv")
            self.assertEqual(r.status_code, 200)
            self.assertIn("attachment", r["Content-Disposition"])
            self.assertTrue(r.content.decode().startswith(first), (view, r.content[:40]))

    def test_rows_from_srnade(self):
        self.post_de()
        de_job = Job.objects.get(tool="srnade")
        self.assertEqual(de_job.status, Job.DONE, de_job.message)
        write_matrix(self.bench)
        sources = explore.de_sources(self.bench)
        self.assertEqual(sources[0]["key"], f"{de_job.slug}:0:consensus")
        self.assertEqual(len(sources), 4)  # consensus + 3 methods
        d = self.data(rows="de", de=sources[0]["key"]).json()
        self.assertEqual(sorted(d["rows"]), ["Hsa-Mir-0_5p", "Hsa-Mir-1_5p"])
        self.assertIn(de_job.slug, d["title"])
        d = self.data(rows="de", de=f"{de_job.slug}:0:DESeq2").json()
        self.assertEqual(len(d["rows"]), 3)
        r = self.data(rows="de", de="nope:0:DESeq2")
        self.assertEqual(r.status_code, 400)
        # the page offers it; the sRNAde job page links here
        self.assertContains(self.client.get(self.page_url()), sources[0]["key"])
        self.assertContains(self.client.get(de_job.get_absolute_url()), 'id="heatmap-custom"')
        self.assertContains(self.client.get(self.form_url()), self.page_url() + "?view=pca")

    def test_library_tables(self):
        write_matrix(self.bench)
        # several tRNAs per sample, more in group A for tRNA-Gly; C1 has an empty file
        for i, name in enumerate(SAMPLES):
            res = results_json(self.bench.directory(), name)
            path = job_path(self.bench.directory(), res["trna"]["tRNA"]["files"]["senseMA"]["name"])
            if name == "C1":
                path.write_text("")
                continue
            gly = 900 if name.startswith("A") else 100
            path.write_text("name\tUR\tRC\tRCadj\tRPM_lib_adj\tRPM_total_adj\n"
                            f"tRNA-Gly\t2\t20\t20\t1\t{gly + i}\ntRNA-Glu\t2\t20\t20\t1\t{300 - 10 * i}\n"
                            f"tRNA-Asp\t1\t5\t5\t1\t{50 + 7 * i}\n")
        tables = explore.available_tables(self.bench)
        self.assertIn(("trna:tRNA", "tRNAs · tRNA"), tables)
        self.assertNotIn("libs:ncRNA", dict(tables))  # no expression file
        r = self.client.get(self.page_url())
        self.assertContains(r, 'value="trna:tRNA" data-group="trna:tRNA"')
        d = self.data(table="trna:tRNA", n="10").json()
        self.assertEqual(sorted(d["rows"]), ["tRNA-Asp", "tRNA-Glu", "tRNA-Gly"])
        self.assertEqual(d["noun"], "tRNA")
        self.assertIn("most variable tRNAs", d["title"])
        gly = d["rows"].index("tRNA-Gly")
        self.assertEqual(d["rpm"][gly][d["samples"].index("C1")], 0)
        # cached in the job directory; a second request reads the cache
        cache = self.bench.directory() / explore.CACHE_DIR / "trna__tRNA.tsv"
        self.assertTrue(cache.is_file())
        with mock.patch.object(explore, "_sample_library_column", side_effect=AssertionError):
            self.assertEqual(self.data(table="trna:tRNA", view="pca").status_code, 200)
        # a reference name that is not offered, or a path outside the sample folder, is not read
        self.assertEqual(self.data(table="trna:../../x").json()["noun"], "microRNA")  # unknown: default table
        res = results_json(self.bench.directory(), "A1")
        res["trna"]["tRNA"]["files"]["senseMA"]["name"] = "/etc/hostname"
        (self.bench.directory() / "bench" / "A1" / "results.json").write_text(json.dumps(res))
        self.assertTrue(explore._sample_library_column(self.bench, "A1", "trna", "tRNA").empty)

    def test_back_link(self):
        write_matrix(self.bench)
        r = self.client.get(self.page_url())
        self.assertContains(r, f"Back to sRNAbench job {self.bench.slug}")
        de = Job.objects.create(app="srnatoolbox", tool="srnade", parent=self.bench)
        r = self.client.get(self.page_url(), {"from": de.slug})
        self.assertContains(r, f"Back to sRNAde job {de.slug}")
        self.assertContains(r, f'name="from" value="{de.slug}"')
        other = Job.objects.create(app="srnatoolbox", tool="srnade")
        self.assertContains(self.client.get(self.page_url(), {"from": other.slug}), "Back to sRNAbench job")


class ParseTests(TestCase):
    def test_unknown_values_fall_back(self):
        from django.http import QueryDict
        parent = mock.Mock(columns=["group"], samples=[{"name": "A"}, {"name": "B"}])
        s = explore.parse(QueryDict("view=x&table=../../etc&n=7&values=bad&row_dist=chebyshev&row_link=ward&anno=nope&form=1"),
                          parent, [("rpm_total", "")])
        self.assertEqual((s.view, s.table, s.n, s.values, s.row_dist, s.row_link), ("heatmap", "rpm_total", 50, "z", "euclidean", "ward"))
        self.assertEqual(s.anno, [])
        self.assertEqual(s.samples, ["A", "B"])
        self.assertFalse(s.cluster_rows)  # form sent, box not ticked

    def test_outliers_need_a_real_gap(self):
        group_of = dict.fromkeys(["a", "b", "c", "d"], "x") | {"e": "y", "f": "y"}
        within = {"a": 0.9956, "b": 0.9955, "c": 0.9945, "d": 0.9926, "e": 0.5, "f": 0.9}  # tiny spread, group y < 3
        self.assertEqual(explore._outliers(within, group_of), set())
        within["d"] = 0.971
        self.assertEqual(explore._outliers(within, group_of), {"d"})
