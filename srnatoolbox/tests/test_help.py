from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from srnatoolbox.forms import SrnabenchForm, SrnadeForm
from srnatoolbox.help import HOWTO, INFO

from . import test_srnade
from .test_srnabench import DB


class HelpKeysTests(SimpleTestCase):
    def test_field_keys_exist(self):
        bench = set(SrnabenchForm.base_fields)
        de = {"de_" + f for f in SrnadeForm.base_fields}
        from srnatoolbox import qc
        quality = {"q_" + k for k in qc.FEATURE} | {"q_" + qc.INTEGRITY.key}
        for key in INFO:
            if key in ("rpm", "rcadj"):
                continue
            self.assertIn(key, bench | de | quality, key)
        self.assertEqual(quality - set(INFO), set())  # every quality feature has a help text
        for text, page in list(INFO.values()) + list(HOWTO.values()):
            self.assertTrue(text and page.split("/")[0] in ("bench", "de"))


@override_settings(SRNATOOLBOX_DB=str(DB), SRNATOOLBOX_ENV="/opt/fake_env")
class HelpPagesTests(TestCase):
    setUp = test_srnade.SrnadeTests.setUp
    tearDown = test_srnade.SrnadeTests.tearDown

    def test_buttons_and_folded_texts(self):
        ids = list(self.ds.samples.values_list("pk", flat=True))
        r = self.client.get(reverse("srnatoolbox:tool", args=["srnabench"]), {"dataset": self.ds.slug, "s": ids})
        self.assertContains(r, 'aria-label="About Min. read count"')
        self.assertContains(r, 'aria-label="About microRNA reference"')
        self.assertContains(r, "help.js")
        r = self.client.get(reverse("srnatoolbox:srnade", args=[self.bench.slug]))
        self.assertContains(r, 'aria-label="About Compare by"')
        self.assertContains(r, "Read count used by the expression filter")
        r = self.client.get(self.bench.get_absolute_url())
        self.assertContains(r, "How to read this", count=3)
        self.assertContains(r, "toolbox_doc/bench/#individual-job-output-page")
