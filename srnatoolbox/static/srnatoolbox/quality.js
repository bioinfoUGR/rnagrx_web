/* Quality (mirnaQC) tab: distribution strips (background P5-P95, P25-P75, median; job samples as dots) and a
 * heatmap of samples x features. Data: #quality-plot-data (quality.plot_data). Runs after HTMX swaps the tab in. */
(function () {
  "use strict";
  const COL = {good: "#2e8b57", fair: "#c9a227", poor: "#e07b28", bad: "#b8322a", typ: "#8a96a3",
    neutral: "#52606d", nc: "#c8d3dd", none: "#c8d3dd"};
  const WORD = {good: "best quarter", fair: "second quarter", poor: "third quarter", bad: "worst quarter",
    typ: "typical", neutral: "no better or worse direction"};
  const GROUPS = ["#1f5f8b", "#e08a2c", "#2a7f62", "#7b61a8", "#c47bb0", "#8fb9d9", "#6fb08f"];
  const HEAT = ["bad", "poor", "fair", "good", "typ", "neutral"];
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));

  function scale(f, samples, log) {
    const vals = f.q.concat(samples.map((s) => s.v[f.key])).filter((v) => v !== null && v !== undefined);
    if (!vals.length) return null;
    const pos = vals.filter((v) => v > 0);
    const useLog = log && pos.length === vals.length && Math.min(...pos) > 0;
    const t = (v) => (useLog ? Math.log10(v) : v);
    let lo = Math.min(...vals.map(t)), hi = Math.max(...vals.map(t));
    if (hi === lo) { lo -= 1; hi += 1; }
    const pad = (hi - lo) * 0.03;
    return (v) => (v === null || v === undefined ? null : (100 * (t(v) - lo + pad)) / (hi - lo + 2 * pad));
  }

  function strips(root, data) {
    const sec = root.querySelector("#q-sec").value;
    const log = root.querySelector("#q-log").checked;
    const byGroup = root.querySelector("#q-groups") && root.querySelector("#q-groups").checked;
    const groups = [...new Set(data.samples.map((s) => s.group))];
    const gcol = (g) => GROUPS[groups.indexOf(g)] || "#9aa5b1";
    const feats = data.features.filter((f) => (sec === "__key" ? f.key_column : f.section === sec));
    const out = feats.map((f) => {
      const x = scale(f, data.samples, log);
      if (!x) return "";
      const [p5, p25, p50, p75, p95] = f.q.map(x);
      const dir = f.good === "high" ? "higher is better" : f.good === "low" ? "lower is better" : "no better or worse";
      const dots = data.samples.map((s, i) => {
        const left = x(s.v[f.key]);
        if (left === null) return "";
        const color = byGroup ? gcol(s.group) : COL[s.c[f.key]] || COL.none;
        const top = 22 + (((i * 7) % 5) - 2) * 5;
        const tip = `${s.name}${s.group ? " (" + s.group + ")" : ""}: ${s.t[f.key]}`;
        return `<a class="q-dot" href="${esc(s.url)}" title="${esc(tip)}" aria-label="${esc(tip)}" ` +
          `style="left:${left.toFixed(2)}%;top:${top}px;background:${color}"></a>`;
      }).join("");
      const box = p25 === null ? "" :
        `<div class="q-whisker" style="left:${p5}%;width:${p95 - p5}%"></div>` +
        `<div class="q-box" style="left:${p25}%;width:${p75 - p25}%"></div>` +
        `<div class="q-median" style="left:${p50}%"></div>`;
      return `<div class="q-strip"><div><div class="fw-semibold">${esc(f.label)}</div>` +
        `<div class="small text-secondary">${dir}</div></div><div>` +
        `<div class="q-track" role="img" aria-label="${esc(f.label)}: background median ${esc(f.qtxt[2])}">${box}${dots}</div>` +
        `<div class="q-axis"><span>P5 ${esc(f.qtxt[0])}</span><span>median ${esc(f.qtxt[2])}</span>` +
        `<span>P95 ${esc(f.qtxt[4])}</span></div></div></div>`;
    }).join("");
    root.querySelector("#q-strips").innerHTML = out || '<p class="text-secondary">No values in this section.</p>';
    const legend = byGroup
      ? groups.map((g) => [gcol(g), g || "(no group)"])
      : ["good", "fair", "poor", "bad", "typ"].map((k) => [COL[k], WORD[k]]);
    root.querySelector("#q-legend").innerHTML = legend.map(([c, l]) =>
      `<span class="q-leg"><span style="background:${c}"></span>${esc(l)}</span>`).join("");
  }

  function heatmap(el, data) {
    if (typeof Plotly === "undefined" || el.dataset.done) return;
    const feats = data.features;
    const z = data.samples.map((s) => feats.map((f) => {
      const i = HEAT.indexOf(s.c[f.key]);
      return i < 0 ? null : i;
    }));
    const text = data.samples.map((s) => feats.map((f) => `${s.name}<br>${s.t[f.key]}`));
    const scaleSteps = [];
    HEAT.forEach((k, i) => {
      scaleSteps.push([i / HEAT.length, COL[k]], [(i + 1) / HEAT.length, COL[k]]);
    });
    const height = Math.max(220, 120 + 18 * data.samples.length);
    el.style.height = height + "px";
    Plotly.newPlot(el, [{
      type: "heatmap", z, x: feats.map((f) => f.label), y: data.samples.map((s) => s.name), text,
      hovertemplate: "%{text}<extra></extra>", colorscale: scaleSteps, zmin: -0.5, zmax: HEAT.length - 0.5,
      showscale: false, xgap: 1, ygap: 1, hoverongaps: false,
    }], {
      font: {family: "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif", size: 11, color: "#3b444d"},
      paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "#eef0f3", height,
      margin: {l: 10, r: 10, t: 10, b: 160}, xaxis: {tickangle: -45, automargin: true},
      yaxis: {autorange: "reversed", automargin: true},
      hoverlabel: {bgcolor: "#ffffff", bordercolor: "#c9ced4"},
    }, {displaylogo: false, responsive: true, modeBarButtonsToRemove: ["select2d", "lasso2d", "autoScale2d"]});
    el.on("plotly_click", (ev) => {
      const s = data.samples[ev.points[0].pointIndex[0]];
      if (s) window.location.href = s.url;
    });
    el.dataset.done = "1";
  }

  function init() {
    const node = document.getElementById("quality-plot-data");
    const root = document.getElementById("quality-plots");
    if (!node || !root || root.dataset.done) return;
    const data = JSON.parse(node.textContent);
    root.dataset.done = "1";
    const draw = () => strips(root, data);
    root.querySelectorAll("#q-sec, #q-log, #q-groups").forEach((el) => el.addEventListener("change", draw));
    draw();
    const heat = root.querySelector("#q-heatmap");
    const details = heat.closest("details");
    if (details && !details.open) details.addEventListener("toggle", () => heatmap(heat, data), {once: true});
    else heatmap(heat, data);
  }

  document.addEventListener("DOMContentLoaded", init);
  document.body.addEventListener("htmx:afterSwap", init);
})();
