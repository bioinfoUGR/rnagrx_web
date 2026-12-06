/* sRNAbench settings page: species combobox (results from species_search via HTMX), microRNA references and
 * microRNA references enabled according to the species, folded sections, copying an earlier job's settings. */
(function () {
  "use strict";
  const form = document.getElementById("srnabench-form");
  if (!form) return;
  const search = document.getElementById("species-search");
  const hits = document.getElementById("species-hits");
  const hidden = form.querySelector("input[name=species]");
  const chosen = document.getElementById("species-chosen");
  let active = -1;

  function applyProfiling(index) {
    const radios = [...form.querySelectorAll("input[name=profiling]")];
    for (const radio of radios) {
      if (radio.value !== "genome") continue;
      radio.disabled = !index;
      radio.parentElement.classList.toggle("text-secondary", !index);
      radio.parentElement.querySelector(".profiling-note").textContent = index ? "" :
        " (not available: no genome index for this species)";
      if (!index && radio.checked) radios.find((r) => r.value === "library").checked = true;
    }
  }

  function applySpecies(dbs, genome, index) {
    applyProfiling(index);
    for (const radio of form.querySelectorAll("input[name=mirdb]")) {
      const note = radio.parentElement.querySelector(".mirdb-note");
      let ok = radio.value === "own" ? genome : dbs.includes(radio.value);
      radio.disabled = !ok;
      radio.parentElement.classList.toggle("text-secondary", !ok);
      note.textContent = ok ? "" : (radio.value === "own" ? " (needs a genome)" : " (no entries for this species)");
    }
    const checked = form.querySelector("input[name=mirdb]:checked");
    if (!checked || checked.disabled) {
      const first = form.querySelector("input[name=mirdb]:not(:disabled)");
      if (first) first.checked = true;
    }
    toggleOwn();
  }

  function choose(li) {
    hidden.value = li.dataset.key;
    search.value = li.dataset.label;
    search.classList.remove("is-invalid");
    chosen.textContent = li.dataset.label + " · " + li.dataset.detail;
    chosen.classList.remove("text-secondary");
    document.getElementById("summary-species").textContent = li.dataset.label;
    applySpecies((li.dataset.dbs || "").split(",").filter(Boolean), Boolean(li.dataset.genome), Boolean(li.dataset.genomeIndex));
    close();
  }

  function items() { return [...hits.querySelectorAll(".species-hit")]; }
  function close() { hits.hidden = true; search.setAttribute("aria-expanded", "false"); active = -1; }
  function mark(i) {
    const list = items();
    if (!list.length) return;
    active = (i + list.length) % list.length;
    list.forEach((li, j) => li.classList.toggle("active", j === active));
    list[active].scrollIntoView({block: "nearest"});
  }

  document.body.addEventListener("htmx:afterSwap", (e) => {
    if (e.target === hits) {
      hits.hidden = false;
      search.setAttribute("aria-expanded", "true");
      active = -1;
    }
  });
  hits.addEventListener("mousedown", (e) => {
    const li = e.target.closest(".species-hit");
    if (li) { e.preventDefault(); choose(li); }
  });
  search.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); mark(active + 1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); mark(active - 1); }
    else if (e.key === "Enter") {
      e.preventDefault();
      const list = items();
      if (!hits.hidden && list.length) choose(list[Math.max(active, 0)]);
    } else if (e.key === "Escape") close();
  });
  search.addEventListener("blur", () => setTimeout(close, 150));

  function toggleOwn() {
    const own = form.querySelector("input[name=mirdb]:checked");
    document.getElementById("own-mirna").hidden = !(own && own.value === "own");
  }
  form.addEventListener("change", (e) => {
    if (e.target.name === "mirdb") toggleOwn();
    if (e.target.name === "protocol") fillProtocol();
    if (e.target.name === "umi") toggleUmiLength();
  });

  // ---- protocol: the kit's adapter, random bases and UMIs are shown; editing them means "own adapter"
  const kits = JSON.parse(document.getElementById("protocol-kits").textContent);
  const protocol = form.querySelector("select[name=protocol]");
  const detail = {adapter: form.querySelector("input[name=adapter]"), r5: form.querySelector("input[name=random_5p]"),
    r3: form.querySelector("input[name=random_3p]"), umi: form.querySelector("select[name=umi]"),
    umiLength: form.querySelector("input[name=umi_length]")};
  const note = document.getElementById("protocol-note");

  function toggleUmiLength() {
    document.getElementById("umi-length-box").hidden = detail.umi.value !== "fa";
  }

  function fillProtocol() {
    const p = protocol.value;
    const kit = kits[p];
    if (kit) {
      const design = kit.umi_design || "";
      detail.adapter.value = kit.adapter_sequence || "";
      detail.r5.value = kit.random_5p || 0;
      detail.r3.value = kit.random_3p || 0;
      detail.umi.value = design.startsWith("rfra_") ? "rfra" : design.startsWith("fa_") ? "fa" : "";
      if (design.startsWith("fa_")) detail.umiLength.value = design.slice(3);
      note.textContent = `${protocol.options[protocol.selectedIndex].text}: change any value to use your own adapter.`;
    } else if (p === "guess" || p === "trimmed") {
      detail.adapter.value = "";
      detail.r5.value = 0;
      detail.r3.value = 0;
      detail.umi.value = "";
      note.textContent = p === "guess"
        ? "Adapter and random bases are detected per sample. UMIs cannot be detected: for a UMI kit choose the kit, or give your own adapter below."
        : "No adapter or random bases are removed.";
    } else {
      note.textContent = "Your own adapter: give the 3' adapter as it appears in the reads, the random nt to remove, and whether they are UMIs.";
    }
    toggleUmiLength();
  }

  Object.values(detail).forEach((el) => el.addEventListener("input", () => {
    if (protocol.value !== "custom") {
      protocol.value = "custom";
      fillProtocol();
    }
  }));
  fillProtocol();
  const copy = document.getElementById("copy-from");
  if (copy) copy.addEventListener("change", () => {
    window.location.search = copy.dataset.base.replace(/^\?/, "") + (copy.value ? "&from=" + encodeURIComponent(copy.value) : "");
  });
  form.addEventListener("submit", (e) => {
    if (!hidden.value) {
      e.preventDefault();
      search.classList.add("is-invalid");
      chosen.textContent = "Please choose a species from the list.";
      chosen.className = "small mt-1 text-danger";
      search.focus();
    }
  });
  if (chosen.dataset.set) applySpecies((chosen.dataset.dbs || "").split(",").filter(Boolean), Boolean(chosen.dataset.genome), Boolean(chosen.dataset.genomeIndex));
})();
