"""Write srnatoolbox/protocols.json from the installed srnatoolbox_py (run after updating it on the server).

The web site runs in its own Python environment and cannot import srnatoolbox_py, so the protocol table of
sRNAbench (adapters, random bases, UMI designs, synonyms) and some defaults (microRNA alignment) are dumped by the conda env's Python into a JSON file
that the sRNAbench form reads.
"""
import json
import subprocess
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

TARGET = Path(__file__).resolve().parents[2] / "protocols.json"
DUMP = """
import json
from srnatoolbox.core.defaults import defaults_bench as d
keys = ("adapter_sequence", "adapter_R2", "protocol_name", "random_5p", "random_3p", "umi_design")
defaults = {"mirna_align_type": getattr(d, "MIRNA_BOWTIE_ALIGN_TYPE", "n"),
            "mirna_seed_length": getattr(d, "MIRNA_BOWTIE_SEED_LENGTH", 20)}
print(json.dumps({"protocols": {k: {x: v[x] for x in keys if x in v} for k, v in d.PROTOCOLS.items()},
                  "synonyms": d.synon, "choices": list(d.PROTOCOL_CHOICES), "defaults": defaults},
                 indent=1, sort_keys=True))
"""


class Command(BaseCommand):
    help = __doc__.splitlines()[0]

    def handle(self, *args, **opts):
        python = Path(settings.SRNATOOLBOX_ENV) / "bin" / "python"
        proc = subprocess.run([str(python), "-I", "-c", DUMP], capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            raise CommandError(proc.stderr[-2000:])
        data = json.loads(proc.stdout)
        TARGET.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
        self.stdout.write(f"{len(data['protocols'])} protocols written to {TARGET}")
