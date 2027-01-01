(() => {
  "use strict";

  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

  const icon = name => `<svg class="ic" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (_) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (_) {} },
  };

  // ---------------------------------------------------------------- routing
  const pages = $$(".page");
  const navItems = $$(".nav-item");
  const pageInfo = {
    dashboard: ["Dashboard", "Your current batch at a glance"],
    check: ["Check Mailboxes", "Process the imported batch, or check one mailbox"],
    import: ["Import Accounts", "Load a TXT list of mailboxes"],
    results: ["Results", "Inbox counts for each account in the latest job"],
    logs: ["Activity Logs", "What has happened since the server started"],
    settings: ["Settings", "Appearance, processing defaults and security"],
  };
  let currentPage = "dashboard";

  function setMenu(open) {
    $("#sidebar").classList.toggle("open", open);
    $("#menuToggle").setAttribute("aria-expanded", String(open));
  }

  function showPage(name) {
    currentPage = name;
    pages.forEach(p => p.classList.toggle("hidden", p.dataset.page !== name));
    navItems.forEach(n => {
      n.classList.toggle("active", n.dataset.page === name);
      if (n.dataset.page === name) n.setAttribute("aria-current", "page"); else n.removeAttribute("aria-current");
    });
    const [title, sub] = pageInfo[name] || pageInfo.dashboard;
    $("#pageTitle").textContent = title;
    $("#pageSub").textContent = sub;
    setMenu(false);
    window.scrollTo(0, 0);
    if (name === "results") loadResults();
    if (name === "logs") loadLogs();
    if (name === "import") loadImportedPreview();
  }

  navItems.forEach(btn => btn.addEventListener("click", () => showPage(btn.dataset.page)));
  $$("[data-goto]").forEach(btn => btn.addEventListener("click", () => showPage(btn.dataset.goto)));

  $("#menuToggle").addEventListener("click", () => setMenu(!$("#sidebar").classList.contains("open")));
  $("#scrim").addEventListener("click", () => setMenu(false));
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") setMenu(false);
    if (e.key === "/" && !/INPUT|TEXTAREA/.test(document.activeElement.tagName) && $("#globalSearch").offsetParent) {
      e.preventDefault();
      $("#globalSearch").focus();
    }
  });

  $("#globalSearch").addEventListener("keydown", e => {
    if (e.key === "Enter") {
      resultsState.q = e.target.value;
      resultsState.page = 1;
      $("#resultsSearch").value = e.target.value;
      showPage("results");
    }
  });

  // ------------------------------------------------------------- api helper
  function setOnline(online) {
    const el = $("#systemStatus");
    el.classList.toggle("offline", !online);
    $(".status-text", el).textContent = online ? "System Online" : "System Offline";
  }

  async function api(path, options = {}) {
    let res;
    try { res = await fetch(path, options); }
    catch (_) { setOnline(false); throw new Error("Can't reach the server. Check your connection and try again."); }
    setOnline(res.status < 500);
    if (res.status === 401) window.location.href = "/login";
    let body = null;
    try { body = await res.json(); } catch (_) { /* non-JSON (e.g. file download) */ }
    if (!res.ok) {
      const err = new Error((body && body.error) || `Request failed (${res.status})`);
      err.body = body;
      throw err;
    }
    return body;
  }

  function setStatus(el, msg, kind) {
    el.textContent = msg;
    el.classList.remove("error", "success", "busy");
    if (kind) el.classList.add(kind);
  }

  function toast(message, kind = "info") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.innerHTML = `${icon(kind === "error" ? "alert" : "check")}<span></span><button aria-label="Dismiss">${icon("x")}</button>`;
    $("span", el).textContent = message;
    $("button", el).addEventListener("click", () => el.remove());
    $("#toasts").append(el);
    setTimeout(() => el.remove(), kind === "error" ? 8000 : 4500);
  }

  function busy(btn, on) {
    btn.classList.toggle("loading", on);
    btn.disabled = on;
  }

  $$(".reveal").forEach(b => b.addEventListener("click", () => {
    const input = b.previousElementSibling, show = input.type === "password";
    input.type = show ? "text" : "password";
    b.setAttribute("aria-pressed", String(show));
  }));

  // ---------------------------------------------------------- quick check
  $("#quickForm").addEventListener("submit", async e => {
    e.preventDefault();
    const form = e.target;
    const status = $("#quickStatus");
    const btn = form.querySelector("button");
    const data = Object.fromEntries(new FormData(form).entries());
    busy(btn, true);
    $("#quickResult").hidden = true;
    setStatus(status, "Connecting to mailbox\u2026", "busy");
    try {
      const r = await api("/api/check", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
      });
      setStatus(status, `${r.email}: ${r.total} messages, ${r.unread} unread (${r.provider}).`, "success");
      form.elements.password.value = "";
      $("#qrTotal").textContent = r.total;
      $("#qrUnread").textContent = r.unread;
      $("#qrWho").textContent = `${r.email} on ${r.provider}`;
      $("#quickResult").hidden = false;
    } catch (err) {
      setStatus(status, err.message, "error");
    } finally {
      busy(btn, false);
    }
  });

  // ------------------------------------------------------------- import txt
  const dropzone = $("#dropzone");
  const fileInput = $("#fileInput");

  $("#browseBtn").addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("click", e => { if (!e.target.closest("#browseBtn, #fileInput")) fileInput.click(); });
  dropzone.addEventListener("keydown", e => {
    if (e.target === dropzone && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); fileInput.click(); }
  });
  ["dragenter", "dragover"].forEach(ev => dropzone.addEventListener(ev, e => { e.preventDefault(); dropzone.classList.add("drag"); }));
  ["dragleave", "drop"].forEach(ev => dropzone.addEventListener(ev, e => { e.preventDefault(); dropzone.classList.remove("drag"); }));
  dropzone.addEventListener("drop", e => { if (e.dataTransfer.files.length) handleImportFile(e.dataTransfer.files[0]); });
  fileInput.addEventListener("change", e => { if (e.target.files.length) handleImportFile(e.target.files[0]); e.target.value = ""; });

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
    $("#importProblems").hidden = true;
    setStatus(status, "Parsing and validating accounts\u2026", "busy");
    dropzone.classList.add("loading");
    const fd = new FormData();
    fd.append("file", file);
    try {
      const r = await api("/api/accounts/import", { method: "POST", body: fd });
      setStatus(status, `Imported ${r.count} account(s) from ${r.filename}.` + (r.problems.length ? ` ${r.problems.length} line(s) skipped.` : ""), "success");
      toast(`Imported ${r.count} account(s).`, "success");
      renderImportPreview(r.preview, r.problems, r.count);
      refreshDashboard();
    } catch (err) {
      setStatus(status, err.message, "error");
      renderProblems(err.body && err.body.problems);
    } finally {
      dropzone.classList.remove("loading");
    }
  }

  function renderProblems(problems) {
    const el = $("#importProblems");
    el.hidden = !(problems && problems.length);
    if (!el.hidden) el.innerHTML = problems.map(p => `<div>${icon("alert")}<span>${escapeHtml(p)}</span></div>`).join("");
  }

  const who = email => `<span class="who"><i>${escapeHtml(email.charAt(0).toUpperCase())}</i><span>${escapeHtml(email)}</span></span>`;

  function renderImported(count) {
    $("#navImported").hidden = !count;
    $("#navImported").textContent = count;
    $("#stepImport").classList.toggle("done", count > 0);
    $("#stepImportSub").textContent = count ? `${count} account(s) ready` : "Upload a TXT file";
  }

  function renderImportPreview(preview, problems, count) {
    $("#importPreviewPanel").hidden = false;
    $("#importCountPill").textContent = count;
    $("#importPreviewBody").innerHTML = preview.map(a =>
      `<tr><td data-label="Email">${who(a.username)}</td><td data-label="Provider / Host">${escapeHtml(a.provider)}</td></tr>`
    ).join("");
    $("#previewNote").hidden = count <= preview.length;
    $("#previewNote").textContent = `Showing the first ${preview.length} of ${count}.`;
    renderImported(count);
    renderProblems(problems);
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
  let lastStatus = null;

  function readSetting(id, fallback) {
    const v = Number($(`#${id}`).value);
    return $(`#${id}`).value === "" || Number.isNaN(v) ? fallback : v;
  }

  $("#btnStart").addEventListener("click", async () => {
    const workers = readSetting("cfgWorkers", 5);
    const timeout = readSetting("cfgTimeout", 20);
    const retries = readSetting("cfgRetries", 1);
    const btn = $("#btnStart");
    busy(btn, true);
    try {
      await api("/api/jobs", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ workers, timeout, retries }),
      });
      busy(btn, false);
      btn.disabled = true;
      $("#liveStats").hidden = false;
      lastStatus = "running";
      toast("Batch started.", "success");
      startPolling();
    } catch (err) {
      busy(btn, false);
      $("#checkSummary").textContent = err.message;
      toast(err.message, "error");
    }
  });

  async function jobAction(action) {
    try {
      await api(`/api/jobs/${action}`, { method: "POST" });
      refreshJob();
    } catch (err) { toast(err.message, "error"); }
  }
  $("#btnPause").addEventListener("click", () => jobAction("pause"));
  $("#btnResume").addEventListener("click", () => jobAction("resume"));
  $("#btnCancel").addEventListener("click", () => {
    const dialog = $("#confirmDialog");
    dialog.returnValue = "";
    dialog.showModal();
    dialog.addEventListener("close", () => { if (dialog.returnValue === "yes") jobAction("cancel"); }, { once: true });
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
    if (snap.status === "running") {
      if (currentPage === "results") loadResults(true);
      loadLogs();
    } else {
      clearInterval(pollTimer);
      loadResults(true);
      loadLogs();
      if (lastStatus === "running" && snap.status !== "idle") {
        toast(`Job ${snap.status}: ${snap.success} succeeded, ${snap.failed} failed.`, snap.failed ? "info" : "success");
      }
    }
    lastStatus = snap.status;
  }

  // The dial around the inbox total: one tick per 1/60 of the batch.
  const TICKS = 60;
  $("#dialTicks").innerHTML = Array.from({ length: TICKS }, (_, i) =>
    `<line x1="120" y1="8" x2="120" y2="${i % 5 ? 20 : 24}" transform="rotate(${i * 360 / TICKS} 120 120)"/>`).join("");

  function renderJob(snap) {
    const paused = snap.status === "running" && snap.paused;
    const running = snap.status === "running" && !snap.paused;
    const state = paused ? "paused" : snap.status || "idle";
    const label = { idle: "Idle", running: "Running", paused: "Paused", completed: "Completed", cancelled: "Cancelled" }[state] || "Idle";
    $$("#checkStatusPill, #jobStatusPill").forEach(p => { p.textContent = label; p.className = `pill ${state}`; });

    const total = snap.total || 0;
    const processed = snap.processed || 0;
    const success = snap.success || 0;
    const failed = snap.failed || 0;
    const pct = total ? Math.round((processed / total) * 100) : 0;

    $$("#dialTicks line").forEach((l, i) => l.classList.toggle("on", total > 0 && i < Math.round((processed / total) * TICKS)));
    $("#postmark").classList.toggle("live", running);
    $("#splitOk").style.width = (total ? (success / total) * 100 : 0) + "%";
    $("#splitBad").style.width = (total ? (failed / total) * 100 : 0) + "%";
    $("#splitBar").setAttribute("aria-label", `${success} succeeded, ${failed} failed, ${total - processed} waiting`);
    $("#dashPct").textContent = pct + "%";
    $("#checkPct").textContent = pct + "%";
    $("#checkProgressFill").style.width = pct + "%";
    $("#checkTrack").setAttribute("aria-valuenow", pct);
    $("#checkTrack").classList.toggle("live", running);

    $("#heroTitle").textContent = {
      idle: "Ready when you are", running: "Checking your mailboxes", paused: "Batch paused",
      completed: "Batch complete", cancelled: "Batch cancelled",
    }[state];
    $("#checkProgressLabel").textContent = total ? `${processed} / ${total} processed${snap.current ? " \u2014 checking " + snap.current : ""}` : "0 / 0 processed";
    $("#dashProgressLabel").textContent = total
      ? `Job #${snap.id}: ${processed}/${total} processed, ${success} ok, ${failed} failed.`
      : "No job has been run yet. Import accounts to get started.";
    if (total) $("#checkSummary").textContent = `Batch of ${total} account(s).`;

    const btnStart = $("#btnStart");
    if (!btnStart.classList.contains("loading")) btnStart.disabled = snap.status === "running";
    $("#btnPause").disabled = !running;
    $("#btnPause").hidden = paused;
    $("#btnResume").disabled = !paused;
    $("#btnResume").hidden = !paused;
    $("#btnCancel").disabled = snap.status !== "running";

    $("#liveProcessed").textContent = processed;
    $("#liveSuccess").textContent = success;
    $("#liveFailed").textContent = failed;
    $("#liveCurrent").textContent = snap.current || "\u2014";
    if (total) $("#liveStats").hidden = false;

    $("#jobMini").hidden = snap.status !== "running";
    $("#jobMiniLabel").textContent = label;
    $("#jobMiniPct").textContent = pct + "%";
    $("#jobMiniFill").style.width = pct + "%";

    const finished = snap.status === "completed" || snap.status === "cancelled";
    $("#stepRun").classList.toggle("done", finished);
    $("#stepRunSub").textContent = total ? `${processed} of ${total} processed` : "Start processing the batch";
    $("#stepReviewSub").textContent = processed ? `${processed} result(s) to review` : "Results appear here";
  }

  function refreshStats(snap) {
    const total = snap.total || 0;
    const success = snap.success || 0;
    $("#statTotal").textContent = total;
    $("#statSuccess").textContent = success;
    $("#statSuccessSub").textContent = total ? `${Math.round((success / total) * 100)}% success rate` : "0% success rate";
    $("#statInbox").textContent = (snap.inbox_total || 0).toLocaleString();
    $("#statInbox").classList.toggle("long", $("#statInbox").textContent.length > 6);
    $("#statUnread").textContent = (snap.unread_total || 0).toLocaleString();
    $("#statFailed").textContent = snap.failed || 0;
  }

  // --------------------------------------------------------------- results
  const resultsState = { q: "", status: "all", page: 1, pageSize: 10 };
  let masked = store.get("maskEmails") === "1";
  let resultsRequest = 0;

  function segmented(id, onChange) {
    $$(`#${id} button`).forEach(b => b.addEventListener("click", () => {
      $$(`#${id} button`).forEach(x => x.setAttribute("aria-pressed", String(x === b)));
      onChange(b.dataset.value);
    }));
  }

  $("#resultsSearch").addEventListener("input", e => {
    resultsState.q = e.target.value;
    resultsState.page = 1;
    loadResults();
  });
  segmented("resultsStatusFilter", value => {
    resultsState.status = value;
    resultsState.page = 1;
    loadResults();
  });
  $("#exportBtn").addEventListener("click", () => { window.location.href = "/api/results/export"; });

  const maskEmail = e => { const [user, domain] = e.split("@"); return `${user.slice(0, 2)}***@${domain}`; };
  const skeleton = cols => Array.from({ length: 4 }, () => `<tr class="skeleton">${"<td><i></i></td>".repeat(cols)}</tr>`).join("");

  async function loadResults(quiet) {
    const request = ++resultsRequest;
    const params = new URLSearchParams({
      q: resultsState.q, status: resultsState.status,
      page: resultsState.page, page_size: resultsState.pageSize,
    });
    const body = $("#resultsBody");
    if (!quiet && !body.children.length) { $("#resultsWrap").hidden = false; $("#resultsEmpty").hidden = true; body.innerHTML = skeleton(6); }
    let data;
    try { data = await api("/api/results?" + params.toString()); }
    catch (err) {
      if (request !== resultsRequest) return;
      body.innerHTML = "";
      showEmpty("Results didn't load", err.message);
      return;
    }
    if (request !== resultsRequest) return; // a newer search has replaced this one
    body.innerHTML = data.rows.map(r => {
      const ok = r.status === "ok";
      return `<tr>
        <td data-label="Email">${who(masked ? maskEmail(r.email) : r.email)}</td>
        <td data-label="Inbox" class="count">${ok ? r.total : "\u2013"}</td>
        <td data-label="Unread" class="count">${ok ? r.unread : "\u2013"}</td>
        <td data-label="Provider">${escapeHtml(r.provider)}</td>
        <td data-label="Status"><span class="status ${ok ? "ok" : "failed"}">${icon(ok ? "check" : "x")}${ok ? "Success" : "Failed"}</span>${ok ? "" : `<small class="err">${escapeHtml(masked ? r.error.split(r.email).join(maskEmail(r.email)) : r.error)}</small>`}</td>
        <td data-label="Time" class="muted">${r.processing_time_ms.toLocaleString()} ms</td>
      </tr>`;
    }).join("");
    if (data.rows.length) { $("#resultsWrap").hidden = false; $("#resultsEmpty").hidden = true; }
    else if (resultsState.q || resultsState.status !== "all") showEmpty("No matching results", "Try a different search or status filter.");
    else showEmpty("No results yet", "Run a batch and each mailbox will be listed here.", true);
    renderPagination(data.total, data.page, data.page_size);
  }

  function showEmpty(title, text, action) {
    $("#resultsWrap").hidden = true;
    $("#resultsEmpty").hidden = false;
    $("#emptyTitle").textContent = title;
    $("#emptyText").textContent = text;
    $("#emptyAction").hidden = !action;
    $("#pagination").innerHTML = "";
  }

  function renderPagination(total, page, pageSize) {
    const count = Math.max(1, Math.ceil(total / pageSize));
    const el = $("#pagination");
    if (!total) { el.innerHTML = ""; return; }
    let html = `<span class="muted">${total} result(s)</span><button ${page <= 1 ? "disabled" : ""} data-p="${page - 1}">Prev</button>`;
    for (let i = 1; i <= count; i++) {
      if (i === 1 || i === count || Math.abs(i - page) <= 1) {
        html += `<button class="${i === page ? "active" : ""}" data-p="${i}">${i}</button>`;
      } else if (Math.abs(i - page) === 2) {
        html += `<span class="muted">&hellip;</span>`;
      }
    }
    html += `<button ${page >= count ? "disabled" : ""} data-p="${page + 1}">Next</button>`;
    el.innerHTML = html;
    $$("button[data-p]", el).forEach(b => b.addEventListener("click", () => {
      resultsState.page = Number(b.dataset.p);
      loadResults();
    }));
  }

  // ------------------------------------------------------------------ logs
  let logs = [];
  let logLevel = "all";
  const levelIcon = { info: "activity", success: "check", error: "x", warning: "alert" };
  const logItem = l => `<li class="${l.level}"><span class="mark">${icon(levelIcon[l.level] || "activity")}</span><div><p>${escapeHtml(l.message)}</p><time>${escapeHtml(l.time)}</time></div></li>`;
  const emptyItem = text => `<li class="none">${text}</li>`;

  function renderLogs() {
    const shown = logs.filter(l => logLevel === "all" || l.level === logLevel);
    $("#logFeed").innerHTML = shown.length ? shown.map(logItem).join("")
      : emptyItem(logs.length ? "No entries at this level." : "No activity yet. Imports and jobs are recorded here.");
    $("#dashMiniLog").innerHTML = logs.length ? logs.slice(0, 5).map(logItem).join("")
      : emptyItem("Nothing yet. Import accounts to see activity here.");
  }

  async function loadLogs() {
    try { logs = (await api("/api/logs")).logs; }
    catch (err) {
      if (!logs.length) $("#logFeed").innerHTML = emptyItem(escapeHtml(err.message));
      return false;
    }
    renderLogs();
    return true;
  }

  segmented("logFilter", value => { logLevel = value; renderLogs(); });
  $("#logRefresh").addEventListener("click", async () => {
    const btn = $("#logRefresh");
    busy(btn, true);
    const ok = await loadLogs();
    busy(btn, false);
    toast(ok ? "Activity refreshed." : "Activity didn't refresh.", ok ? "success" : "error");
  });

  // -------------------------------------------------------------- settings
  function clamp(input) {
    if (input.value === "") return;
    input.value = Math.min(Number(input.max), Math.max(Number(input.min), Math.round(Number(input.value))));
  }

  // Settings defaults and the Check Mailboxes fields stay in step and survive a refresh.
  ["Workers", "Timeout", "Retries"].forEach(name => {
    const pair = [$(`#set${name}`), $(`#cfg${name}`)];
    const saved = store.get(`default${name}`);
    if (saved !== null && saved !== "") pair.forEach(i => { i.value = saved; });
    pair.forEach(input => input.addEventListener("change", () => {
      if (input.value === "") input.value = input.defaultValue;
      clamp(input);
      pair.forEach(i => { i.value = input.value; });
      store.set(`default${name}`, input.value);
    }));
  });
  $$(".stepper button").forEach(b => b.addEventListener("click", () => {
    const input = $("input", b.parentElement);
    input.value = (Number(input.value) || 0) + Number(b.dataset.step);
    input.dispatchEvent(new Event("change"));
  }));

  $("#setMask").checked = masked;
  $("#setMask").addEventListener("change", e => {
    masked = e.target.checked;
    store.set("maskEmails", masked ? "1" : "0");
    toast(masked ? "Email addresses are now masked in Results." : "Full email addresses are shown in Results.", "success");
  });

  // --------------------------------------------------------------- startup
  async function refreshDashboard() {
    try {
      const snap = await api("/api/jobs/current");
      renderJob(snap);
      refreshStats(snap);
      lastStatus = snap.status;
      if (snap.status === "running") startPolling();
    } catch (_) { /* the status pill already shows the problem */ }
    loadLogs();
  }

  // Keeps the System Online indicator honest while the page is idle.
  setInterval(() => { if (!document.hidden && lastStatus !== "running") refreshDashboard(); }, 20000);

  refreshDashboard();
  loadImportedPreview();
  showPage("dashboard");
})();
