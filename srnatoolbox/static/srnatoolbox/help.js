// In-page help: "i" buttons open a short pop-up with a link to the manual (texts in srnatoolbox/help.py).
(function () {
  "use strict";
  if (!window.bootstrap || !bootstrap.Popover) return;
  let open = null;

  function content(btn) {
    const wrap = document.createElement("div");
    const p = document.createElement("p");
    p.className = "mb-1";
    p.textContent = btn.dataset.bsContent;
    const a = document.createElement("a");
    a.href = btn.dataset.manual;
    a.target = "_blank";
    a.rel = "noopener";
    a.textContent = "More in the manual →";
    wrap.append(p, a);
    return wrap;
  }

  function popover(btn) {
    return bootstrap.Popover.getInstance(btn) || new bootstrap.Popover(btn, {
      trigger: "manual", html: true, content: () => content(btn), placement: "auto",
      title: btn.dataset.bsTitle || "", customClass: "help-popover", container: "body"});
  }

  function close() {
    if (open) { popover(open).hide(); open.setAttribute("aria-expanded", "false"); open = null; }
  }

  document.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-help]");
    if (btn) {
      ev.preventDefault();  // inside a <label> or <summary> the click must not reach the control
      if (open === btn) { close(); return; }
      close();
      popover(btn).show();
      btn.setAttribute("aria-expanded", "true");
      open = btn;
      return;
    }
    if (open && !ev.target.closest(".help-popover")) close();
  });
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && open) { const b = open; close(); b.focus(); } });
})();
