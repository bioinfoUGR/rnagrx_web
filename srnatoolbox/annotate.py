"""Sample annotation of a finished sRNAbench job ("Annotate now").

Where a job's annotation comes from:
- once it was edited on the job page (job.inputs["annotation_source"] == "job"): the job's own copy in
  job.inputs ("columns" and each sample's "annotations");
- else the dataset's current sample sheet, if the dataset still exists (annotating the dataset after
  profiling is fine);
- else the snapshot taken when the job was submitted.

Saving on the job page also writes back to the dataset, without overwriting: new columns are added and
empty cells filled; values the dataset already has stay. The job's group means (summary.json) follow the
first column.
"""
from __future__ import annotations

import json

import pandas as pd

from jobs.datasets import clean_value
from jobs.models import Dataset, Job

from .summary import SUMMARY

MAX_COLUMNS = 50
JOB_SOURCE = "job"


class AnnotationError(ValueError):
    """A column name or value the job cannot store; the message is shown to the user."""


def dataset_of(job: Job) -> Dataset | None:
    return Dataset.objects.filter(slug=job.inputs.get("dataset", ""), deleted_at__isnull=True).first()


def effective(job: Job) -> tuple[list[str], dict[str, dict]]:
    """(columns, {sample name: {column: value}}) the job's pages and sRNAde use."""
    snapshot = {s["name"]: dict(s.get("annotations") or {}) for s in job.inputs.get("samples", [])}
    columns = list(job.inputs.get("columns", []))
    if job.inputs.get("annotation_source") != JOB_SOURCE:
        ds = dataset_of(job)
        if ds is not None:
            current = dict(ds.samples.values_list("name", "annotations"))
            return list(ds.columns), {n: dict(current.get(n, snapshot[n]) or {}) for n in snapshot}
    return columns, snapshot


def clean_columns(names: list[str]) -> list[str]:
    out: list[str] = []
    for raw in names:
        name = " ".join(str(raw or "").split())
        if not name:
            continue
        if len(name) > 64:
            raise AnnotationError("Column names need 1 to 64 characters.")
        if name.lower() in ("file", "name", "sample"):
            raise AnnotationError(f"“{name}” is reserved; choose another column name.")
        if name in out:
            raise AnnotationError(f"The column “{name}” appears twice.")
        out.append(name)
    if len(out) > MAX_COLUMNS:
        raise AnnotationError(f"At most {MAX_COLUMNS} annotation columns.")
    return out


def save(job: Job, columns: list[str], values: dict[str, dict]) -> dict:
    """Store the annotation on the job, write it back to the dataset without overwriting, regroup the summary.
    values: {sample name: {column: value}}; unknown samples and columns are ignored. Returns what the
    dataset received: {"columns_added": [...], "cells_filled": n, "kept": n, "dataset": bool}."""
    columns = clean_columns(columns)
    names = [s["name"] for s in job.inputs.get("samples", [])]
    table = {n: {c: clean_value((values.get(n) or {}).get(c, "")) for c in columns} for n in names}
    inputs = dict(job.inputs)
    inputs["columns"] = columns
    inputs["samples"] = [dict(s, annotations={c: v for c, v in table[s["name"]].items() if v})
                         for s in job.inputs.get("samples", [])]
    inputs["annotation_source"] = JOB_SOURCE
    job.inputs = inputs
    job.save(update_fields=["inputs"])
    report = write_back(job, columns, table)
    regroup(job)
    return report


def write_back(job: Job, columns: list[str], table: dict[str, dict]) -> dict:
    report = {"columns_added": [], "cells_filled": 0, "kept": 0, "dataset": False}
    ds = dataset_of(job)
    if ds is None:
        return report
    report["dataset"] = True
    ds_columns = list(ds.columns)
    for c in columns:
        if c not in ds_columns and len(ds_columns) < MAX_COLUMNS:
            ds_columns.append(c)
            report["columns_added"].append(c)
    if report["columns_added"]:
        ds.columns = ds_columns
        ds.save(update_fields=["columns"])
    for sample in ds.samples.filter(name__in=list(table)):
        ann = dict(sample.annotations or {})
        changed = False
        for c, v in table[sample.name].items():
            if not v or c not in ds_columns:
                continue
            if ann.get(c):
                report["kept"] += ann[c] != v
                continue
            ann[c] = v
            report["cells_filled"] += 1
            changed = True
        if changed:
            sample.annotations = ann
            sample.save(update_fields=["annotations"])
    return report


def regroup(job: Job) -> None:
    """Group column and group means of the job's summary from the job's annotation (first column)."""
    path = job.directory() / SUMMARY
    try:
        summary = json.loads(path.read_text())
    except (OSError, ValueError):
        return
    columns, ann = effective(job)
    group_col = columns[0] if columns else ""
    for s in summary.get("samples", []):
        s["group"] = str(ann.get(s["name"], {}).get(group_col, "")) if group_col else ""
    summary["group_column"] = group_col
    top = summary.get("top") or {}
    groups = sorted({s["group"] for s in summary.get("samples", []) if s["group"]}) if group_col else []
    top["groups"] = groups
    try:
        rpm = pd.read_csv(job.directory() / "mirna_RPM_total_adj.tsv", sep="\t", index_col=0)
    except (OSError, ValueError):
        rpm = None
    for row in top.get("rows", []):
        vals = []
        for g in groups:
            names = [s["name"] for s in summary["samples"] if s["group"] == g]
            names = [n for n in names if rpm is not None and n in rpm.columns]
            vals.append(round(float(rpm.loc[row["name"], names].mean()), 2)
                        if names and row["name"] in rpm.index else None)
        row["groups"] = vals
    summary["top"] = top
    path.write_text(json.dumps(summary))
