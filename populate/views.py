"""JSON and file endpoints of the sRNAtoolbox database download API.

Same paths and response shapes as the old site's toolbox/populate endpoints, which
srnatoolbox_py (pipelines/srnahelper/runs_helper.py) reads:
    GET species/?assembly=<key> | ?taxon=<taxon id>  -> {"mirna", "common", "species": {key: {...}}}
    GET species/list/                                -> {"count": n, "species": [{...}, ...]}
    GET common/                                      -> {"db_version", "mirna", "common"} (local builds)
    GET manifest/info/                               -> versions, date, counts
    GET file/<tag>                                   -> the file (only tags listed in the manifest);
                                                        a single `Range: bytes=` range gives 206
The old public manifest/reload/ endpoint is gone: the manifest is re-read when it changes.
Errors are JSON {"error": ...} with an HTTP status.
"""
import functools
import logging
import re

from django.http import FileResponse, HttpResponse, JsonResponse, StreamingHttpResponse
from django.views.decorators.http import require_safe

from .manifest import ManifestUnavailable, get_manifest, taxon_of

logger = logging.getLogger(__name__)

CHUNK = 1024 * 1024
RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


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
    if assembly and assembly in manifest.species:  # plain key lookup: GCF_/GCA_ and COLL_* collections
        matched[assembly] = manifest.species[assembly]
    if taxon:
        for accession in manifest.by_taxon.get(taxon, []):
            matched[accession] = manifest.species[accession]
    if not matched:
        return _error(f"No species found for identifier: {assembly or taxon}", 404)
    return JsonResponse({"mirna": manifest.mirna, "common": manifest.common, "species": matched})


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
def common(request, manifest):
    return JsonResponse({"db_version": manifest.data.get("db_version"),
                         "mirna": manifest.mirna, "common": manifest.common})


@_with_manifest
def manifest_info(request, manifest):
    return JsonResponse({
        "version": manifest.data.get("version"),
        "db_version": manifest.data.get("db_version"),
        "generated": manifest.data.get("generated"),
        "species_count": len(manifest.species),
        "mirna_file_count": len(manifest.mirna.get("files", [])),
        "mirna_total_size": manifest.mirna.get("total_size", 0),
        "common_file_count": len(manifest.common.get("files", [])),
        "common_total_size": manifest.common.get("total_size", 0),
    })


def _parse_range(header, size):
    """(start, end) inclusive for one satisfiable `bytes=` range; None to send the whole file
    (no or unsupported header, e.g. several ranges); "unsatisfiable" for 416."""
    m = RANGE_RE.match(header.strip())
    if not m or (not m.group(1) and not m.group(2)):
        return None
    first, last = m.groups()
    if not first:  # suffix range: the last N bytes
        n = int(last)
        if n == 0 or size == 0:
            return "unsatisfiable"
        return max(size - n, 0), size - 1
    start = int(first)
    end = min(int(last), size - 1) if last else size - 1
    if start >= size or (last and int(last) < start):
        return "unsatisfiable"
    return start, end


def _file_part(fh, start, length):
    try:
        fh.seek(start)
        while length > 0:
            data = fh.read(min(CHUNK, length))
            if not data:
                break
            length -= len(data)
            yield data
    finally:
        fh.close()


@_with_manifest
def download_file(request, manifest, tag):
    path = manifest.path_of(tag)
    if path is None:
        return _error(f"Not in the database manifest: {tag}", 404)
    # Listed files only; also refuse anything that resolves outside the database folder.
    resolved = path.resolve()
    if not resolved.is_relative_to(manifest.root) or not resolved.is_file():
        return _error(f"File not found: {tag}", 404)
    size = resolved.stat().st_size
    byte_range = _parse_range(request.headers.get("Range", ""), size)
    if byte_range == "unsatisfiable":
        response = HttpResponse(status=416)
        response["Content-Range"] = f"bytes */{size}"
    elif byte_range is None:
        response = FileResponse(open(resolved, "rb"), as_attachment=True, filename=resolved.name,
                                content_type="application/octet-stream")
    else:
        start, end = byte_range
        response = StreamingHttpResponse(_file_part(open(resolved, "rb"), start, end - start + 1),
                                         status=206, content_type="application/octet-stream")
        response["Content-Range"] = f"bytes {start}-{end}/{size}"
        response["Content-Length"] = str(end - start + 1)
        response["Content-Disposition"] = f'attachment; filename="{resolved.name}"'
    response["Accept-Ranges"] = "bytes"
    return response
