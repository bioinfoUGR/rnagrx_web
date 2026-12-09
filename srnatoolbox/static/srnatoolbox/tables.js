/* Sortable and filterable tables on all sRNAtoolbox pages (also tables drawn later by HTMX or scripts):
 * <table class="sortable"> with <th data-sort="text|num">; a cell's data-value, if present, is the sort key.
 * <input class="table-filter" data-table="<table id>"> hides rows without all typed words. */
(function () {
  "use strict";
  document.addEventListener("click", (e) => {
    const th = e.target.closest("table.sortable th[data-sort]");
    if (!th || e.target.closest("button, input, select, a, form")) return;  // controls inside a header
    const table = th.closest("table");
    const idx = [...th.parentElement.children].indexOf(th);
    const dir = th.dataset.dir === "asc" ? "desc" : "asc";
    table.querySelectorAll("th[data-sort]").forEach((h) => { delete h.dataset.dir; h.removeAttribute("aria-sort"); });
    th.dataset.dir = dir;
    th.setAttribute("aria-sort", dir === "asc" ? "ascending" : "descending");
    const num = th.dataset.sort === "num";
    const body = table.tBodies[0];
    const rows = [...body.rows];
    const key = (r) => {
      const cell = r.cells[idx];
      const field = cell && cell.querySelector("input:not([type=checkbox]), select");
      const v = cell ? (cell.dataset.value ?? (field ? field.value : cell.textContent.trim())) : "";
      return num ? Number(v) || 0 : v.toLowerCase();
    };
    rows.sort((a, b) => {
      const ka = key(a), kb = key(b);
      return (ka < kb ? -1 : ka > kb ? 1 : 0) * (dir === "asc" ? 1 : -1);
    });
    rows.forEach((r) => body.appendChild(r));
  });
  document.addEventListener("input", (e) => {
    const f = e.target.closest(".table-filter");
    if (!f) return;
    const terms = f.value.toLowerCase().split(/\s+/).filter(Boolean);
    for (const r of document.getElementById(f.dataset.table).tBodies[0].rows) {
      const text = r.textContent.toLowerCase();
      r.hidden = !terms.every((t) => text.includes(t));
    }
  });
})();
