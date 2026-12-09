import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from jobs.models import Dataset
from srnatoolbox import annotate
from srnatoolbox.de import Parent

from . import test_srnade
from .test_srnabench import DB


@override_settings(SRNATOOLBOX_DB=str(DB), SRNATOOLBOX_ENV="/opt/fake_env")
class AnnotateTests(TestCase):
    setUp = test_srnade.SrnadeTests.setUp
    tearDown = test_srnade.SrnadeTests.tearDown

    def test_effective_follows_the_dataset_until_edited_on_the_job(self):
        columns, ann = annotate.effective(self.bench)
        self.assertEqual(columns, ["group"])
        self.assertEqual(ann["A1"], {"group": "tumour"})
        s = self.ds.samples.get(name="A1")
        s.annotations = {"group": "changed"}
        s.save()
        self.assertEqual(annotate.effective(self.bench)[1]["A1"], {"group": "changed"})

    def test_save_writes_back_without_overwriting(self):
        values = {"A1": {"group": "T", "sex": "F"}, "B1": {"group": "control", "sex": "M"}, "zz": {"group": "x"}}
        report = annotate.save(self.bench, ["group", "sex", ""], values)
        self.assertEqual(report["columns_added"], ["sex"])
        self.assertEqual(report["cells_filled"], 2)  # the two sex values; A1 group stays "tumour"
        self.assertEqual(report["kept"], 1)
        ds = Dataset.objects.get(pk=self.ds.pk)
        self.assertEqual(ds.columns, ["group", "sex"])
        self.assertEqual(ds.samples.get(name="A1").annotations, {"group": "tumour", "sex": "F"})
        # the job keeps its own values, and they win from now on
        self.bench.refresh_from_db()
        columns, ann = annotate.effective(self.bench)
        self.assertEqual(columns, ["group", "sex"])
        self.assertEqual(ann["A1"], {"group": "T", "sex": "F"})
        self.assertEqual(ann["A2"], {})  # not given: empty
        p = Parent(self.bench)
        self.assertEqual(p.columns, ["group", "sex"])
        self.assertEqual(next(x for x in p.samples if x["name"] == "A1")["annotations"]["group"], "T")
        # summary regrouped by the first column
        summary = json.loads((self.bench.directory() / "summary.json").read_text())
        self.assertEqual(summary["group_column"], "group")
        self.assertEqual(next(x for x in summary["samples"] if x["name"] == "A1")["group"], "T")
        self.assertIn("T", summary["top"]["groups"])

    def test_dataset_gone(self):
        self.ds.deleted_at = self.ds.created_at
        self.ds.save()
        report = annotate.save(self.bench, ["batch"], {"A1": {"batch": "1"}})
        self.assertFalse(report["dataset"])
        self.bench.refresh_from_db()
        self.assertEqual(annotate.effective(self.bench)[1]["A1"], {"batch": "1"})

    def test_column_names(self):
        for bad in (["name"], ["x", "x"], ["a" * 65]):
            with self.assertRaises(annotate.AnnotationError):
                annotate.clean_columns(bad)
        self.assertEqual(annotate.clean_columns([" group  1 ", ""]), ["group 1"])

    # --- the page ---------------------------------------------------------

    def url(self, **q):
        return reverse("srnatoolbox:annotate", args=[self.bench.slug]) + ("?format=tsv" if q else "")

    def names(self):
        return [x["name"] for x in self.bench.inputs["samples"]]

    def test_page_and_template(self):
        r = self.client.get(self.url())
        self.assertContains(r, 'name="col" value="group"')
        self.assertContains(r, 'name="v0" value="tumour"')
        self.assertContains(r, "never overwritten")
        r = self.client.get(self.url(format="tsv"))
        lines = r.content.decode().splitlines()
        self.assertEqual(lines[0], "name\tgroup")
        self.assertIn("A1\ttumour", lines)
        # job page: edit link (the job has groups)
        r = self.client.get(self.bench.get_absolute_url())
        self.assertContains(r, "Edit annotation")
        self.assertNotContains(r, "have no groups yet")

    def test_save_from_grid(self):
        names = self.names()
        data = {"action": "save", "col": ["group", "sex", ""]}
        for i, n in enumerate(names):
            data[f"v{i}"] = ["x" if n == "A1" else "", "F", "ignored"]
        r = self.client.post(self.url(), data, follow=True)
        self.assertContains(r, "new column(s) sex")
        self.assertContains(r, "were kept there")
        self.bench.refresh_from_db()
        columns, ann = annotate.effective(self.bench)
        self.assertEqual(columns, ["group", "sex"])
        self.assertEqual(ann["A1"], {"group": "x", "sex": "F"})
        self.assertEqual(ann["B1"], {"sex": "F"})

    def test_bad_column_keeps_the_grid(self):
        names = self.names()
        data = {"action": "save", "col": ["group", "name"], **{f"v{i}": ["g", "v"] for i in range(len(names))}}
        r = self.client.post(self.url(), data)
        self.assertContains(r, "is reserved")
        self.assertContains(r, 'name="v0" value="g"')

    def test_upload_prefills(self):
        sheet = SimpleUploadedFile("s.csv", b"sample,file,batch,group\nA1,a.fq,1,T\nzz,z.fq,2,U\n")
        r = self.client.post(self.url(), {"action": "upload", "sheet": sheet})
        self.assertContains(r, 'name="col" value="batch"')
        self.assertContains(r, "Sheet read")
        self.assertContains(r, "not in this job")
        i = self.names().index("A1")
        self.assertContains(r, f'name="v{i}" value="T"')
        self.bench.refresh_from_db()
        self.assertNotIn("annotation_source", self.bench.inputs)  # nothing saved yet

    def test_no_groups_notice(self):
        annotate.save(self.bench, [], {})
        r = self.client.get(self.bench.get_absolute_url())
        self.assertContains(r, "have no groups yet")
        self.assertContains(r, self.url())

    def test_job_page_follows_a_later_dataset_annotation(self):
        datasets_add = __import__("jobs.datasets", fromlist=["add_column"]).add_column
        self.ds.columns = []
        self.ds.save()
        annotate.regroup(self.bench)
        r = self.client.get(self.bench.get_absolute_url())
        self.assertContains(r, "have no groups yet")
        datasets_add(self.ds, "batch")
        s = self.ds.samples.get(name="A1")
        s.annotations = {"batch": "b1"}
        s.save()
        r = self.client.get(self.bench.get_absolute_url())
        self.assertContains(r, "Edit annotation")
        summary = json.loads((self.bench.directory() / "summary.json").read_text())
        self.assertEqual(summary["group_column"], "batch")

    def test_old_genomic_label(self):
        from srnatoolbox.summary import GENOMIC, OLD_GENOMIC, load_summary
        path = self.bench.directory() / "summary.json"
        summary = json.loads(path.read_text())
        summary["classes"] = ["microRNA", OLD_GENOMIC]
        summary["samples"][0]["classes"] = {"microRNA": 50.0, OLD_GENOMIC: 3.0}
        path.write_text(json.dumps(summary))
        loaded = load_summary(self.bench)
        self.assertEqual(loaded["classes"], ["microRNA", GENOMIC])
        self.assertEqual(loaded["samples"][0]["classes"][GENOMIC], 3.0)
