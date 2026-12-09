/* "Heatmap and PCA" page: one form for all three views. Changes to fields with a name are sent to the data
 * endpoint (POST, the list of names can be long) and the answer is drawn with Plotly; fields marked data-client
 * (axes, colours, shapes, labels, cell values) only redraw. The settings are kept in the page's address. */
(function () {
  "use strict";
  const FONT = {family: "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif", size: 12, color: "#3b444d"};
  const CONFIG = {displaylogo: false, responsive: true,
    modeBarButtonsToRemove: ["select2d", "lasso2d", "autoScale2d", "toggleSpikelines"]};
  const PALETTE = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"];
  const OTHER = "#8a8f98", EMPTY = "#dfe3e8", LINE = "#6b7480";
  const DIVERGING = [[0, "#2a78d6"], [0.5, "#f0efec"], [1, "#e34948"]];
  const SEQUENTIAL = [[0, "#f3f6fa"], [0.5, "#7fb0dc"], [1, "#0f3f66"]];
  const SYMBOLS = ["circle", "triangle-up", "square", "diamond", "x", "cross", "star", "hexagon", "pentagon", "triangle-down"];
  const URL_MAX = 6000;

  const cfgNode = document.getElementById("explore-config");
  const form = document.getElementById("explore-form");
  if (!cfgNode || !form) return;
  const cfg = JSON.parse(cfgNode.textContent);
  const $ = (id) => document.getElementById(id);
  const chart = $("ex-chart");
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const csrf = (JSON.parse(document.body.getAttribute("hx-headers") || "{}"))["X-CSRFToken"] || "";
  let current = null, seq = 0, timer = null;

  // colours of the annotation values: fixed per value over all samples of the job, so a selection never repaints
  const colours = {};
  let offset = 0;
  cfg.columns.forEach((c) => {
    const vals = [...new Set(cfg.samples.map((s) => String(s.annotations[c] ?? "")).filter(Boolean))].sort();
    colours[c] = {"": EMPTY};
    vals.forEach((v, i) => { colours[c][v] = i < PALETTE.length ? PALETTE[(i + offset) % PALETTE.length] : OTHER; });
    offset += vals.length;
  });
  const colourOf = (col, v) => (colours[col] || {})[v] || OTHER;
  const annotation = (name, col) => String((cfg.samples.find((s) => s.name === name) || {annotations: {}}).annotations[col] ?? "");

  function layout(extra) {
    return Object.assign({font: FONT, paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      margin: {l: 55, r: 10, t: 10, b: 45}, hoverlabel: {bgcolor: "#ffffff", bordercolor: "#c9ced4", font: FONT}, showlegend: false}, extra);
  }
  function view() { return form.elements.view.value; }
  function checked(name) { const el = form.elements[name]; return !!(el && el.checked); }
  function value(name) { const el = form.elements[name]; return el ? el.value : ""; }

  // ---------------------------------------------------------------- form state

  function sampleBoxes() { return [...form.querySelectorAll('input[name="s"]')]; }

  function params(forUrl) {
    const p = new URLSearchParams();
    for (const [k, v] of new FormData(form)) {
      if (k === "csrfmiddlewaretoken" && forUrl) continue;
      p.append(k, v);
    }
    if (sampleBoxes().every((b) => b.checked)) p.delete("s");
    return p;
  }

  function sync() {
    const v = view();
    document.querySelectorAll("[data-for]").forEach((el) => { el.hidden = !el.dataset.for.split(" ").includes(v); });
    document.querySelectorAll("[role=tab][data-view]").forEach((b) => {
      b.classList.toggle("active", b.dataset.view === v);
      b.setAttribute("aria-selected", b.dataset.view === v ? "true" : "false");
    });
    // sRNAde results fit only the table with the same rows
    const tableOpt = form.elements.table.selectedOptions[0];
    const group = tableOpt ? tableOpt.dataset.group : "mirna";
    const deSel = form.elements.de;
    let deCount = 0;
    if (deSel) {
      [...deSel.options].forEach((o) => { const fits = o.dataset.group === group; o.hidden = !fits; o.disabled = !fits; if (fits) deCount++; });
      if (deSel.selectedOptions[0] && deSel.selectedOptions[0].disabled) {
        const firstFit = [...deSel.options].find((o) => !o.disabled);
        deSel.value = firstFit ? firstFit.value : "";
      }
    }
    $("ex-de-none").hidden = deCount > 0;
    const rows = value("rows");
    document.querySelectorAll("[data-rows]").forEach((el) => { el.hidden = el.dataset.rows !== rows; });
    document.querySelectorAll("[data-method]").forEach((el) => { el.hidden = el.dataset.method !== value("method"); });
    form.elements.color_scale.disabled = value("values") !== "rpm";
    const order = form.elements.order_by;
    if (order) order.disabled = v === "corr" ? checked("corr_cluster") : checked("cluster_cols");
    // Ward needs Euclidean distance
    form.querySelectorAll("select[data-ward]").forEach((dist) => {
      const link = $(dist.dataset.ward);
      const ward = link.querySelector('option[value="ward"]');
      ward.disabled = dist.value !== "euclidean";
      if (ward.disabled && link.value === "ward") link.value = "average";
    });
    const boxes = sampleBoxes(), n = boxes.filter((b) => b.checked).length;
    $("ex-samples-count").textContent = n === boxes.length ? `All ${n} samples` : `${n} of ${boxes.length} samples`;
  }

  function saveUrl() {
    let p = params(true);
    if (p.toString().length > URL_MAX) p.delete("names");
    try { history.replaceState(null, "", "?" + p.toString()); } catch (e) { /* not allowed for this page's address */ }
  }

  function restoreClient() {
    // fields the server does not see: take them from the address
    const q = new URLSearchParams(location.search);
    if (q.get("form") !== "1") return;
    form.querySelectorAll("[data-client]").forEach((el) => {
      if (el.type === "checkbox") el.checked = q.has(el.name);
      else if (q.has(el.name)) el.dataset.wanted = q.get(el.name);
    });
    const colour = form.elements.colour_by, shape = form.elements.shape_by;
    [colour, shape].forEach((el) => {
      if (el && el.dataset.wanted !== undefined && [...el.options].some((o) => o.value === el.dataset.wanted)) el.value = el.dataset.wanted;
    });
  }

  // ---------------------------------------------------------------- loading

  function busy(on) { chart.classList.toggle("opacity-50", on); $("ex-title").setAttribute("aria-busy", on ? "true" : "false"); }

  function showError(msg) {
    const el = $("ex-error");
    el.textContent = msg;
    el.hidden = !msg;
    if (msg) { Plotly.purge(chart); chart.innerHTML = ""; $("ex-legend").innerHTML = ""; $("ex-method").textContent = ""; $("ex-title").textContent = "Nothing to show"; }
  }

  function refresh(now) {
    clearTimeout(timer);
    timer = setTimeout(load, now ? 0 : 300);
  }

  async function load() {
    sync();
    saveUrl();
    const my = ++seq;
    busy(true);
    try {
      const r = await fetch(cfg.data_url, {method: "POST", body: params(false), headers: {"X-CSRFToken": csrf, Accept: "application/json"}});
      const d = await r.json().catch(() => ({error: "The server sent no usable answer; try again."}));
      if (my !== seq) return;
      if (!r.ok || d.error) { showError(d.error || "The server could not draw this view."); return; }
      showError("");
      current = d;
      draw();
    } catch (e) {
      if (my === seq) showError("The server did not answer; try again.");
    } finally {
      if (my === seq) busy(false);
    }
  }

  function draw() {
    if (!current) return;
    if (current.view === "heatmap") drawHeatmap(current);
    else if (current.view === "pca") drawPca(current);
    else drawCorr(current);
  }

  // ---------------------------------------------------------------- shared pieces

  const pos = (n) => Array.from({length: n}, (_, i) => 5 + 10 * i);

  function treeTrace(tree, swap, xaxis, yaxis) {
    // scipy dendrogram coordinates: leaves at 5, 15, ...; one trace, segments separated by nulls
    const xs = [], ys = [];
    tree.icoord.forEach((ic, i) => {
      const dc = tree.dcoord[i];
      (swap ? dc : ic).forEach((v) => xs.push(v)); xs.push(null);
      (swap ? ic : dc).forEach((v) => ys.push(v)); ys.push(null);
    });
    return {type: "scatter", mode: "lines", x: xs, y: ys, xaxis, yaxis, hoverinfo: "skip", line: {color: LINE, width: 1.2}};
  }
  const treeMax = (tree) => Math.max(1e-9, ...tree.dcoord.map((d) => Math.max(...d)));

  function annotationTraces(annos, samples, xaxis, yaxis) {
    return annos.map((a, k) => {
      const cats = [...new Set(a.values)];
      const n = cats.length;
      const scale = [];
      cats.forEach((c, i) => { const col = colourOf(a.column, c); scale.push([i / n, col], [(i + 1) / n, col]); });
      return {type: "heatmap", x: pos(samples.length), y0: 5 + 10 * k, dy: 10, z: [a.values.map((v) => cats.indexOf(v) + 0.5)],
        zmin: 0, zmax: n, colorscale: scale, showscale: false, xgap: 1, xaxis, yaxis,
        text: [a.values.map((v, j) => `${samples[j]}<br>${a.column}: ${v || "–"}`)], hovertemplate: "%{text}<extra></extra>"};
    });
  }

  function annotationLegend(annos) {
    return annos.map((a) => {
      const cats = [...new Set(a.values)].sort();
      return `<div><span class="text-secondary">${esc(a.column)}</span>` + cats.map((c) =>
        `<span class="explore-chip"><span style="background:${colourOf(a.column, c)}"></span>${esc(c || "no value")}</span>`).join("") + "</div>";
    }).join("");
  }

  function colourBar(title, scale, ticks) {
    const grad = scale.map(([t, c]) => `${c} ${Math.round(t * 100)}%`).join(", ");
    return `<div><span class="text-secondary">${esc(title)}</span><span class="explore-scalebox">` +
      `<span class="explore-bar" style="background:linear-gradient(to right, ${grad})"></span>` +
      `<span class="explore-ticks">${ticks.map((t) => `<span>${esc(t)}</span>`).join("")}</span></span></div>`;
  }

  const num = (v, d) => (v === null || v === undefined ? "–" : Number(v).toLocaleString(undefined, {maximumFractionDigits: d}));

  // ---------------------------------------------------------------- heatmap

  function drawHeatmap(d) {
    const nr = d.rows.length, nc = d.samples.length;
    const cellH = nr <= 60 ? 16 : Math.max(3, Math.floor(1100 / nr));
    const rowLabels = cellH >= 9;
    const annos = d.annotations;
    const annoH = 14 * annos.length, gap = annos.length ? 6 : 0;
    const dendTop = d.col_tree ? 80 : 0, dendLeft = d.row_tree ? 100 : 0;
    const longestRow = rowLabels ? Math.max(...d.rows.map((r) => r.length)) : 0;
    const longestCol = Math.max(...d.samples.map((s) => s.length));
    const margin = {l: 8, r: rowLabels ? Math.min(260, 16 + 6.6 * longestRow) : 16, t: 8, b: Math.min(220, 24 + 6.4 * longestCol)};
    const heatH = nr * cellH, plotH = dendTop + annoH + gap + heatH;
    const minW = margin.l + margin.r + dendLeft + nc * 10;
    chart.style.minWidth = minW + "px";
    const plotW = Math.max(chart.parentElement.clientWidth, minW) - margin.l - margin.r;
    const xd = dendLeft / plotW;
    const fy = (px) => px / plotH;

    // colours
    let z = d.z, zmin, zmax, scale, title, ticks;
    if (d.values === "z") {
      zmin = -3; zmax = 3; scale = DIVERGING; title = `z-score per ${d.noun}`; ticks = ["−3", "0", "+3"];
    } else if (d.values === "log") {
      const all = z.flat().filter((v) => v !== null);
      zmin = Math.min(...all); zmax = Math.max(...all); scale = SEQUENTIAL; title = "log2(RPM + 1)";
      ticks = [num(zmin, 1), num((zmin + zmax) / 2, 1), num(zmax, 1)];
    } else {
      const max = Math.max(...z.flat().filter((v) => v !== null));
      scale = SEQUENTIAL;
      if (d.color_scale === "log") {
        z = z.map((r) => r.map((v) => (v === null ? null : Math.log10(v + 1))));
        zmin = 0; zmax = Math.log10(max + 1); title = "RPM, logarithmic colour scale";
        ticks = ["0", num(Math.pow(10, zmax / 2) - 1, 0), num(max, 0)];
      } else {
        zmin = 0; zmax = max; title = "RPM, linear colour scale"; ticks = ["0", num(max / 2, 0), num(max, 0)];
      }
    }
    const shown = {z: "z", log: "log2", rpm: "RPM"}[d.values];
    const text = d.rows.map((r, i) => d.samples.map((s, j) =>
      `<b>${esc(r)}</b><br>${esc(s)}<br>RPM ${num(d.rpm[i][j], 2)}` + (d.values !== "rpm" ? ` · ${shown} ${num(d.z[i][j], 2)}` : "")));

    const traces = [{type: "heatmap", x: pos(nc), y: pos(nr), z, zmin, zmax, colorscale: scale, showscale: false,
      xgap: nc <= 60 ? 1 : 0, ygap: cellH >= 8 ? 1 : 0, text, hovertemplate: "%{text}<extra></extra>", xaxis: "x", yaxis: "y"}];
    const lay = layout({height: plotH + margin.t + margin.b, margin,
      xaxis: {domain: [xd, 1], range: [0, 10 * nc], tickvals: pos(nc), ticktext: d.samples, tickangle: -90,
        showgrid: false, zeroline: false, ticks: "", fixedrange: false},
      yaxis: {domain: [0, fy(heatH)], range: [10 * nr, 0], side: "right", showgrid: false, zeroline: false, ticks: "",
        tickvals: rowLabels ? pos(nr) : [], ticktext: rowLabels ? d.rows : [], tickfont: {size: cellH >= 14 ? 11 : 9}}});
    if (d.row_tree) {
      traces.push(treeTrace(d.row_tree, true, "x2", "y"));
      lay.xaxis2 = {domain: [0, Math.max(0, xd - 0.004)], range: [treeMax(d.row_tree) * 1.02, 0], visible: false, fixedrange: true};
    }
    if (annos.length) {
      traces.push(...annotationTraces(annos, d.samples, "x", "y3"));
      lay.yaxis3 = {domain: [fy(heatH + gap), fy(heatH + gap + annoH)], range: [10 * annos.length, 0], side: "right",
        tickvals: annos.map((_, k) => 5 + 10 * k), ticktext: annos.map((a) => a.column), showgrid: false, zeroline: false,
        ticks: "", fixedrange: true, tickfont: {size: 11}};
    }
    if (d.col_tree) {
      traces.push(treeTrace(d.col_tree, false, "x", "y2"));
      lay.yaxis2 = {domain: [fy(plotH - dendTop + 4), 1], range: [0, treeMax(d.col_tree) * 1.02], visible: false, fixedrange: true};
    }
    chart.style.height = lay.height + "px";
    if (!chart.data) chart.innerHTML = "";
    Plotly.react(chart, traces, lay, CONFIG);

    $("ex-title").textContent = d.title;
    $("ex-note").textContent = d.note || "";
    $("ex-note").hidden = !d.note;
    $("ex-hint").textContent = "Hover a cell for its values" + (rowLabels ? "" : " (too many rows for names)");
    $("ex-legend").innerHTML = colourBar(title, scale, ticks) + annotationLegend(annos);
    $("ex-method").textContent = d.method;
  }

  // ---------------------------------------------------------------- PCA / MDS

  function fillAxes(d) {
    ["px", "py"].forEach((name, k) => {
      const sel = form.elements[name];
      const keep = sel.dataset.wanted || sel.value || String(k + 1);
      delete sel.dataset.wanted;
      sel.innerHTML = "";
      d.share.forEach((s, i) => sel.add(new Option(`${d.prefix}${i + 1} (${Math.round(100 * s)} %)`, String(i + 1))));
      sel.value = Number(keep) <= d.share.length ? keep : String(Math.min(k + 1, d.share.length));
    });
  }

  function drawPca(d) {
    fillAxes(d);
    const cx = Number(value("px")) - 1, cy = Number(value("py")) - 1;
    const colourCol = value("colour_by"), shapeCol = value("shape_by"), labels = checked("labels");
    const values = (col) => d.samples.map((n) => (col ? annotation(n, col) : ""));
    const cv = values(colourCol), sv = values(shapeCol);
    const shapeCats = [...new Set(sv)].sort();
    const groups = [...new Set(cv)].sort();
    const traces = groups.map((g) => {
      const idx = d.samples.map((_, i) => i).filter((i) => cv[i] === g);
      return {type: "scatter", mode: labels ? "markers+text" : "markers", name: g,
        x: idx.map((i) => d.coords[cx][i]), y: idx.map((i) => d.coords[cy][i]),
        text: idx.map((i) => d.samples[i]), textposition: "top center", textfont: {size: 11, color: "#3b444d"},
        customdata: idx.map((i) => [d.samples[i], cv[i] || "–", sv[i] || "–"]),
        marker: {size: 11, color: colourCol ? colourOf(colourCol, g) : PALETTE[0], line: {color: "#ffffff", width: 1.5},
          symbol: idx.map((i) => (shapeCol ? SYMBOLS[shapeCats.indexOf(sv[i])] || "circle" : "circle"))},
        hovertemplate: "<b>%{customdata[0]}</b>" + (colourCol ? `<br>${esc(colourCol)}: %{customdata[1]}` : "") +
          (shapeCol ? `<br>${esc(shapeCol)}: %{customdata[2]}` : "") +
          `<br>${d.prefix}${cx + 1} %{x:.2f}<br>${d.prefix}${cy + 1} %{y:.2f}<extra></extra>`};
    });
    const axis = (c) => ({title: {text: `${d.prefix}${c + 1} (${Math.round(100 * d.share[c])} %)`}, zeroline: true,
      zerolinecolor: "#d5d9de", gridcolor: "#eef0f3"});
    chart.style.minWidth = "";
    chart.style.height = "480px";
    if (!chart.data) chart.innerHTML = "";
    Plotly.react(chart, traces, layout({height: 480, hovermode: "closest", xaxis: axis(cx), yaxis: axis(cy)}), CONFIG);
    if (!chart.dataset.clicks) {
      chart.dataset.clicks = "1";
      chart.on("plotly_click", (ev) => {
        const p = ev.points && ev.points[0];
        if (p && p.customdata && current && current.view === "pca") location.href = cfg.sample_url.replace("__name__", encodeURIComponent(p.customdata[0]));
      });
    }

    $("ex-title").textContent = d.method_name === "pca" ? "Principal component analysis" : "Multidimensional scaling";
    $("ex-note").hidden = true;
    $("ex-hint").textContent = "Hover a point for its values; click it to open the sample's report";
    const legend = [];
    if (colourCol) legend.push(`<div><span class="text-secondary">Colour: ${esc(colourCol)}</span>` + groups.map((g) =>
      `<span class="explore-chip"><span style="background:${colourOf(colourCol, g)}"></span>${esc(g || "no value")}</span>`).join("") + "</div>");
    if (shapeCol) legend.push(`<div><span class="text-secondary">Shape: ${esc(shapeCol)}</span>` + shapeCats.map((c, i) =>
      `<span class="explore-chip">${esc(SHAPE_TEXT[SYMBOLS[i]] || "●")} ${esc(c || "no value")}</span>`).join("") + "</div>");
    $("ex-legend").innerHTML = legend.join("");
    $("ex-method").textContent = d.method;

    // scree
    $("ex-scree-title").textContent = d.method_name === "pca" ? "Variance explained" : "Eigenvalues";
    const scree = $("ex-scree");
    Plotly.react(scree, [{type: "bar", x: d.share.map((_, i) => `${d.prefix}${i + 1}`), y: d.share.map((s) => 100 * s),
      marker: {color: d.share.map((_, i) => (i === cx || i === cy ? "#1f5f8b" : "#b9d3e6"))},
      text: d.share.map((s) => `${Math.round(100 * s)} %`), textposition: "outside", cliponaxis: false,
      hovertemplate: "%{x}: %{y:.1f} %<extra></extra>"}],
    layout({height: 220, margin: {l: 40, r: 10, t: 16, b: 30}, yaxis: {ticksuffix: " %", gridcolor: "#eef0f3", rangemode: "tozero"}}),
    {displaylogo: false, responsive: true, displayModeBar: false});

    // loadings
    const box = $("ex-loadings");
    if (d.method_name !== "pca") {
      box.innerHTML = `<h2 class="h6 mb-1">Loadings</h2><p class="small text-secondary mb-0">MDS places samples from their distances only, so it has no loadings. Switch to PCA to see which ${esc(d.noun)}s drive the axes, or use the heatmap.</p>`;
      return;
    }
    const tables = [cx, cy].filter((c, i, a) => a.indexOf(c) === i).map((c) => {
      const rows = d.loadings[String(c + 1)] || [];
      const max = Math.max(1e-9, ...rows.map((r) => Math.abs(r[1])));
      return `<h3 class="h6 small fw-semibold mt-2 mb-1">${d.prefix}${c + 1}</h3><table class="table table-sm results-table mb-1"><tbody>` +
        rows.map((r) => `<tr><td>${esc(r[0])}</td><td class="num">${r[1] >= 0 ? "+" : "−"}${Math.abs(r[1]).toFixed(3)}</td>` +
          `<td style="width:90px"><span class="explore-load" style="width:${Math.max(2, Math.round(80 * Math.abs(r[1]) / max))}px;background:${r[1] >= 0 ? "#e34948" : "#2a78d6"}"></span></td></tr>`).join("") +
        "</tbody></table>";
    });
    box.innerHTML = `<h2 class="h6 mb-1">${esc(d.noun)}s behind the axes</h2><p class="small text-secondary mb-0">The largest loadings of the components on the axes.</p>` + tables.join("");
  }
  const SHAPE_TEXT = {"circle": "●", "triangle-up": "▲", "square": "■", "diamond": "◆", "x": "✕", "cross": "✚", "star": "★",
    "hexagon": "⬢", "pentagon": "⬟", "triangle-down": "▼"};

  // ---------------------------------------------------------------- correlation

  function drawCorr(d) {
    const n = d.samples.length;
    const cell = n <= 30 ? 34 : Math.max(5, Math.floor(900 / n));
    const annos = d.annotations;
    const annoH = 14 * annos.length, gap = annos.length ? 6 : 0;
    const dendTop = d.tree ? 70 : 0;
    const longest = Math.max(...d.samples.map((s) => s.length));
    const margin = {l: Math.min(200, 16 + 6.6 * longest), r: 16, t: 8, b: Math.min(200, 24 + 6.4 * longest)};
    const heat = n * cell, plotH = dendTop + annoH + gap + heat;
    const fy = (px) => px / plotH;
    const width = heat + margin.l + margin.r + 40;
    const off = d.r.flatMap((row, i) => row.filter((_, j) => j !== i));
    const lo = Math.floor(Math.min(...off) * 20) / 20;
    const values = checked("cell_values") && cell >= 26;
    const text = d.r.map((row, i) => row.map((v, j) => `${esc(d.samples[i])} × ${esc(d.samples[j])}<br>${d.symbol} = ${num(v, 3)}`));
    const traces = [{type: "heatmap", x: pos(n), y: pos(n), z: d.r, zmin: lo, zmax: 1, colorscale: SEQUENTIAL, showscale: false,
      xgap: 1, ygap: 1, text, hovertemplate: "%{text}<extra></extra>",
      texttemplate: values ? "%{z:.2f}" : "", textfont: {size: 10}}];
    const lay = layout({height: plotH + margin.t + margin.b, width, margin, autosize: false,
      xaxis: {domain: [0, 1], range: [0, 10 * n], tickvals: pos(n), ticktext: d.samples, tickangle: -90, showgrid: false, zeroline: false, ticks: ""},
      yaxis: {domain: [0, fy(heat)], range: [10 * n, 0], tickvals: pos(n), ticktext: d.samples, showgrid: false, zeroline: false, ticks: ""}});
    if (annos.length) {
      traces.push(...annotationTraces(annos, d.samples, "x", "y3"));
      lay.yaxis3 = {domain: [fy(heat + gap), fy(heat + gap + annoH)], range: [10 * annos.length, 0], side: "right",
        tickvals: annos.map((_, k) => 5 + 10 * k), ticktext: annos.map((a) => a.column), showgrid: false, zeroline: false, ticks: "", fixedrange: true};
      lay.margin.r = 16 + 7 * Math.max(...annos.map((a) => a.column.length));
      lay.width = heat + lay.margin.l + lay.margin.r + 10;
    }
    if (d.tree) {
      traces.push(treeTrace(d.tree, false, "x", "y2"));
      lay.yaxis2 = {domain: [fy(plotH - dendTop + 4), 1], range: [0, treeMax(d.tree) * 1.02], visible: false, fixedrange: true};
    }
    chart.style.minWidth = lay.width + "px";
    chart.style.height = lay.height + "px";
    if (!chart.data) chart.innerHTML = "";
    Plotly.react(chart, traces, lay, Object.assign({}, CONFIG, {responsive: false}));

    $("ex-title").textContent = d.title;
    $("ex-note").hidden = true;
    $("ex-hint").textContent = "Hover a cell for the pair";
    $("ex-legend").innerHTML = colourBar(`${d.symbol} (from the lowest value to 1)`, SEQUENTIAL, [num(lo, 2), num((lo + 1) / 2, 2), "1"]) + annotationLegend(annos);
    $("ex-method").textContent = d.method;
    $("ex-similar").innerHTML = d.similar.map((m) =>
      `<tr><td><a href="${esc(cfg.sample_url.replace("__name__", encodeURIComponent(m.name)))}">${esc(m.name)}</a>` +
      `${m.flag ? ' <span class="badge text-bg-warning">check</span>' : ""}</td><td>${esc(m.group || "–")}</td><td class="num" data-value="${m.r}">${m.r.toFixed(3)}</td></tr>`).join("") ||
      '<tr><td colspan="3" class="text-secondary">No group has two or more samples.</td></tr>';
    $("ex-similar-note").textContent = d.flagged ? `${d.flagged} sample${d.flagged > 1 ? "s" : ""} flagged; check ${d.flagged > 1 ? "them" : "it"} in the PCA and on ${d.flagged > 1 ? "their sample pages" : "its sample page"}.`
      : "No sample is far below its group.";
  }

  // ---------------------------------------------------------------- downloads

  document.querySelectorAll("[data-download]").forEach((b) => b.addEventListener("click", () => {
    if (!chart.data) return;
    const h = parseInt(chart.style.height, 10) || 480;
    Plotly.downloadImage(chart, {format: b.dataset.download, filename: `${location.pathname.split("/").filter(Boolean).slice(-2, -1)[0] || "plot"}_${view()}`,
      width: Math.max(chart.clientWidth, parseInt(chart.style.minWidth, 10) || 0), height: h, scale: b.dataset.download === "png" ? 2 : 1});
  }));

  $("ex-tsv").addEventListener("click", async (ev) => {
    ev.preventDefault();
    const p = params(false);
    p.set("format", "tsv");
    const r = await fetch(cfg.data_url, {method: "POST", body: p, headers: {"X-CSRFToken": csrf}});
    if (!r.ok) { showError("The numbers could not be prepared; try again."); return; }
    const url = URL.createObjectURL(await r.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = (r.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || "explore.tsv";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });

  // ---------------------------------------------------------------- events

  document.querySelectorAll("[role=tab][data-view]").forEach((b) => b.addEventListener("click", () => {
    if (form.elements.view.value === b.dataset.view) return;
    form.elements.view.value = b.dataset.view;
    Plotly.purge(chart);
    chart.innerHTML = "";
    current = null;
    refresh(true);
  }));

  form.addEventListener("change", (ev) => {
    const el = ev.target;
    if (el.name === "names") return; // applied with its button
    if (el.hasAttribute("data-client")) { sync(); saveUrl(); draw(); return; }
    refresh(el.type === "checkbox" && el.name === "s" ? false : true);
  });
  form.addEventListener("submit", (ev) => { ev.preventDefault(); refresh(true); });
  form.querySelector("[data-apply]").addEventListener("click", () => refresh(true));
  form.querySelectorAll("[data-samples]").forEach((b) => b.addEventListener("click", () => {
    const on = b.dataset.samples === "all";
    sampleBoxes().forEach((x) => { if (!x.closest("[data-sample-row]").hidden) x.checked = on; });
    refresh(false);
  }));
  const filter = form.querySelector("[data-sample-filter]");
  filter.addEventListener("input", () => {
    const q = filter.value.trim().toLowerCase();
    form.querySelectorAll("[data-sample-row]").forEach((row) => { row.hidden = q && !row.dataset.sampleRow.includes(q); });
  });
  filter.addEventListener("keydown", (ev) => { if (ev.key === "Enter") ev.preventDefault(); });
  let resize = null;
  window.addEventListener("resize", () => { clearTimeout(resize); resize = setTimeout(() => { if (current && current.view === "heatmap") draw(); }, 200); });

  restoreClient();
  refresh(true);
})();
