(() => {
  "use strict";

  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

  // ---------------------------------------------------------------- routing
  const pages = $$(".page");
  const navItems = $$(".nav-item");
  const pageTitles = {
    dashboard: "Dashboard", check: "Check Mailboxes", import: "Import Accounts",
    results: "Results", logs: "Activity Logs", settings: "Settings",
  };

  function showPage(name) {
    pages.forEach(p => p.classList.toggle("hidden", p.dataset.page !== name));
    navItems.forEach(n => n.classList.toggle("active", n.dataset.page === name));
    $("#pageTitle").textContent = pageTitles[name] || "Dashboard";
    $("#sidebar").classList.remove("open");
    if (name === "results") loadResults();
    if (name === "logs") loadLogs();
    if (name === "import") loadImportedPreview();
  }

  navItems.forEach(btn => btn.addEventListener("click", () => showPage(btn.dataset.page)));
  $$("[data-goto]").forEach(btn => btn.addEventListener("click", () => showPage(btn.dataset.goto)));

  $("#menuToggle").addEventListener("click", () => $("#sidebar").classList.toggle("open"));

  $("#globalSearch").addEventListener("keydown", e => {
    if (e.key === "Enter") {
      showPage("results");
      $("#resultsSearch").value = e.target.value;
      resultsState.q = e.target.value;
      resultsState.page = 1;
      loadResults();
    }
  });

  // ------------------------------------------------------------- api helper
  async function api(path, options = {}) {
    const res = await fetch(path, options);
    let body = null;
    try { body = await res.json(); } catch (_) { /* non-JSON (e.g. file download) */ }
    if (!res.ok) throw new Error((body && body.error) || `Request failed (${res.status})`);
    return body;
  }

  function setStatus(el, msg, kind) {
    el.textContent = msg;
    el.classList.remove("error", "success");
    if (kind) el.classList.add(kind);
  }

  // ---------------------------------------------------------- quick check
  $("#quickForm").addEventListener("submit", async e => {
    e.preventDefault();
    const form = e.target;
    const status = $("#quickStatus");
    const btn = form.querySelector("button");
    const data = Object.fromEntries(new FormData(form).entries());
    btn.disabled = true;
    setStatus(status, "Connecting to mailbox\u2026");
    try {
      const r = await api("/api/check", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
      });
      setStatus(status, `${r.email}: ${r.total} messages, ${r.unread} unread (${r.provider}).`, "success");
      form.elements.password.value = "";
    } catch (err) {
      setStatus(status, err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  // ------------------------------------------------------------- import txt
  const dropzone = $("#dropzone");
  const fileInput = $("#fileInput");

  $("#browseBtn").addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") fileInput.click(); });
  ["dragenter", "dragover"].forEach(ev => dropzone.addEventListener(ev, e => { e.preventDefault(); dropzone.classList.add("drag"); }));
  ["dragleave", "drop"].forEach(ev => dropzone.addEventListener(ev, e => { e.preventDefault(); dropzone.classList.remove("drag"); }));
  dropzone.addEventListener("drop", e => { if (e.dataTransfer.files.length) handleImportFile(e.dataTransfer.files[0]); });
  fileInput.addEventListener("change", e => { if (e.target.files.length) handleImportFile(e.target.files[0]); });

  function humanSize(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
  }

  async function handleImportFile(file) {
    const status = $("#importStatus");
    $("#fileChip").hidden = false;
    $("#fileName").textContent = file.name;
    $("#fileSize").textContent = humanSize(file.size);
    setStatus(status, "Parsing and validating accounts\u2026");
    const fd = new FormData();
    fd.append("file", file);
    try {
      const r = await api("/api/accounts/import", { method: "POST", body: fd });
      setStatus(status, `Imported ${r.count} account(s) from ${r.filename}.` + (r.problems.length ? ` ${r.problems.length} line(s) skipped.` : ""), "success");
      renderImportPreview(r.preview, r.problems, r.count);
      refreshDashboard();
    } catch (err) {
      setStatus(status, err.message, "error");
    }
  }

  function renderImportPreview(preview, problems, count) {
    $("#importPreviewPanel").hidden = false;
    $("#importCountPill").textContent = count;
    $("#importPreviewBody").innerHTML = preview.map(a =>
      `<tr><td>${escapeHtml(a.username)}</td><td>${escapeHtml(a.provider)}</td></tr>`
    ).join("") || `<tr><td colspan="2" class="muted">No accounts.</td></tr>`;
    const probEl = $("#importProblems");
    if (problems && problems.length) {
      probEl.hidden = false;
      probEl.innerHTML = problems.map(p => `<div>&#9888; ${escapeHtml(p)}</div>`).join("");
    } else {
      probEl.hidden = true;
    }
  }

  async function loadImportedPreview() {
    try {
      const r = await api("/api/accounts");
      if (r.meta && r.meta.filename) {
        $("#fileChip").hidden = false;
        $("#fileName").textContent = r.meta.filename;
        $("#fileSize").textContent = humanSize(r.meta.size);
        renderImportPreview(r.preview, r.meta.problems, r.meta.count);
      }
    } catch (_) { /* no batch imported yet */ }
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  // ------------------------------------------------------------ batch jobs
  let pollTimer = null;

  $("#btnStart").addEventListener("click", async () => {
    const workers = Number($("#cfgWorkers").value) || 5;
    const timeout = Number($("#cfgTimeout").value) || 20;
    const retries = Number($("#cfgRetries").value) || 1;
    try {
      await api("/api/jobs", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ workers, timeout, retries }),
      });
      $("#liveStats").hidden = false;
      startPolling();
    } catch (err) {
      $("#checkSummary").textContent = err.message;
    }
  });

  $("#btnPause").addEventListener("click", () => api("/api/jobs/pause", { method: "POST" }).catch(() => {}));
  $("#btnResume").addEventListener("click", () => api("/api/jobs/resume", { method: "POST" }).catch(() => {}));
  $("#btnCancel").addEventListener("click", () => {
    if (confirm("Cancel the current job? Accounts not yet checked will be skipped.")) {
      api("/api/jobs/cancel", { method: "POST" }).catch(() => {});
    }
  });

  function startPolling() {
    clearInterval(pollTimer);
    pollTimer = setInterval(refreshJob, 1200);
    refreshJob();
  }

  async function refreshJob() {
    let snap;
    try { snap = await api("/api/jobs/current"); } catch (_) { return; }
    renderJob(snap);
    refreshStats(snap);
    if (snap.status === "completed" || snap.status === "cancelled") {
      clearInterval(pollTimer);
      loadResults();
      loadLogs();
    }
  }

  function renderJob(snap) {
    const pill = $("#checkStatusPill");
    const dashPill = $("#jobStatusPill");
    const label = { idle: "Idle", running: "Running", paused: "Paused", completed: "Completed", cancelled: "Cancelled" }[snap.status] || "Idle";
    [pill, dashPill].forEach(p => { p.textContent = label; p.className = "pill " + (snap.status === "running" ? "running" : snap.status === "paused" ? "paused" : snap.status === "completed" ? "completed" : ""); });

    const total = snap.total || 0;
    const processed = snap.processed || 0;
    const pct = total ? Math.round((processed / total) * 100) : 0;
    $("#checkProgressFill").style.width = pct + "%";
    $("#dashProgressFill").style.width = pct + "%";
    $("#checkProgressLabel").textContent = total ? `${processed} / ${total} processed${snap.current ? " \u2014 checking " + snap.current : ""}` : "0 / 0 processed";
    $("#dashProgressLabel").textContent = total
      ? `Job #${snap.id}: ${processed}/${total} processed, ${snap.success || 0} ok, ${snap.failed || 0} failed.`
      : "No job has been run yet. Import accounts to get started.";

    $("#checkSummary").textContent = total ? `Batch of ${total} account(s).` : "Import a TXT file of accounts first (see the Import Accounts page).";

    const running = snap.status === "running" && !snap.paused;
    const paused = snap.status === "running" && snap.paused;
    $("#btnStart").disabled = snap.status === "running";
    $("#btnPause").disabled = !running;
    $("#btnPause").hidden = paused;
    $("#btnResume").disabled = !paused;
    $("#btnResume").hidden = !paused;
    $("#btnCancel").disabled = snap.status !== "running";

    $("#liveProcessed").textContent = processed;
    $("#liveSuccess").textContent = snap.success || 0;
    $("#liveFailed").textContent = snap.failed || 0;
    $("#liveCurrent").textContent = snap.current || "\u2014";
    if (total) $("#liveStats").hidden = false;
  }

  function refreshStats(snap) {
    const total = snap.total || 0;
    const success = snap.success || 0;
    const failed = snap.failed || 0;
    $("#statTotal").textContent = total;
    $("#statSuccess").textContent = success;
    $("#statSuccessSub").textContent = total ? `${Math.round((success / total) * 100)}% success rate` : "0% success rate";
    $("#statInbox").textContent = snap.inbox_total || 0;
    $("#statUnreadSub").textContent = `${snap.unread_total || 0} unread`;
    $("#statFailed").textContent = failed;
  }

  // --------------------------------------------------------------- results
  const resultsState = { q: "", status: "all", page: 1, pageSize: 10 };

  $("#resultsSearch").addEventListener("input", e => {
    resultsState.q = e.target.value;
    resultsState.page = 1;
    loadResults();
  });
  $("#resultsStatusFilter").addEventListener("change", e => {
    resultsState.status = e.target.value;
    resultsState.page = 1;
    loadResults();
  });
  $("#exportBtn").addEventListener("click", () => { window.location.href = "/api/results/export"; });

  async function loadResults() {
    const params = new URLSearchParams({
      q: resultsState.q, status: resultsState.status,
      page: resultsState.page, page_size: resultsState.pageSize,
    });
    let data;
    try { data = await api("/api/results?" + params.toString()); } catch (_) { return; }
    const body = $("#resultsBody");
    $("#resultsEmpty").hidden = data.rows.length > 0;
    body.innerHTML = data.rows.map(r => `
      <tr>
        <td>${escapeHtml(r.email)}</td>
        <td>${r.status === "ok" ? r.total : "\u2013"}</td>
        <td>${escapeHtml(r.provider)}</td>
        <td class="${r.status === "ok" ? "status-ok" : "status-failed"}">${r.status === "ok" ? "Success" : "Failed" + (r.error ? " \u2014 " + escapeHtml(r.error) : "")}</td>
        <td>${r.processing_time_ms} ms</td>
      </tr>`).join("");
    renderPagination(data.total, data.page, data.page_size);
  }

  function renderPagination(total, page, pageSize) {
    const pages = Math.max(1, Math.ceil(total / pageSize));
    const el = $("#pagination");
    let html = `<button ${page <= 1 ? "disabled" : ""} data-p="${page - 1}">Prev</button>`;
    for (let i = 1; i <= pages; i++) {
      if (i === 1 || i === pages || Math.abs(i - page) <= 1) {
        html += `<button class="${i === page ? "active" : ""}" data-p="${i}">${i}</button>`;
      } else if (Math.abs(i - page) === 2) {
        html += `<span class="muted">&hellip;</span>`;
      }
    }
    html += `<button ${page >= pages ? "disabled" : ""} data-p="${page + 1}">Next</button>`;
    el.innerHTML = html;
    $$("button[data-p]", el).forEach(b => b.addEventListener("click", () => {
      resultsState.page = Number(b.dataset.p);
      loadResults();
    }));
  }

  // ------------------------------------------------------------------ logs
  async function loadLogs() {
    let data;
    try { data = await api("/api/logs"); } catch (_) { return; }
    const feed = $("#logFeed");
    feed.innerHTML = data.logs.length ? data.logs.map(l => `
      <li><span class="log-time">${l.time}</span><span class="log-level ${l.level}">${l.level}</span><span>${escapeHtml(l.message)}</span></li>
    `).join("") : `<li class="muted">No activity yet.</li>`;
    const mini = $("#dashMiniLog");
    mini.innerHTML = data.logs.slice(0, 6).map(l => `<li>${l.time} &mdash; ${escapeHtml(l.message)}</li>`).join("") || `<li class="muted">Nothing yet.</li>`;
  }

  // -------------------------------------------------------------- settings
  const themes = [
    ["Violet / Cyan", "#8b5cf6", "#22d3ee"], ["Emerald", "#34d399", "#10b981"],
    ["Sapphire", "#60a5fa", "#2563eb"], ["Magenta", "#f472b6", "#db2777"],
    ["Amber", "#fbbf24", "#f59e0b"], ["Rose", "#fb7185", "#e11d48"],
  ];
  const swatchWrap = $("#themeSwatches");
  themes.forEach(([name, c1, c2], i) => {
    const b = document.createElement("button");
    b.type = "button"; b.title = name; b.style.setProperty("--c1", c1); b.style.setProperty("--c2", c2);
    b.addEventListener("click", () => applyTheme(i));
    swatchWrap.append(b);
  });
  function applyTheme(i) {
    const [, c1, c2] = themes[i];
    document.documentElement.style.setProperty("--violet", c1);
    document.documentElement.style.setProperty("--cyan", c2);
    $$("#themeSwatches button").forEach((b, k) => b.classList.toggle("active", k === i));
    try { localStorage.setItem("accentTheme", i); } catch (_) {}
  }
  (() => {
    let saved = 0;
    try { saved = Number(localStorage.getItem("accentTheme")) || 0; } catch (_) {}
    applyTheme(saved);
  })();

  $("#setMask").addEventListener("change", e => {
    try { localStorage.setItem("maskEmails", e.target.checked ? "1" : "0"); } catch (_) {}
  });
  ["setWorkers", "setTimeout", "setRetries"].forEach(id => {
    $(`#${id}`).addEventListener("change", e => {
      const map = { setWorkers: "cfgWorkers", setTimeout: "cfgTimeout", setRetries: "cfgRetries" };
      $(`#${map[id]}`).value = e.target.value;
    });
  });

  // --------------------------------------------------------------- startup
  async function refreshDashboard() {
    try {
      const snap = await api("/api/jobs/current");
      renderJob(snap);
      refreshStats(snap);
      if (snap.status === "running") startPolling();
    } catch (_) { /* ignore */ }
    loadLogs();
  }

  refreshDashboard();
  showPage("dashboard");
})();
