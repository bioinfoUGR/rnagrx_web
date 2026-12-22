"""Quality (mirnaQC) tab of an sRNAbench job: percentiles of each sample against a miSRA background, and downloads."""
from __future__ import annotations

import io

from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from jobs.models import Job

from . import qc, quality
from .views_bench import _rerun_url

CITATION = ("Aparicio-Puerta E, Gómez-Martín C, Giannoukakos S, et al. mirnaQC: a webserver for comparative quality "
            "control of miRNA-seq data. Nucleic Acids Research 2020; 48(W1): W262–W267. doi:10.1093/nar/gkaa452")
DOWNLOADS = {
    "values.tsv": "Feature values of the samples",
    "percentiles.tsv": "Percentiles in the comparison set",
    "mirnaqc_mqc.tsv": "MultiQC custom content (general statistics)",
    "background.tsv": "The comparison set (background samples)",
}


def _job(slug: str) -> Job:
    return get_object_or_404(Job, slug=slug, app="srnatoolbox", tool="srnabench", status=Job.DONE)


@require_http_methods(["GET", "POST"])
def quality_view(request, slug):
    """The tab content (loaded by HTMX). POST changes the sample type or comparison set, kept for the job."""
    job = _job(slug)
    choice = None
    if request.method == "POST":
        old = quality.load_choice(job)
        stype = request.POST.get("type", "")[:200]
        choice = {"type": stype, "set": "" if stype != old.get("type", "") else request.POST.get("set", "")[:50]}
    q = quality.assess(job, choice)
    if choice is not None and "rows" in q:
        quality.save_choice(job, q["choice"])
    context = {"job": job, "q": q, "d": quality.display(q), "citation": CITATION, "downloads": DOWNLOADS, "rerun_url": _rerun_url(job),
               "min_set": quality.MIN_SET, "type_label": quality.type_label(q.get("choice", {}).get("type", ""))}
    if "background" in q:
        bg = q["background"]
        context.update(n_failed_bg=bg.n_failed, n_all_bg=bg.n_all, bg_date=q["table"].date,
                       plot=quality.plot_data(q, job, lambda name: reverse("srnatoolbox:job_sample",
                                                                           args=[job.slug, name])))
    return render(request, "srnatoolbox/_quality.html", context)


def _keys() -> list[str]:
    return [f.key for f in qc.FEATURES] + [qc.INTEGRITY.key]


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v).replace("\t", " ").replace("\n", " ")


def _header(q: dict) -> list[str]:
    s, bg = q["set"], q["background"]
    filters = ", ".join(f"{k}={v}" for k, v in s.filters.items()) or "none"
    return [f"# mirnaQC quality features, sRNAtoolbox job {q['job_slug']}",
            f"# Method: {CITATION}",
            f"# Background: miSRA samples of {q['table'].date}; comparison set: {s.label} ({filters})",
            f"# Set size: {bg.n} samples from {bg.n_studies} studies, after leaving out {bg.n_failed} failed samples "
            f"of {bg.n_all} (failed = {qc.FAILED_MIN} or more of {', '.join(qc.CORE)} in the worst {qc.WORST:.0f} %)",
            "# Percentiles: weighted by 1/sqrt(samples of the study); n/c = not comparable (job settings differ)"]


def _write(lines: list[str], header: list[str], rows: list[list]) -> str:
    buf = io.StringIO()
    for line in lines:
        buf.write(line + "\n")
    buf.write("\t".join(header) + "\n")
    for r in rows:
        buf.write("\t".join(_cell(v) for v in r) + "\n")
    return buf.getvalue()


@require_GET
def quality_download(request, slug, kind):
    if kind not in DOWNLOADS:
        raise Http404
    job = _job(slug)
    q = quality.assess(job)
    if "rows" not in q:
        raise Http404(q.get("error", ""))
    q["job_slug"] = job.slug
    keys = _keys()
    if kind == "values.tsv":
        text = _write(_header(q), ["sample", *keys],
                      [[r["name"], *(r["assess"][k].value for k in keys)] for r in q["rows"]])
    elif kind == "percentiles.tsv":
        def pct(r, k):
            a = r["assess"][k]
            return "n/c" if k in r["not_comparable"] else (None if a.pct is None else round(a.pct, 1))
        text = _write(_header(q), ["sample", *keys, "worst_quarter_features", "failed"],
                      [[r["name"], *(pct(r, k) for k in keys), r["worst"], "yes" if r["failed"] else "no"]
                       for r in q["rows"]])
    elif kind == "mirnaqc_mqc.tsv":
        mq = ["# id: 'mirnaqc'", "# section_name: 'mirnaQC'",
              f"# description: 'Percentiles against {q['set'].label} (miSRA background {q['table'].date})'",
              "# plot_type: 'generalstats'"]
        cols = list(quality.KEY_COLUMNS)
        text = _write(mq, ["Sample", *(f"{k}_percentile" for k in cols), "worst_quarter_features"],
                      [[r["name"], *(None if k in r["not_comparable"] or r["assess"][k].pct is None
                                     else round(r["assess"][k].pct, 1) for k in cols), r["worst"]]
                       for r in q["rows"]])
    else:
        t, bg = q["table"], q["background"]
        rows = t.rows(t.select(q["set"].filters))
        out = []
        for r, left in zip(rows, bg.left_out):
            r[qc.INTEGRITY.key] = bg.integrity(r)
            out.append([*(r.get(k) for k in qc.BACKGROUND_META), *(r.get(k) for k in keys),
                        "yes" if left else "no"])
        text = _write(_header(q), [*qc.BACKGROUND_META, *keys, "left_out"], out)
    response = HttpResponse(text, content_type="text/tab-separated-values; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{job.slug}_{kind}"'
    return response


@require_http_methods(["GET", "POST"])
def sample_quality_view(request, slug, name):
    """Quality section of a sample page (loaded by HTMX). POST sets the sample's own sample type ("job": none)."""
    job = _job(slug)
    if name not in {s["name"] for s in job.inputs.get("samples", [])}:
        raise Http404
    if request.method == "POST":
        stype = request.POST.get("type", "job")[:200]
        quality.save_sample_type(job, name, None if stype == "job" else stype)
    q = quality.assess_sample(job, name)
    context = {"job": job, "name": name, "q": q, "citation": CITATION,
               "job_type_label": quality.type_label(q.get("job_type", "")) or "not specified"}
    if "row" in q:
        r, bg = q["row"], q["background"]
        integ = r["assess"][qc.INTEGRITY.key]
        context.update(table=quality.sample_table(q), hints=quality.hints(q), bg_date=q["table"].date,
                       rated=sum(a.score is not None for k, a in r["assess"].items() if k not in r["not_comparable"]),
                       integrity=quality.fmt(qc.INTEGRITY.key, integ.value),
                       integrity_median=quality.fmt(qc.INTEGRITY.key, integ.median), n_failed_bg=bg.n_failed)
    return render(request, "srnatoolbox/_sample_quality.html", context)
