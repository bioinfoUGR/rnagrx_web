"""“Annotate now”: edit the sample annotation of a finished sRNAbench job (see annotate.py)."""
from __future__ import annotations

import csv
import io

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from jobs.models import Job
from jobs.samplesheet import SheetError, parse

from . import annotate

NAME_HEADERS = ("name", "sample")


def _job(slug: str) -> Job:
    job = get_object_or_404(Job, slug=slug, app="srnatoolbox", tool="srnabench")
    if job.status != Job.DONE:
        raise Http404("Only finished jobs can be annotated.")
    return job


def _norm(name) -> str:
    return " ".join(str(name or "").split())


def _from_post(post, names: list[str]) -> tuple[list[str], dict[str, dict]]:
    """Columns as typed (blank ones dropped) and {sample: {column: value}} from the grid."""
    raw = [_norm(c) for c in post.getlist("col")]
    values: dict[str, dict] = {}
    for i, name in enumerate(names):
        cells = post.getlist(f"v{i}")
        values[name] = {c: (cells[j] if j < len(cells) else "") for j, c in enumerate(raw) if c}
    return raw, values


def _from_sheet(rows: list[list[str]], names: list[str]) -> tuple[list[str], dict[str, dict], list[str]]:
    """Columns, values and notes from an uploaded sheet; samples are matched by the name (or sample) column."""
    header = [_norm(h) for h in rows[0]]
    lower = [h.lower() for h in header]
    key = next((lower.index(h) for h in NAME_HEADERS if h in lower), None)
    if key is None:
        raise SheetError("The sheet needs a column “name” (or “sample”) with the sample names of this job.")
    skip = {key} | {i for i, h in enumerate(lower) if h in ("file",) + NAME_HEADERS}
    columns = [h for i, h in enumerate(header) if i not in skip and h]
    index = {h: i for i, h in enumerate(header) if i not in skip and h}
    known = set(names)
    values: dict[str, dict] = {}
    unknown = []
    for row in rows[1:]:
        name = _norm(row[key]) if key < len(row) else ""
        if name not in known:
            if name:
                unknown.append(name)
            continue
        values[name] = {c: (row[i] if i < len(row) else "") for c, i in index.items()}
    notes = []
    if unknown:
        notes.append(f"{len(unknown)} row(s) name samples that are not in this job and were left out: "
                     + ", ".join(unknown[:5]) + ("…" if len(unknown) > 5 else ""))
    missing = [n for n in names if n not in values]
    if missing:
        notes.append(f"{len(missing)} sample(s) of this job are not in the sheet; their cells stay empty.")
    return columns, values, notes


def _template(job: Job, columns: list[str], ann: dict[str, dict]) -> HttpResponse:
    out = io.StringIO()
    w = csv.writer(out, delimiter="\t", lineterminator="\n")
    w.writerow(["name"] + columns)
    for s in job.inputs.get("samples", []):
        w.writerow([s["name"]] + [ann.get(s["name"], {}).get(c, "") for c in columns])
    response = HttpResponse(out.getvalue(), content_type="text/tab-separated-values; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="annotation_{job.slug}.tsv"'
    return response


def _report_text(report: dict) -> str:
    if not report["dataset"]:
        return "Annotation saved for this job (its dataset no longer exists)."
    parts = []
    if report["columns_added"]:
        parts.append("new column(s) " + ", ".join(report["columns_added"]))
    if report["cells_filled"]:
        parts.append(f"{report['cells_filled']} empty cell(s) filled")
    text = "Annotation saved for this job. Dataset sample sheet: " + ("; ".join(parts) if parts else "nothing new")
    if report["kept"]:
        text += (f"; {report['kept']} cell(s) already had another value in the dataset and were kept there"
                 " (this job uses your values)")
    return text + "."


@require_http_methods(["GET", "POST"])
def annotate_view(request, slug):
    job = _job(slug)
    names = [s["name"] for s in job.inputs.get("samples", [])]
    columns, ann = annotate.effective(job)
    if request.GET.get("format") == "tsv":
        return _template(job, columns, ann)
    notes: list[str] = []
    error = ""
    if request.method == "POST":
        if request.POST.get("action") == "upload":
            upload = request.FILES.get("sheet")
            try:
                if upload is None:
                    raise SheetError("Choose a sample sheet file.")
                columns, ann, notes = _from_sheet(parse(upload.read(), upload.name), names)
                notes.insert(0, "Sheet read. Check the values and save.")
            except SheetError as e:
                error = str(e)
        else:
            raw, values = _from_post(request.POST, names)
            try:
                report = annotate.save(job, raw, values)
            except annotate.AnnotationError as e:
                error = str(e)
                columns, ann = [c for c in raw if c], values
            else:
                messages.success(request, _report_text(report))
                return redirect(job.get_absolute_url())
    rows = [(i, n, [ann.get(n, {}).get(c, "") for c in columns]) for i, n in enumerate(names)]
    return render(request, "srnatoolbox/annotate.html", {
        "job": job, "columns": columns, "rows": rows, "notes": notes, "error": error,
        "dataset": annotate.dataset_of(job), "max_columns": annotate.MAX_COLUMNS,
    })
