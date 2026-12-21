import json
import os
import sys
import tempfile
from pathlib import Path

from django.test import SimpleTestCase, override_settings

from srnatoolbox import contamination

# fake bowtie: genome index maps reads starting with A, bacteria with C, virus with G; prints names, --un the rest
FAKE_BOWTIE = f"""#!{sys.executable}
import sys
a = sys.argv
index, un, reads = a[a.index("-x") + 1].lower(), a[a.index("--un") + 1], a[-1]
first = {{"genome": "A", "bacteria": "C", "virus": "G"}}[[k for k in ("genome", "bacteria", "virus") if k in index][0]]
lines = open(reads).read().split()
with open(un, "w") as out:
    for name, seq in zip(lines[::2], lines[1::2]):
        if seq.startswith(first):
            print(name[1:])
        else:
            out.write(name + "\\n" + seq + "\\n")
"""


def make_index(base: Path):
    base.parent.mkdir(parents=True, exist_ok=True)
    for part in (".1", ".2", ".3", ".4", ".rev.1", ".rev.2"):
        Path(f"{base}{part}.ebwt").write_text("")


class ContaminationTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        env, db = root / "env", root / "db"
        (env / "bin").mkdir(parents=True)
        bowtie = env / "bin" / "bowtie"
        bowtie.write_text(FAKE_BOWTIE)
        bowtie.chmod(0o755)
        make_index(db / "sequences/GENOME1/genome1_canon.fa")
        make_index(db / "sequences/COLL_BACTERIA_GENUS/COLL_BACTERIA_GENUS.fa")
        make_index(db / "sequences/COLL_VIRUS_ALL/COLL_VIRUS_ALL.fa")
        (db / "files.json").write_text(json.dumps(
            {"GENOME1": {"genome": [{"bowtie": "sequences/GENOME1/genome1_canon.fa"}]}}))
        self.bench = root / "job" / "bench"
        s1 = self.bench / "S1"
        s1.mkdir(parents=True)
        (s1 / "reads_annot.json").write_text(
            json.dumps({"sequence": "AAAA", "count": 60.0}) + "\n" + json.dumps({"sequence": "CCCC", "count": 10.0}))
        (s1 / "unassigned_reads.fa").write_text(">1#20.0\nGGGG\n>2#10.0\nTTTT\n")
        s2 = self.bench / "S2"
        s2.mkdir()
        (s2 / "reads_annot.json").write_text(json.dumps({"sequence": "TTTT", "count": 5}) + "\n")
        self.settings = override_settings(SRNATOOLBOX_ENV=str(env), SRNATOOLBOX_DB=str(db))
        self.settings.enable()

    def tearDown(self):
        self.settings.disable()
        self.tmp.cleanup()

    def test_sequential_stages(self):
        job_dir = self.bench.parent
        res = contamination.run(job_dir, self.bench, ["S1", "S2", "missing"], "GENOME1", lambda m: None,
                                env=os.environ.copy())
        self.assertEqual(res, {"S1": {"genome": 60.0, "bacteria": 10.0, "virus": 20.0},
                               "S2": {"genome": 0.0, "bacteria": 0.0, "virus": 0.0}})
        self.assertEqual(contamination.load(job_dir), res)
        self.assertEqual(list((job_dir / "qc").glob("reads_*")), [])

    def test_no_genome(self):
        res = contamination.run(self.bench.parent, self.bench, ["S1"], None, lambda m: None)
        # without the genome stage, the A reads stay unmapped
        self.assertEqual(res["S1"], {"genome": None, "bacteria": 10.0, "virus": 20.0})

    def test_load_missing(self):
        self.assertEqual(contamination.load(Path(self.tmp.name) / "nothing"), {})
