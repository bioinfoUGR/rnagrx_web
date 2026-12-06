"""The sRNAtoolbox database manifest: SRNATOOLBOX_DB/species_manifest.json.

The manifest lists the miRNA reference files and, per genome assembly, the files that
`srnatoolbox populate --download` may fetch. Only files listed there are served.

Layout (written by `sRNAhelper manifest -db <SRNATOOLBOX_DB>` of srnatoolbox_py, not by this site):
    {"version": "3.0", "db_version": ..., "generated": ...,
     "mirna":  {"files": [{"tag", "size", "category", "sha256", "mtime"}, ...], "total_size": ...},
     "common": {"files": [...], "total_size": ...},          # species-independent files (since 3.0)
     "species": {"<assembly or COLL_* collection>": {"taxon_id", "organism_name", "common_name",
                                                       "files": [...], "total_size", "meta", ...}, ...}}
A tag is the file's path relative to SRNATOOLBOX_DB. Version 2.0 (no `common`, `tax_id` as an
int) is read as well. Collections have negative pseudo taxon ids ("-871"); taxon ids are
compared as strings.

The parsed manifest is cached per process and re-read when the file changes (checked at most
every CHECK_SECONDS), so a regenerated manifest is served without a restart.
"""
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from django.conf import settings

logger = logging.getLogger(__name__)

MANIFEST_NAME = "species_manifest.json"
CHECK_SECONDS = 60


class ManifestUnavailable(Exception):
    """SRNATOOLBOX_DB is not configured or the manifest cannot be read."""


@dataclass(frozen=True)
class Manifest:
    root: Path
    data: dict
    sizes: dict = field(default_factory=dict)      # tag -> size of every downloadable file
    by_taxon: dict = field(default_factory=dict)   # taxon id (str) -> [assembly, ...]

    @property
    def species(self) -> dict:
        return self.data.get("species", {})

    @property
    def mirna(self) -> dict:
        return self.data.get("mirna", {})

    @property
    def common(self) -> dict:
        return self.data.get("common", {})

    def path_of(self, tag: str) -> Path | None:
        """Absolute path of a listed file, or None if the tag is not in the manifest."""
        if tag not in self.sizes:
            return None
        return self.root / tag


def taxon_of(entry: dict) -> str:
    return str(entry.get("taxon_id", entry.get("tax_id", "")))


def _safe_tag(tag) -> bool:
    """A relative path inside the database folder (no absolute paths, no '..')."""
    if not isinstance(tag, str) or not tag or "\\" in tag or "\x00" in tag:
        return False
    p = PurePosixPath(tag)
    return not p.is_absolute() and ".." not in p.parts and "." not in p.parts


def parse(root: Path, data: dict) -> Manifest:
    sizes, by_taxon = {}, {}
    entries = [data.get("mirna", {}), data.get("common", {})] + list(data.get("species", {}).values())
    for entry in entries:
        for f in entry.get("files", []):
            tag = f.get("tag")
            if _safe_tag(tag):
                sizes[tag] = f.get("size")
            else:
                logger.warning("manifest: ignoring unsafe tag %r", tag)
    for accession, entry in data.get("species", {}).items():
        by_taxon.setdefault(taxon_of(entry), []).append(accession)
    return Manifest(root=root, data=data, sizes=sizes, by_taxon=by_taxon)


_lock = threading.Lock()
_state = {"key": None, "manifest": None, "checked": 0.0}


def reset_cache():
    with _lock:
        _state.update(key=None, manifest=None, checked=0.0)


def get_manifest() -> Manifest:
    if not settings.SRNATOOLBOX_DB:
        raise ManifestUnavailable("SRNATOOLBOX_DB is not set")
    root = Path(settings.SRNATOOLBOX_DB).resolve()
    path = root / MANIFEST_NAME
    now = time.monotonic()
    with _lock:
        cached = _state["manifest"]
        if cached is not None and cached.root == root and now - _state["checked"] < CHECK_SECONDS:
            return cached
    try:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
        if cached is not None and key == _state["key"]:
            manifest = cached
        else:
            manifest = parse(root, json.loads(path.read_text()))
            logger.info("manifest loaded: %s (%d files)", path, len(manifest.sizes))
    except (OSError, ValueError) as exc:
        raise ManifestUnavailable(f"cannot read {MANIFEST_NAME}") from exc
    with _lock:
        _state.update(key=key, manifest=manifest, checked=now)
    return manifest
