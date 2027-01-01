/* Theme controller. Loaded in <head> so the saved theme is applied before the first paint. */
(() => {
  "use strict";
  const KEY = "accentColor";
  const THEMES = {
    emerald: "Emerald Green", royal: "Royal Blue", ruby: "Ruby Red", amber: "Amber Gold",
    turquoise: "Turquoise", purple: "Deep Purple", rose: "Rose Pink", ice: "Ice Blue",
    silver: "Silver Chrome", sunset: "Sunset Orange",
  };
  const DEFAULT = "purple";
  const LEGACY = [null, "emerald", "royal", "rose", "amber", "ruby"]; // the old six-color setting
  const root = document.documentElement;
  const valid = id => Object.prototype.hasOwnProperty.call(THEMES, id);

  function stored() {
    try {
      const id = localStorage.getItem(KEY);
      return valid(id) ? id : LEGACY[Number(localStorage.getItem("accentTheme"))] || DEFAULT;
    } catch (_) { return DEFAULT; }
  }

  function apply(id) {
    root.dataset.theme = id;
    document.querySelectorAll("[data-swatch]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.swatch === id)));
    document.querySelectorAll("[data-theme-name]").forEach(el => { el.textContent = THEMES[id]; });
  }

  function select(id) {
    apply(id);
    try { localStorage.setItem(KEY, id); localStorage.removeItem("accentTheme"); } catch (_) {}
  }

  apply(stored());

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-swatches]").forEach(wrap => {
      const labels = wrap.dataset.swatches === "labelled";
      wrap.innerHTML = Object.entries(THEMES).map(([id, name]) =>
        `<button type="button" class="swatch" data-swatch="${id}" data-name="${name}" aria-label="${name}">
           <i></i>${labels ? `<span>${name}</span>` : ""}</button>`).join("");
    });
    const dock = document.getElementById("accentDock");
    const trigger = dock && dock.querySelector(".dock-trigger");
    const setOpen = open => {
      if (!dock) return;
      dock.classList.toggle("open", open);
      trigger.setAttribute("aria-expanded", String(open));
    };
    document.addEventListener("click", e => {
      const swatch = e.target.closest("[data-swatch]");
      if (swatch) { select(swatch.dataset.swatch); setOpen(false); return; }
      if (trigger && trigger.contains(e.target)) setOpen(!dock.classList.contains("open"));
      else if (dock && !dock.contains(e.target)) setOpen(false);
    });
    document.addEventListener("keydown", e => {
      if (e.key === "Escape" && dock && dock.classList.contains("open")) { setOpen(false); trigger.focus(); }
    });
    apply(stored());
    requestAnimationFrame(() => requestAnimationFrame(() => root.classList.add("theme-ready")));
  });

  window.addEventListener("storage", e => { if (e.key === KEY || e.key === null) apply(stored()); });
})();
