/* Accent themes: one shared palette for the header and the Settings page. */
(() => {
  "use strict";

  const KEY = "accentColor";
  const root = document.documentElement;
  const dock = document.getElementById("accentDock");
  const settings = document.getElementById("themeSwatches");
  if (!dock || !settings) return;

  const DARK_INK = "#08111a";
  // c1/c2: accent pair. b1/b2: button gradient. ink: text on the button.
  const themes = [
    { id: "emerald",   name: "Emerald Green", c1: "#10b981", c2: "#6ee7b7", b1: "#047857", b2: "#065f46", ink: "#ffffff" },
    { id: "royal",     name: "Royal Blue",    c1: "#4f74f3", c2: "#93b4ff", b1: "#2f55d4", b2: "#1e3a9f", ink: "#ffffff" },
    { id: "ruby",      name: "Ruby Red",      c1: "#e0245e", c2: "#ff7a90", b1: "#be123c", b2: "#881337", ink: "#ffffff" },
    { id: "amber",     name: "Amber Gold",    c1: "#f5b301", c2: "#ffd968", b1: "#ffd45a", b2: "#eaa300", ink: DARK_INK },
    { id: "turquoise", name: "Turquoise",     c1: "#14c8bd", c2: "#7cf0e4", b1: "#4fe3d5", b2: "#12b5ac", ink: DARK_INK },
    { id: "purple",    name: "Deep Purple",   c1: "#8746e0", c2: "#c49bff", b1: "#6d28d9", b2: "#4c1d95", ink: "#ffffff" },
    { id: "rose",      name: "Rose Pink",     c1: "#f4619f", c2: "#ffb3d1", b1: "#ff8fbe", b2: "#f0619c", ink: DARK_INK },
    { id: "ice",       name: "Ice Blue",      c1: "#8fd3ff", c2: "#d6f0ff", b1: "#c4e8ff", b2: "#86c9f5", ink: DARK_INK },
    { id: "silver",    name: "Silver Chrome", c1: "#b9c2d0", c2: "#f1f4f9", b1: "#eef1f6", b2: "#a9b3c2", ink: DARK_INK },
    { id: "sunset",    name: "Sunset Orange", c1: "#ff6b2c", c2: "#ffad66", b1: "#ff8f52", b2: "#f56a24", ink: DARK_INK },
  ];
  const PROPS = { c1: "--violet", c2: "--cyan", b1: "--accent-b1", b2: "--accent-b2", ink: "--accent-ink" };

  const swatchHtml = themes.map(t => `
    <button type="button" class="accent-swatch" data-id="${t.id}" data-name="${t.name}" aria-label="${t.name}" aria-pressed="false"
      style="--s1:${t.c1};--s2:${t.c2};--s3:${t.b2}"></button>`).join("");
  dock.innerHTML = `
    <button type="button" class="accent-trigger" aria-label="Choose accent color" aria-expanded="false" aria-controls="accentTray"><span></span></button>
    <div class="accent-tray" id="accentTray" role="group" aria-label="Accent color">${swatchHtml}</div>`;
  settings.innerHTML = swatchHtml;

  const trigger = dock.querySelector(".accent-trigger");
  const swatches = [...dock.querySelectorAll(".accent-swatch"), ...settings.querySelectorAll(".accent-swatch")];

  const mark = id => swatches.forEach(s => s.setAttribute("aria-pressed", String(s.dataset.id === id)));
  const setOpen = open => {
    dock.classList.toggle("open", open);
    trigger.setAttribute("aria-expanded", String(open));
  };

  // Applies a theme and updates both switchers. An unknown or empty id restores the original look.
  function apply(id) {
    const theme = themes.find(t => t.id === id);
    for (const [k, prop] of Object.entries(PROPS)) {
      if (theme) root.style.setProperty(prop, theme[k]);
      else root.style.removeProperty(prop);
    }
    if (theme) root.dataset.accent = theme.id;
    else delete root.dataset.accent;
    mark(theme ? theme.id : null);
  }

  swatches.forEach(s => s.addEventListener("click", () => {
    apply(s.dataset.id);
    try { localStorage.setItem(KEY, s.dataset.id); } catch (_) {}
    setOpen(false);
  }));

  trigger.addEventListener("click", () => setOpen(!dock.classList.contains("open")));
  document.addEventListener("click", e => { if (!dock.contains(e.target)) setOpen(false); });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && dock.classList.contains("open")) { setOpen(false); trigger.focus(); }
  });

  // Carry over a choice made with the previous six-color Settings panel (index 0 was the default look).
  const LEGACY = [null, "emerald", "royal", "rose", "amber", "ruby"];
  try {
    let saved = localStorage.getItem(KEY);
    if (!saved) {
      saved = LEGACY[Number(localStorage.getItem("accentTheme"))];
      if (saved) localStorage.setItem(KEY, saved);
    }
    localStorage.removeItem("accentTheme");
    apply(saved);
  } catch (_) {}

  // Keep other open tabs in step.
  window.addEventListener("storage", e => { if (e.key === KEY || e.key === null) apply(localStorage.getItem(KEY)); });
  // Enable transitions only after the saved color is in place, so a refresh does not animate.
  requestAnimationFrame(() => requestAnimationFrame(() => root.classList.add("accent-ready")));
})();
