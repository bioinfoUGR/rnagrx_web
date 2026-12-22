from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from misra import index_store
from misra.indexer import build_index
from misra.models import CartItem, ExperimentRow, Selection

from .factories import sample_records, sample_studies


class BrowseViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        build_index(sample_records(), sample_studies())

    def setUp(self):
        index_store.reset_for_tests()
        cache.clear()  # cart contents are cached by cart id + version, which repeat between tests

    def test_build_wrote_tables_and_stats(self):
        self.assertEqual(ExperimentRow.objects.count(), 6)
        build = index_store.current_build()
        self.assertEqual(build.n_experiments, 6)
        self.assertEqual(build.n_studies, 3)
        self.assertEqual(build.stats["top"]["organism"][0], ["Homo sapiens", 3])

    def test_landing_and_home(self):
        self.assertContains(self.client.get(reverse("core:landing")), "miSRA")
        self.assertContains(self.client.get(reverse("misra:home")), "experiments")

    def test_browse_full_page_and_partial(self):
        url = reverse("misra:browse") + "?f_tissue=blood"
        r = self.client.get(url)
        self.assertContains(r, "SRX005")
        self.assertNotContains(r, "SRX003")
        self.assertContains(r, "<html", html=False)
        r = self.client.get(url, HTTP_HX_REQUEST="true")
        self.assertContains(r, "SRX005")
        self.assertNotContains(r, "<html", html=False)
        self.assertIn("HX-Request", r["Vary"])

    def test_text_search_uses_study_abstract(self):
        r = self.client.get(reverse("misra:browse") + "?q=exosome")
        self.assertContains(r, "SRX001")
        self.assertNotContains(r, "SRX004")

    def test_studies_tab(self):
        r = self.client.get(reverse("misra:browse") + "?tab=studies&f_tissue=blood")
        self.assertContains(r, "Human blood and brain")
        self.assertNotContains(r, "Maize drought")

    def test_facet_values_endpoint(self):
        r = self.client.get(reverse("misra:facet_values", args=["tissue"]) + "?term=bl")
        self.assertContains(r, 'value="blood"')
        self.assertNotContains(r, 'value="liver"')

    def test_taxonomy(self):
        url = reverse("misra:taxonomy")
        r = self.client.get(url)
        self.assertContains(r, "Viridiplantae")
        self.assertContains(r, 'name="f_tax_kingdom" value="Metazoa"')
        # drill down: phylum level inside Metazoa, header offers its 5 experiments
        r = self.client.get(url + "?f_tax_kingdom=Metazoa")
        self.assertContains(r, "Show all 5 experiments")
        # organism level, searched by lineage
        r = self.client.get(url + "?rank=organism&term=viridi", HTTP_HX_REQUEST="true")
        self.assertContains(r, "Zea mays")
        self.assertNotContains(r, "Homo sapiens")
        r = self.client.get(url + "?rank=organism&sort=experiments&dir=desc")
        body = r.content.decode()
        self.assertLess(body.index("Homo sapiens"), body.index("Mus musculus"))

    def test_taxonomy_search_finds_other_levels(self):
        url = reverse("misra:taxonomy")
        # Kingdom tab: no kingdom is called "musc", but an organism is
        r = self.client.get(url + "?term=musc", HTTP_HX_REQUEST="true")
        self.assertContains(r, "at other levels")
        self.assertContains(r, "Mus musculus")
        self.assertContains(r, "No kingdom matches")
        self.assertContains(r, "?f_organism=Mus+musculus")  # link to its experiments
        self.assertNotContains(r, "Homo sapiens")
        # a higher level from the Organism tab, with its lineage and counts
        r = self.client.get(url + "?rank=organism&term=Metazoa", HTTP_HX_REQUEST="true")
        self.assertContains(r, "f_tax_kingdom=Metazoa&amp;rank=tax_phylum")  # drill into it
        self.assertContains(r, "5 experiments")
        # only below the current path
        r = self.client.get(url + "?f_tax_kingdom=Viridiplantae&rank=organism&term=musc", HTTP_HX_REQUEST="true")
        self.assertNotContains(r, "at other levels")
        self.assertNotContains(r, "Mus musculus")

    def test_explore(self):
        self.assertContains(self.client.get(reverse("misra:explore")), "Homo sapiens")

    def test_cart_add_query_ids_remove_keep_save(self):
        r = self.client.post(reverse("misra:cart_add"), {"mode": "query", "f_organism": "Homo sapiens", "scope": "all"})
        self.assertContains(r, "3 experiments added")
        r = self.client.post(reverse("misra:cart_add"), {"mode": "ids", "exp": ["SRX001", "SRX004"]})
        self.assertContains(r, "1 experiment added")
        self.assertEqual(CartItem.objects.count(), 4)

        r = self.client.get(reverse("misra:cart"))
        self.assertContains(r, "4 experiments")
        r = self.client.get(reverse("misra:cart") + "?f_tissue=brain", HTTP_HX_REQUEST="true")
        self.assertContains(r, "SRX003")
        self.assertNotContains(r, "SRX004")

        r = self.client.post(reverse("misra:cart_remove"), {"mode": "query", "scope": "cart", "f_tissue": "brain"})
        self.assertEqual(r["HX-Refresh"], "true")
        self.assertEqual(sorted(CartItem.objects.values_list("exp_id", flat=True)), ["SRX001", "SRX002", "SRX004"])

        r = self.client.post(reverse("misra:cart_keep"), {"mode": "query", "scope": "cart", "f_sex": "male"})
        self.assertEqual(list(CartItem.objects.values_list("exp_id", flat=True)), ["SRX001"])

        r = self.client.post(reverse("misra:cart_save"), {"name": "my set"})
        sel = Selection.objects.get()
        self.assertEqual(r["HX-Redirect"], sel.get_absolute_url())
        self.assertEqual(sel.id_list(), ["SRX001"])
        self.assertContains(self.client.get(sel.get_absolute_url()), "my set")

        tsv = b"".join(self.client.get(reverse("misra:selection_tsv", args=[sel.slug])).streaming_content).decode()
        lines = tsv.strip().split("\n")
        self.assertTrue(lines[0].startswith("exp_id\tstudy"))
        self.assertEqual(len(lines), 2)
        self.assertIn("5000000", lines[1])

    def cart(self):
        return sorted(CartItem.objects.values_list("exp_id", flat=True))

    def upload(self, name, content):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return self.client.post(reverse("misra:cart_upload"), {"file": SimpleUploadedFile(name, content)})

    def test_cart_upload_pasted(self):
        r = self.client.post(reverse("misra:cart_upload"), {"accessions": "srx001, ERP3 SRX999 hello"})
        self.assertEqual(r["HX-Refresh"], "true")
        self.assertEqual(self.cart(), ["ERX006", "SRX001"])
        page = self.client.get(reverse("misra:cart")).content.decode()
        self.assertIn("2 experiments added to the cart. 1 of them through study accessions.", page)
        self.assertIn("Not in miSRA (1): SRX999", page)
        self.assertIn("(1): HELLO", page)

    def test_cart_upload_files(self):
        # a metadata table of an earlier download: its study column must not add the whole study
        self.client.post(reverse("misra:cart_add"), {"mode": "ids", "exp": ["SRX001", "SRX004"]})
        tsv = b"".join(self.client.get(reverse("misra:cart_tsv")).streaming_content)
        self.client.post(reverse("misra:cart_clear"))
        self.upload("experiments_metadata.tsv", tsv)
        self.assertEqual(self.cart(), ["SRX001", "SRX004"])
        # JSON, accessions inside file names, gzip
        import gzip
        import json
        self.upload("sel.json.gz", gzip.compress(json.dumps({"files": ["SRX002_trimmed.fa"]}).encode()))
        self.assertEqual(self.cart(), ["SRX001", "SRX002", "SRX004"])
        # studies only when the file has no experiment accessions
        self.upload("studies.txt", b"study\nSRP2\n")
        self.assertEqual(self.cart(), ["SRX001", "SRX002", "SRX004", "SRX005"])

    def test_cart_upload_nothing_or_not_text(self):
        r = self.upload("list.txt", b"SRX999\nnothing else\n")
        self.assertContains(r, "No miSRA experiments found in list.txt. Not in miSRA: SRX999")
        r = self.upload("x.bin", b"\x00\x01SRX001")
        self.assertContains(r, "not a text file")
        r = self.upload("x.gz", b"\x1f\x8bbroken")
        self.assertContains(r, "could not be read")
        self.assertEqual(self.cart(), [])

    @override_settings(MISRA_CART_LIMIT=2)
    def test_cart_limit(self):
        r = self.client.post(reverse("misra:cart_add"), {"mode": "query", "scope": "all"})
        self.assertContains(r, "limited to 2")
        self.assertEqual(CartItem.objects.count(), 2)

    def test_studies_ticked_add(self):
        r = self.client.post(reverse("misra:cart_add"), {"mode": "query", "scope": "all", "f_study": ["SRP2"],
                                                         "f_tissue": "blood"})
        self.assertContains(r, "1 experiment added")
        self.assertEqual(list(CartItem.objects.values_list("exp_id", flat=True)), ["SRX005"])


class NotReadyTests(TestCase):
    def test_browse_without_index(self):
        index_store.reset_for_tests()
        self.assertEqual(self.client.get(reverse("misra:browse")).status_code, 503)


class BackLinkTests(TestCase):
    """Links from the result tables carry the current view; the detail pages lead back to it."""

    @classmethod
    def setUpTestData(cls):
        build_index(sample_records(), sample_studies())

    def setUp(self):
        index_store.reset_for_tests()

    def test_table_links_carry_the_browse_view(self):
        from urllib.parse import parse_qs, urlsplit
        r = self.client.get(reverse("misra:browse") + "?f_tissue=blood&sort=read_count")
        html = r.content.decode()
        start = html.index(reverse("misra:experiment", args=["SRX005"]))
        link = html[start:html.index('"', start)].replace("&amp;", "&")
        back = parse_qs(urlsplit(link).query)["back"][0]
        self.assertTrue(back.startswith(reverse("misra:browse") + "?"))
        self.assertEqual(parse_qs(urlsplit(back).query)["f_tissue"], ["blood"])

    def test_back_link_accepts_only_misra_paths(self):
        from django.test import RequestFactory
        from misra.views import _back_link
        rf = RequestFactory()
        browse = reverse("misra:browse") + "?f_tissue=blood"
        self.assertEqual(_back_link(rf.get("/", {"back": browse}))["label"], "Back to the results")
        self.assertEqual(_back_link(rf.get("/", {"back": reverse("misra:cart")}))["label"], "Back to your cart")
        self.assertEqual(_back_link(rf.get("/", {"back": reverse("misra:selection", args=["abc"])}))["label"],
                         "Back to the selection")
        for bad in ["https://evil.example/", "//evil.example/misra/", "/admin/", "", "/misra/\r\nX: y"]:
            self.assertIsNone(_back_link(rf.get("/", {"back": bad})), bad)
