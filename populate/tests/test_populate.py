import json
import os
import shutil
import tempfile
from pathlib import Path

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from populate import manifest as manifest_mod

MANIFEST = {
    "version": "3.0",
    "db_version": "2026-12-06",
    "generated": "2026-03-03T17:35:36+00:00",
    "mirna": {"files": [{"tag": "mirna/mgdb3.tsv", "size": 5, "category": "reference"}], "total_size": 5},
    "common": {"files": [{"tag": "models/v1/model.json", "size": 2, "category": "common"}], "total_size": 2},
    "species": {
        "GCF_000001405.40": {
            "taxon_id": "9606", "organism_name": "Homo sapiens", "common_name": "human", "total_size": 7,
            "files": [{"tag": "sequences/GCF_000001405.40/hsa.fa", "size": 7, "category": "genome"},
                      {"tag": "../outside.txt", "size": 1, "category": "genome"}],
        },
        "GCF_000001635.27": {  # 2.0 style: int tax_id
            "tax_id": 10090, "organism_name": "Mus musculus", "common_name": "mouse", "total_size": 0, "files": [],
        },
        "COLL_VIRUS_HUMAN": {
            "taxon_id": "-871", "organism_name": "Human viruses", "common_name": "", "total_size": 0, "files": [],
            "meta": {"kind": "collection"},
        },
    },
}


class PopulateTests(SimpleTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.db = self.tmp / "db"
        (self.db / "mirna").mkdir(parents=True)
        (self.db / "sequences" / "GCF_000001405.40").mkdir(parents=True)
        (self.db / "mirna" / "mgdb3.tsv").write_text("mirna")
        (self.db / "sequences" / "GCF_000001405.40" / "hsa.fa").write_text(">x\nACG\n")
        (self.db / "models" / "v1").mkdir(parents=True)
        (self.db / "models" / "v1" / "model.json").write_text("{}")
        (self.db / "unlisted.txt").write_text("secret")
        (self.db / "big.bin").write_bytes(bytes(range(100)))
        (self.tmp / "outside.txt").write_text("x")
        self.write_manifest(MANIFEST)
        override = override_settings(SRNATOOLBOX_DB=str(self.db))
        override.enable()
        self.addCleanup(override.disable)
        manifest_mod.reset_cache()
        self.addCleanup(manifest_mod.reset_cache)

    def write_manifest(self, data):
        (self.db / manifest_mod.MANIFEST_NAME).write_text(json.dumps(data))

    def get_json(self, url, status=200):
        response = self.client.get(url)
        self.assertEqual(response.status_code, status, response.content)
        self.assertEqual(response["Content-Type"], "application/json")
        return response.json()

    def test_paths_used_by_srnatoolbox_py(self):
        # POPULATE_SERVER_URL + these suffixes (srnatoolbox/pipelines/srnahelper/runs_helper.py)
        self.assertEqual(reverse("populate:species"), "/toolbox/populate/species/")
        self.assertEqual(reverse("populate:species_list"), "/toolbox/populate/species/list/")
        self.assertEqual(reverse("populate:file", args=["mirna/mgdb3.tsv"]), "/toolbox/populate/file/mirna/mgdb3.tsv")

    def test_species_by_assembly(self):
        data = self.get_json("/toolbox/populate/species/?assembly=GCF_000001405.40")
        self.assertEqual(list(data["species"]), ["GCF_000001405.40"])
        self.assertEqual(data["mirna"], MANIFEST["mirna"])
        self.assertEqual(data["common"], MANIFEST["common"])

    def test_collection_by_key_and_negative_taxon(self):
        data = self.get_json("/toolbox/populate/species/?assembly=COLL_VIRUS_HUMAN")
        self.assertEqual(data["species"]["COLL_VIRUS_HUMAN"]["meta"], {"kind": "collection"})
        self.assertEqual(list(self.get_json("/toolbox/populate/species/?taxon=-871")["species"]), ["COLL_VIRUS_HUMAN"])

    def test_common(self):
        data = self.get_json("/toolbox/populate/common/")
        self.assertEqual(data, {"db_version": "2026-12-06", "mirna": MANIFEST["mirna"], "common": MANIFEST["common"]})
        response = self.client.get("/toolbox/populate/file/models/v1/model.json")
        self.assertEqual(response.status_code, 200)
        response.close()

    def test_manifest_2_0_without_common(self):
        old = {k: v for k, v in MANIFEST.items() if k not in ("common", "db_version")} | {"version": "2.0"}
        self.write_manifest(old)
        self.assertEqual(self.get_json("/toolbox/populate/species/?taxon=9606")["common"], {})
        self.assertEqual(self.get_json("/toolbox/populate/common/")["common"], {})

    def test_species_by_taxon_accepts_both_keys(self):
        self.assertIn("GCF_000001405.40", self.get_json("/toolbox/populate/species/?taxon=9606")["species"])
        self.assertIn("GCF_000001635.27", self.get_json("/toolbox/populate/species/?taxon=10090")["species"])

    def test_species_errors(self):
        self.assertIn("error", self.get_json("/toolbox/populate/species/", 400))
        self.assertIn("error", self.get_json("/toolbox/populate/species/?taxon=1", 404))
        self.assertIn("error", self.get_json("/toolbox/populate/species/?assembly=GCF_nope", 404))

    def test_species_list(self):
        data = self.get_json("/toolbox/populate/species/list/")
        self.assertEqual(data["count"], 3)
        self.assertIn({"assembly": "GCF_000001635.27", "taxon_id": "10090", "organism_name": "Mus musculus",
                       "common_name": "mouse", "total_size": 0}, data["species"])

    def test_manifest_info(self):
        data = self.get_json("/toolbox/populate/manifest/info/")
        self.assertEqual(data, {"version": "3.0", "db_version": "2026-12-06", "generated": "2026-03-03T17:35:36+00:00",
                                "species_count": 3, "mirna_file_count": 1, "mirna_total_size": 5,
                                "common_file_count": 1, "common_total_size": 2})

    def test_old_reload_endpoint_is_gone(self):
        self.assertEqual(self.client.get("/toolbox/populate/manifest/reload/").status_code, 404)

    def test_download_listed_file(self):
        response = self.client.get("/toolbox/populate/file/sequences/GCF_000001405.40/hsa.fa")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b">x\nACG\n")
        self.assertEqual(response["Content-Type"], "application/octet-stream")
        self.assertEqual(response["Content-Length"], "7")
        self.assertIn('attachment; filename="hsa.fa"', response["Content-Disposition"])
        self.assertNotIn("Content-Encoding", response)
        self.assertEqual(response["Accept-Ranges"], "bytes")
        response.close()

    def ranged(self, header):
        manifest = {**MANIFEST, "common": {"files": [{"tag": "big.bin", "size": 100}], "total_size": 100}}
        self.write_manifest(manifest)
        manifest_mod.reset_cache()
        return self.client.get("/toolbox/populate/file/big.bin", headers={"Range": header})

    def test_range_requests(self):
        cases = {"bytes=10-19": (10, 19), "bytes=90-": (90, 99), "bytes=-5": (95, 99), "bytes=95-500": (95, 99)}
        for header, (start, end) in cases.items():
            with self.subTest(header=header):
                response = self.ranged(header)
                self.assertEqual(response.status_code, 206)
                self.assertEqual(response["Content-Range"], f"bytes {start}-{end}/100")
                self.assertEqual(response["Content-Length"], str(end - start + 1))
                self.assertEqual(b"".join(response.streaming_content), bytes(range(start, end + 1)))

    def test_range_unsatisfiable_or_ignored(self):
        for header in ["bytes=100-", "bytes=20-10", "bytes=-0"]:
            with self.subTest(header=header):
                response = self.ranged(header)
                self.assertEqual(response.status_code, 416)
                self.assertEqual(response["Content-Range"], "bytes */100")
        for header in ["bytes=0-1,5-6", "items=0-5", "bytes=-"]:  # unsupported: whole file
            with self.subTest(header=header):
                response = self.ranged(header)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(b"".join(response.streaming_content), bytes(range(100)))
                response.close()

    def test_download_percent_encoded_tag(self):
        response = self.client.get("/toolbox/populate/file/mirna%2Fmgdb3.tsv")
        self.assertEqual(response.status_code, 200)
        response.close()

    def test_head(self):
        response = self.client.head("/toolbox/populate/file/mirna/mgdb3.tsv")
        self.assertEqual(response.status_code, 200)
        response.close()

    def test_post_not_allowed(self):
        self.assertEqual(self.client.post("/toolbox/populate/species/list/").status_code, 405)

    def test_only_listed_files_are_served(self):
        for tag in ["unlisted.txt", "species_manifest.json", "../outside.txt", "mirna/../unlisted.txt",
                    "%2E%2E/outside.txt", "/etc/passwd"]:
            with self.subTest(tag=tag):
                self.assertIn("error", self.get_json(f"/toolbox/populate/file/{tag}", 404))

    def test_listed_but_missing_file(self):
        (self.db / "mirna" / "mgdb3.tsv").unlink()
        self.get_json("/toolbox/populate/file/mirna/mgdb3.tsv", 404)

    def test_symlink_out_of_the_database_is_refused(self):
        target = self.db / "sequences" / "GCF_000001405.40" / "hsa.fa"
        target.unlink()
        os.symlink(self.tmp / "outside.txt", target)
        self.get_json("/toolbox/populate/file/sequences/GCF_000001405.40/hsa.fa", 404)

    def test_manifest_missing_or_broken(self):
        (self.db / manifest_mod.MANIFEST_NAME).write_text("{not json")
        self.assertIn("error", self.get_json("/toolbox/populate/species/list/", 503))
        (self.db / manifest_mod.MANIFEST_NAME).unlink()
        self.get_json("/toolbox/populate/manifest/info/", 503)
        with override_settings(SRNATOOLBOX_DB=""):
            self.get_json("/toolbox/populate/manifest/info/", 503)

    def test_changed_manifest_is_reloaded(self):
        self.assertEqual(self.get_json("/toolbox/populate/manifest/info/")["version"], "3.0")
        self.write_manifest({**MANIFEST, "version": "3.1"})
        os.utime(self.db / manifest_mod.MANIFEST_NAME, ns=(1, 1))  # a different mtime for sure
        # Within CHECK_SECONDS the cached copy is served ...
        self.assertEqual(self.get_json("/toolbox/populate/manifest/info/")["version"], "3.0")
        # ... afterwards the change is picked up.
        manifest_mod._state["checked"] -= manifest_mod.CHECK_SECONDS + 1
        self.assertEqual(self.get_json("/toolbox/populate/manifest/info/")["version"], "3.1")
