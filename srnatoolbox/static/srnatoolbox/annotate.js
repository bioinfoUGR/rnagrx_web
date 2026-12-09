// "Annotate samples" page: add a column, paste a spreadsheet column into the grid.
(function () {
  "use strict";
  const table = document.getElementById("an-table");
  if (!table) return;
  const headRow = table.tHead.rows[0];
  const addBtn = document.getElementById("an-add");
  const select = document.getElementById("an-paste-col");
  const msg = document.getElementById("an-paste-msg");

  const colInputs = () => Array.from(headRow.querySelectorAll('input[name="col"]'));

  function fillSelect() {
    const keep = select.value;
    select.textContent = "";
    colInputs().forEach((inp, j) => {
      const o = document.createElement("option");
      o.value = String(j);
      o.textContent = inp.value.trim() || "(new column " + (j + 1) + ")";
      select.appendChild(o);
    });
    if (keep && Number(keep) < select.options.length) select.value = keep;
  }

  function addColumn() {
    const n = colInputs().length;
    if (n >= Number(addBtn.dataset.max || 50)) return;
    const th = document.createElement("th");
    th.scope = "col";
    th.innerHTML = '<input class="form-control form-control-sm" name="col" value="" maxlength="64" placeholder="New column" aria-label="New column name">';
    headRow.insertBefore(th, addBtn.closest("th"));
    Array.from(table.tBodies[0].rows).forEach((tr) => {
      const td = document.createElement("td");
      const inp = document.createElement("input");
      inp.className = "form-control form-control-sm";
      inp.name = "v" + tr.dataset.i;
      inp.setAttribute("aria-label", tr.cells[0].textContent.trim());
      td.appendChild(inp);
      tr.insertBefore(td, tr.lastElementChild);
    });
    fillSelect();
    th.querySelector("input").focus();
  }

  addBtn.addEventListener("click", addColumn);
  headRow.addEventListener("input", fillSelect);
  fillSelect();

  document.getElementById("an-paste-go").addEventListener("click", () => {
    const area = document.getElementById("an-paste");
    const lines = area.value.replace(/\r/g, "").split("\n");
    while (lines.length && lines[lines.length - 1] === "") lines.pop();
    const j = Number(select.value);
    const rows = Array.from(table.tBodies[0].rows);
    if (!lines.length) { msg.textContent = "Nothing to paste."; return; }
    rows.forEach((tr, k) => {
      if (k < lines.length) tr.querySelectorAll('input[name^="v"]')[j].value = lines[k].split("\t")[0].trim();
    });
    msg.textContent = lines.length === rows.length
      ? "Filled " + rows.length + " cells."
      : "Pasted " + lines.length + " values for " + rows.length + " samples; check the table.";
  });
})();
