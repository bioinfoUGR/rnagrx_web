"""JSON and file endpoints of the sRNAtoolbox database download API.

Same paths and response shapes as the old site's toolbox/populate endpoints, which
srnatoolbox_py (pipelines/srnahelper/runs_helper.py) reads:
    GET species/?assembly=<accession> | ?taxon=<taxon id>  -> {"mirna": {...}, "species": {acc: {...}}}
    GET species/list/                                      -> {"count": n, "species": [{...}, ...]}
    GET manifest/info/                                     -> version, date, counts
    GET file/<tag>                                         -> the file (only tags listed in the manifest)
The old public manifest/reload/ endpoint is gone: the manifest is re-read when it changes.
Errors are JSON {"error": ...} with an HTTP status.
"""
import functools
import logging

from django.http import FileResponse, JsonResponse
from django.views.decorators.http import require_safe

from .manifest import ManifestUnavailable, get_manifest, taxon_of

logger = logging.getLogger(__name__)


def _error(message, status):
    return JsonResponse({"error": message}, status=status)


def _with_manifest(view):
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            manifest = get_manifest()
        except ManifestUnavailable as exc:
            logger.error("populate: %s (%s)", exc, exc.__cause__)
            return _error("The sRNAtoolbox database is not available right now.", 503)
        return view(request, manifest, *args, **kwargs)

    return require_safe(wrapper)


@_with_manifest
def species(request, manifest):
    assembly = request.GET.get("assembly", "").strip()
    taxon = request.GET.get("taxon", "").strip()
    if not assembly and not taxon:
        return _error("Provide ?assembly=<accession> or ?taxon=<taxon_id>", 400)
    matched = {}
    if assembly and assembly in manifest.species:
        matched[assembly] = manifest.species[assembly]
    if taxon:
        for accession in manifest.by_taxon.get(taxon, []):
            matched[accession] = manifest.species[accession]
    if not matched:
        return _error(f"No species found for identifier: {assembly or taxon}", 404)
    return JsonResponse({"mirna": manifest.mirna, "species": matched})


@_with_manifest
def species_list(request, manifest):
    rows = [
        {
            "assembly": accession,
            "taxon_id": taxon_of(entry),
            "organism_name": entry.get("organism_name", ""),
            "common_name": entry.get("common_name", ""),
            "total_size": entry.get("total_size", 0),
        }
        for accession, entry in manifest.species.items()
    ]
    return JsonResponse({"count": len(rows), "species": rows})


@_with_manifest
def manifest_info(request, manifest):
    return JsonResponse({
        "version": manifest.data.get("version"),
        "generated": manifest.data.get("generated"),
        "species_count": len(manifest.species),
        "mirna_file_count": len(manifest.mirna.get("files", [])),
        "mirna_total_size": manifest.mirna.get("total_size", 0),
    })


@_with_manifest
def download_file(request, manifest, tag):
    path = manifest.path_of(tag)
    if path is None:
        return _error(f"Not in the database manifest: {tag}", 404)
    # Listed files only; also refuse anything that resolves outside the database folder.
    resolved = path.resolve()
    if not resolved.is_relative_to(manifest.root) or not resolved.is_file():
        return _error(f"File not found: {tag}", 404)
    return FileResponse(open(resolved, "rb"), as_attachment=True, filename=resolved.name,
                        content_type="application/octet-stream")
