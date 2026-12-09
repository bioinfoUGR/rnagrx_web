"""The "Heatmap and PCA" page of a finished sRNAbench job and its data endpoint."""
from __future__ import annotations

from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from jobs.models import Job

from . import explore
from .de import Parent


def _bench_job(slug: str) -> Job:
    return get_object_or_404(Job, slug=slug, app="srnatoolbox", tool="srnabench")


@require_GET
def explore_view(request, slug):
    job = _bench_job(slug)
    tables = explore.available_tables(job) if job.status == Job.DONE else []
    parent = Parent(job) if tables else None
    if not tables or len(parent.samples) < 2:
        return render(request, "srnatoolbox/explore_unavailable.html", {"bench": job, "parent": parent}, status=409)
    s = explore.parse(request.GET, parent, tables)
    chosen = set(s.samples)
    # back to the sRNAde job the user came from (only one of this job's own), else to the sRNAbench job
    came_from = job.children.filter(tool="srnade", slug=request.GET.get("from", "")[:40]).first()
    back = came_from or job
    config = {
        "data_url": reverse("srnatoolbox:explore_data", args=[job.slug]),
        "sample_url": reverse("srnatoolbox:job_sample", args=[job.slug, "__name__"]),
        "columns": parent.columns,
        "samples": [{"name": x["name"], "annotations": x["annotations"]} for x in parent.samples],
    }
    return render(request, "srnatoolbox/explore.html", {
        "bench": job, "parent": parent, "tables": [(k, label, explore.table_group(k)) for k, label in tables], "s": s, "config": config, "back": back,
        "back_label": f"sRNAde job {back.slug}" if came_from else f"sRNAbench job {job.slug}",
        "de_sources": explore.de_sources(job), "row_counts": explore.ROW_COUNTS,
        "feature_counts": explore.FEATURE_COUNTS, "distances": explore.SHORT_DISTANCES,
        "mds_distances": [(k, explore.SHORT_DISTANCES[k]) for k in explore.MDS_DISTANCES],
        "linkages": explore.LINKAGES, "values": explore.VALUE_LABELS, "names_text": "\n".join(s.names),
        "sample_rows": [(x["name"], str(x["annotations"].get(parent.columns[0], "")) if parent.columns else "",
                         x["name"] in chosen) for x in parent.samples],
        "all_selected": len(s.samples) == len(parent.samples),
    })


@require_http_methods(["GET", "POST"])
def explore_data(request, slug):
    """JSON (or ?format=tsv) of one view. POST is accepted because a pasted list of names can be too long for a URL."""
    q = request.POST if request.method == "POST" else request.GET
    job = _bench_job(slug)
    if job.status != Job.DONE:
        raise Http404
    tables = explore.available_tables(job)
    if not tables:
        raise Http404
    parent = Parent(job)
    s = explore.parse(q, parent, tables)
    try:
        data = explore.compute(job, parent, s)
    except explore.ExploreError as e:
        return JsonResponse({"error": str(e)}, status=400)
    if q.get("format") == "tsv":
        response = HttpResponse(explore.as_tsv(data), content_type="text/tab-separated-values; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{job.slug}_{s.view}.tsv"'
        return response
    return JsonResponse(data, json_dumps_params={"separators": (",", ":"), "ensure_ascii": False})
