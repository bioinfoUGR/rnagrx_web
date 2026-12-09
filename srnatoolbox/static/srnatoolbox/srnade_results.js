/* sRNAde job page: comparison and method choice, tiles, volcano plot, heatmap and table from #de-data.
 * Runs again after HTMX swaps the finished job in. */
(function () {
  "use strict";
  const FONT = {family: "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif", size: 12, color: "#3b444d"};
  const CONFIG = {displaylogo: false, responsive: true,
    modeBarButtonsToRemove: ["select2d", "lasso2d", "autoScale2d", "toggleSpikelines"]};
  // diverging pair: blue (down) <-> red (up), neutral grey for not significant
  const UP = "#e34948", DOWN = "#2a78d6", NS = "#b9bdc4";
  const GROUP_COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"];
  const LIB = {mirna: "microRNAs", trna: "tRNAs", libs: "other RNA classes"};
  const COUNT = {rcadj: "multi-mappers shared", rcsa: "multi-mappers to the top reference"};

  const fmt = (v, d) => (v === null || v === undefined ? "–" : Number(v).toLocaleString(undefined, {maximumFractionDigits: d}));
  const fmtP = (v) => (v === null || v === undefined ? "–" : v === 0 ? "0" : v < 0.001 ? Number(v).toExponential(1) : Number(v).toPrecision(2));
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));

  function layout(extra) {
    return Object.assign({font: FONT, paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      margin: {l: 55, r: 10, t: 10, b: 45}, hoverlabel: {bgcolor: "#ffffff", bordercolor: "#c9ced4", font: FONT}}, extra);
  }

  function init() {
    const node = document.getElementById("de-data");
    const select = document.getElementById("de-comparison");
    if (!node || !select || select.dataset.ready) return;
    select.dataset.ready = "1";
    const de = JSON.parse(node.textContent);
    const byId = Object.fromEntries(de.analyses.map((a) => [a.id, a]));
    const groups = [...new Set(de.samples.map((s) => s.group))].sort();
    const methodSel = document.getElementById("de-method");
    const multiRef = new Set(de.comparisons.map((c) => c.library + c.reference + c.strand)).size > 1;
    const multiCount = new Set(de.comparisons.map((c) => c.count_type)).size > 1;

    // significant references of a comparison: the most any tested method finds (-1: no test possible)
    function tested(c) { return c.analyses.map((id) => byId[id]).filter((a) => a && a.stats); }
    function significant(c) {
      const t = tested(c);
      return t.length ? Math.max(...t.map((a) => a.up + a.down)) : -1;
    }
    function significantText(c) {
      const t = tested(c);
      if (!t.length) return "no test";
      if (t.length === 1) return `${t[0].up + t[0].down} significant`;
      const best = t.reduce((x, y) => (y.up + y.down > x.up + x.down ? y : x));
      if (!(best.up + best.down)) return "none significant";
      return `${c.consensus_up.length + c.consensus_down.length} with all methods, up to ${best.up + best.down} (${best.method})`;
    }

    de.comparisons.forEach((c, i) => {
      const extra = [LIB[c.library] || c.library];
      if (multiRef) extra.push(c.reference_label + (c.strand ? ` (${c.strand})` : ""));
      if (multiCount) extra.push(COUNT[c.count_type] || c.count_type);
      select.add(new Option(`${c.a} vs ${c.b} · ${extra.join(" · ")} · ${significantText(c)}`, String(i)));
    });
    // open the first comparison with significant results, and say how many comparisons have any
    const withHits = de.comparisons.filter((c) => significant(c) > 0).length;
    const first = de.comparisons.findIndex((c) => significant(c) > 0);
    if (first > 0) select.value = String(first);
    const hits = document.getElementById("de-hits");
    if (hits && de.comparisons.length > 1) {
      hits.textContent = withHits ? `${withHits} of ${de.comparisons.length} comparisons have significant results; the number is in the list.`
        : `None of the ${de.comparisons.length} comparisons has significant results.`;
      hits.hidden = false;
    }

    function comparison() { return de.comparisons[Number(select.value)]; }

    function fillMethods() {
      const c = comparison();
      const keep = methodSel.value;
      methodSel.innerHTML = "";
      c.analyses.forEach((id) => methodSel.add(new Option(byId[id].method, id)));
      const same = c.analyses.find((id) => byId[id].method === (byId[keep] || {}).method);
      if (same) methodSel.value = same;
    }

    function tiles(c) {
      const el = document.getElementById("de-tiles");
      const parts = c.analyses.map((id) => {
        const a = byId[id];
        return `<div><strong>${a.stats ? `${a.up} ↑ ${a.down} ↓` : "–"}</strong><span>${esc(a.method)}: significant of ${a.tested.toLocaleString()} tested</span></div>`;
      });
      if (c.analyses.length > 1 && c.analyses.some((id) => byId[id].stats)) {
        parts.unshift(`<div><strong>${c.consensus_up.length} ↑ ${c.consensus_down.length} ↓</strong><span>significant with all ${c.analyses.length} methods (consensus)</span></div>`);
      }
      el.innerHTML = parts.join("");
    }

    function volcano(a) {
      const el = document.getElementById("chart-volcano");
      const v = a.volcano;
      const lfcMin = de.log2fc;
      const cls = v.s.map((s) => (s > 0 ? "up" : s < 0 ? "down" : "ns"));
      const trace = (k, name, color) => {
        const idx = cls.map((c, i) => (c === k ? i : -1)).filter((i) => i >= 0);
        return {type: "scattergl", mode: "markers", name, x: idx.map((i) => v.x[i]), y: idx.map((i) => v.y[i]),
          text: idx.map((i) => v.g[i]), marker: {size: k === "ns" ? 6 : 8, color, line: {color: "#ffffff", width: k === "ns" ? 0 : 1}},
          hovertemplate: "%{text}<br>log2 FC %{x:.2f}<br>−log10 p %{y:.2f}<extra></extra>"};
      };
      const traces = [trace("ns", "not significant", NS), trace("up", `higher in ${a.a}`, UP), trace("down", `higher in ${a.b}`, DOWN)];
      const shapes = a.stats ? [
        {type: "line", xref: "x", yref: "paper", x0: lfcMin, x1: lfcMin, y0: 0, y1: 1, line: {color: "#9aa1aa", width: 1, dash: "dot"}},
        {type: "line", xref: "x", yref: "paper", x0: -lfcMin, x1: -lfcMin, y0: 0, y1: 1, line: {color: "#9aa1aa", width: 1, dash: "dot"}},
      ] : [];
      Plotly.react(el, traces, layout({height: 380, shapes,
        xaxis: {title: {text: `log2 fold change (${a.a} / ${a.b})`}, zeroline: true, zerolinecolor: "#d5d9de", gridcolor: "#eef0f3"},
        yaxis: {title: {text: "−log10 p-value"}, rangemode: "tozero", gridcolor: "#eef0f3"},
        legend: {orientation: "h", y: -0.2, font: {size: 11}}}), CONFIG);
      document.getElementById("volcano-note").textContent = a.stats
        ? `${a.method}: log2 fold change against −log10 p-value; significant ones coloured. Hover for the name.`
        : `${a.method}: fold changes only (no p-values).`;
    }

    function customLink(c) {
      // the "Heatmap and PCA" page of the sRNAbench job, with this comparison's significant microRNAs as rows
      const link = document.getElementById("heatmap-custom");
      if (!link) return;
      const withStats = c.analyses.filter((id) => byId[id].stats);
      const which = withStats.length > 1 ? "consensus" : (withStats.length ? byId[withStats[0]].method : "");
      link.hidden = c.library !== "mirna" || !which;
      const p = new URLSearchParams({view: "heatmap", rows: "de", de: `${link.dataset.job}:${Number(select.value)}:${which}`, from: link.dataset.job});
      de.samples.forEach((s) => p.append("s", s.name));
      link.href = `${link.dataset.base}?${p}`;
    }

    function heatmap(c) {
      customLink(c);
      const el = document.getElementById("chart-heatmap");
      const note = document.getElementById("heatmap-note");
      const h = c.heatmap;
      if (!h) {
        Plotly.purge(el);
        el.innerHTML = '<p class="small text-secondary">Not enough references or samples for a heatmap.</p>';
        return;
      }
      // clear only a "no heatmap" message: clearing a drawn chart breaks the next Plotly.react
      if (!el.data) el.innerHTML = "";
      const used = c.consensus_up.length + c.consensus_down.length ? "consensus references" : "top references of " + byId[c.analyses[0]].method;
      note.textContent = `${h.genes.length} ${used}, sorted by fold change; z-score of log2 CPM per row. Coloured bar: group.`;
      const colorOf = (g) => GROUP_COLORS[groups.indexOf(g)] || "#8a8f98";
      const longest = Math.max(...h.genes.map((g) => g.length));
      Plotly.react(el, [
        {type: "heatmap", z: h.z, x: h.samples, y: h.genes, zmin: -3, zmax: 3, xaxis: "x", yaxis: "y",
          colorscale: [[0, DOWN], [0.5, "#f0efec"], [1, UP]], colorbar: {title: {text: "z"}, thickness: 10, len: 0.8},
          hovertemplate: "%{y}<br>%{x}<br>z %{z:.2f}<extra></extra>"},
        {type: "scatter", mode: "markers", x: h.samples, y: h.samples.map(() => 0), xaxis: "x", yaxis: "y2", showlegend: false,
          marker: {symbol: "square", size: 10, color: h.groups.map(colorOf)}, text: h.groups,
          hovertemplate: "%{x}: %{text}<extra></extra>"},
      ], layout({height: Math.max(380, 80 + 14 * h.genes.length),
        margin: {l: Math.min(220, 12 + 6.5 * longest), r: 10, t: 24, b: 90},
        xaxis: {tickangle: -45, automargin: true}, yaxis: {domain: [0, 0.94], autorange: "reversed", tickfont: {size: 10}},
        yaxis2: {domain: [0.955, 1], visible: false, range: [-0.5, 0.5]}}), CONFIG);
      el.style.height = Math.max(380, 80 + 14 * h.genes.length) + "px";
    }

    // what the "Mean" columns hold (srnatoolbox_py lib/de/rscripts): group means of the method's normalised values
    const MEANS = {
      DESeq2: "the mean of DESeq2-normalised counts (counts divided by DESeq2's size factor, median-of-ratios method; read-count scale)",
      edgeR: "the mean CPM (counts per million) with TMM-normalised library sizes, as edgeR uses them",
      limma: "the mean CPM (counts per million) with TMM-normalised library sizes (limma-voom starts from the same counts)",
    };
    function meanText(a) {
      const counts = {rcadj: "read counts with multi-mapping reads shared out", rcsa: "read counts with multi-mapping reads given to the top reference"}[a.count_type] || "read counts";
      return `Mean columns: ${MEANS[a.method] || "the mean of the normalised values the method used"}, per group, computed from the ${counts} that passed the expression filter.`;
    }

    function table(a) {
      const body = document.querySelector("#de-table tbody");
      const ma = document.getElementById("th-mean-a"), mb = document.getElementById("th-mean-b");
      ma.textContent = `Mean ${a.mean_cols[0] || a.a}`;
      mb.textContent = `Mean ${a.mean_cols[1] || a.b}`;
      ma.title = mb.title = meanText(a);
      body.innerHTML = a.rows.map((r) => {
        const sig = a.stats && r[5] !== null && r[5] < de.fdr && Math.abs(r[3] || 0) >= de.log2fc;
        const dir = sig ? (r[3] > 0 ? "up" : "down") : "";
        return `<tr${sig ? ` class="row-sig row-${dir}"` : ""}><td data-value="${esc(r[0])}">${sig ? `<span class="sig-mark" aria-label="significant, ${dir}">${r[3] > 0 ? "↑" : "↓"}</span> ` : ""}${esc(r[0])}</td>` +
          `<td class="num" data-value="${r[1] ?? ""}">${fmt(r[1], 1)}</td><td class="num" data-value="${r[2] ?? ""}">${fmt(r[2], 1)}</td>` +
          `<td class="num" data-value="${r[3] ?? ""}">${fmt(r[3], 2)}</td><td class="num" data-value="${r[4] ?? ""}">${fmtP(r[4])}</td>` +
          `<td class="num" data-value="${r[5] ?? ""}">${fmtP(r[5])}</td></tr>`;
      }).join("");
      document.getElementById("table-note").textContent = `${a.method}, sorted by FDR; ` +
        (a.rows.length < a.tested ? `the first ${a.rows.length} of ${a.tested.toLocaleString()} references (the full table is a download).` : `${a.tested.toLocaleString()} references.`) +
        " " + meanText(a);
      const dl = document.getElementById("de-download");
      dl.href = dl.dataset.base.replace(/__$/, a.file.replace(/^de\//, "").split("/").map(encodeURIComponent).join("/"));
      const filter = document.querySelector("#tab-de .table-filter");
      if (filter) filter.value = "";
    }

    function show() {
      const c = comparison();
      const a = byId[methodSel.value] || byId[c.analyses[0]];
      document.getElementById("de-nostats").hidden = a.stats;
      tiles(c);
      volcano(a);
      table(a);
      heatmap(c);
    }

    // ---- summary across comparisons (the Summary tab, jobs with more than one comparison)
    const sumTable = document.getElementById("sum-table");
    if (sumTable) {
      const flaggedNode = document.getElementById("de-flagged");
      const flagged = new Set(JSON.parse(flaggedNode ? flaggedNode.textContent : "[]").map((g) => g.group));
      const skipBox = document.getElementById("sum-skip-flagged");
      const methods = [...new Set(de.analyses.filter((a) => a.stats).map((a) => a.method))];
      const choices = (methods.length > 1 ? [["consensus", "all methods"]] : []).concat(methods.map((m) => [m, m]));
      let by = choices.length ? choices[0][0] : "";
      const byWrap = document.getElementById("sum-by");
      byWrap.innerHTML = choices.map(([k, l], i) => `<input type="radio" class="btn-check" name="sum-by" id="sum-by-${i}" value="${esc(k)}"${i === 0 ? " checked" : ""}>` +
        `<label class="btn btn-sm btn-outline-primary" for="sum-by-${i}">${esc(l)}</label>`).join("");
      const label = (c) => `${c.a} vs ${c.b}` + (multiRef ? ` · ${LIB[c.library] || c.library}` : "");
      let lines = [];

      // [name, log2 FC, FDR] of the significant references of one analysis
      function sigRows(a) {
        const rows = new Map(a.rows.map((r) => [r[0], r]));
        const names = a.significant || a.rows.filter((r) => r[5] !== null && r[5] < de.fdr && Math.abs(r[3] || 0) >= de.log2fc).map((r) => r[0]);
        return names.map((n) => { const r = rows.get(n); return [n, r ? r[3] : null, r ? r[5] : null]; });
      }

      function summarise() {
        const skip = skipBox && skipBox.checked ? flagged : new Set();
        const hits = new Map();
        let used = 0, withHits = 0, noTest = 0;
        de.comparisons.forEach((c, ci) => {
          if (skip.has(c.a) || skip.has(c.b)) return;
          used++;
          const tested = c.analyses.map((id) => byId[id]).filter((a) => a && a.stats);
          if (!tested.length) { noTest++; return; }
          let found = [];
          if (by === "consensus") {
            // significant with every method; FDR = the highest of the methods, log2 FC = their mean
            const per = tested.map((a) => new Map(sigRows(a).map((x) => [x[0], x])));
            found = [...per[0].keys()].filter((n) => per.every((m) => m.has(n))).map((n) => {
              const vals = per.map((m) => m.get(n));
              const lfcs = vals.map((v) => v[1]).filter((v) => v !== null);
              const fdrs = vals.map((v) => v[2]).filter((v) => v !== null);
              return [n, lfcs.length ? lfcs.reduce((x, y) => x + y, 0) / lfcs.length : null, fdrs.length ? Math.max(...fdrs) : null];
            });
          } else {
            const a = tested.find((x) => x.method === by);
            if (a) found = sigRows(a);
          }
          if (found.length) withHits++;
          found.forEach(([n, lfc, fdr]) => { if (!hits.has(n)) hits.set(n, []); hits.get(n).push({c, ci, lfc, fdr}); });
        });
        const pick = (list, key, better) => list.filter((h) => h[key] !== null).reduce((x, h) => (x === null || better(h[key], x[key]) ? h : x), null);
        lines = [...hits.entries()].map(([name, list]) => ({name, list,
          minFdr: pick(list, "fdr", (a, b) => a < b), maxLfc: pick(list, "lfc", (a, b) => a > b), minLfc: pick(list, "lfc", (a, b) => a < b)}))
          .sort((x, y) => y.list.length - x.list.length || ((x.minFdr ? x.minFdr.fdr : 1) - (y.minFdr ? y.minFdr.fdr : 1)));
        const cell = (h, key, f) => (h ? `<td class="num" data-value="${h[key]}">${f(h[key])}<span class="d-block small text-secondary">${esc(label(h.c))}</span></td>` : '<td class="num" data-value="">–</td>');
        sumTable.tBodies[0].innerHTML = lines.map((l) => `<tr><td>${esc(l.name)}</td><td class="num" data-value="${l.list.length}">${l.list.length}</td><td>` +
          l.list.map((h) => `<button type="button" class="btn btn-sm btn-outline-secondary py-0 px-2 me-1 mb-1 de-chip" data-ci="${h.ci}">${esc(label(h.c))} ${h.lfc > 0 ? "↑" : h.lfc < 0 ? "↓" : ""}</button>`).join("") +
          `</td>${cell(l.minFdr, "fdr", fmtP)}${cell(l.maxLfc, "lfc", (v) => fmt(v, 2))}${cell(l.minLfc, "lfc", (v) => fmt(v, 2))}</tr>`).join("") ||
          '<tr><td colspan="6" class="text-secondary">No reference is significant in any of these comparisons.</td></tr>';
        document.getElementById("sum-tiles").innerHTML =
          `<div><strong>${lines.length.toLocaleString()}</strong><span>references significant in at least one comparison</span></div>` +
          `<div><strong>${withHits} of ${used}</strong><span>comparisons with significant references</span></div>` +
          (noTest ? `<div><strong>${noTest}</strong><span>comparisons without a test (a group with one sample)</span></div>` : "");
        document.getElementById("sum-note").textContent = `Significant: FDR < ${de.fdr} and |log2 fold change| ≥ ${de.log2fc}` +
          (by === "consensus" ? ", with every method; FDR is then the highest and log2 FC the mean of the methods' values" : ` with ${by}`) +
          ". “In”: the number of comparisons where it is significant. Lowest FDR, largest and smallest log2 FC are taken over those comparisons. Click a comparison to open it." +
          (skip.size ? ` Left out: comparisons with ${[...skip].join(", ")}.` : "");
      }

      byWrap.addEventListener("change", (e) => { by = e.target.value; summarise(); });
      if (skipBox) skipBox.addEventListener("change", summarise);
      sumTable.addEventListener("click", (e) => {
        const chip = e.target.closest(".de-chip");
        if (!chip) return;
        select.value = chip.dataset.ci;
        select.dispatchEvent(new Event("change"));
        const tab = document.getElementById("tab-de-button");
        if (tab && window.bootstrap) window.bootstrap.Tab.getOrCreateInstance(tab).show();
      });
      document.getElementById("sum-download").addEventListener("click", () => {
        const head = ["name", "significant_in", "comparisons", "lowest_fdr", "lowest_fdr_in", "largest_log2fc", "largest_log2fc_in", "smallest_log2fc", "smallest_log2fc_in"];
        const v = (h, key) => (h ? [h[key], label(h.c)] : ["", ""]);
        const text = [head.join("\t")].concat(lines.map((l) => [l.name, l.list.length, l.list.map((h) => label(h.c) + (h.lfc > 0 ? " up" : " down")).join("; "),
          ...v(l.minFdr, "fdr"), ...v(l.maxLfc, "lfc"), ...v(l.minLfc, "lfc")].join("\t"))).join("\n") + "\n";
        const a = document.createElement("a");
        a.href = URL.createObjectURL(new Blob([text], {type: "text/tab-separated-values"}));
        a.download = `${document.getElementById("de-job") ? JSON.parse(document.getElementById("de-job").textContent) : "srnade"}_summary_${by}.tsv`;
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
      });
      summarise();
    }

    select.addEventListener("change", () => { fillMethods(); show(); });
    methodSel.addEventListener("change", show);
    fillMethods();
    show();
  }

  document.addEventListener("shown.bs.tab", () => {
    ["chart-volcano", "chart-heatmap"].forEach((id) => {
      const el = document.getElementById(id);
      if (el && el.data) Plotly.Plots.resize(el);
    });
  });
  document.body.addEventListener("htmx:afterSwap", init);
  init();
})();
