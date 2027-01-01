#!/usr/bin/env python3
"""Interactive dashboard for the mailbox checker.

Routes:
  GET  /                      dashboard shell (requires login if configured)
  GET  /login, POST /login    session login (only enforced if DASHBOARD_USERNAME
                               and DASHBOARD_PASSWORD are both set)
  POST /logout
  POST /api/check             quick, ad hoc single-account check (no storage)
  POST /api/accounts/import   upload a TXT file of accounts (see parse_accounts_txt)
  GET  /api/accounts          current imported batch (masked)
  POST /api/jobs              start processing the imported batch
  POST /api/jobs/pause
  POST /api/jobs/resume
  POST /api/jobs/cancel
  GET  /api/jobs/current      poll job status + live stats
  GET  /api/results           paginated/filterable results table
  GET  /api/results/export    download results as TXT
  GET  /api/logs              activity log feed

Deployment note: job state lives in this process's memory and a background
thread. Run a single worker process (see Procfile: `gunicorn -w 1 --threads 8
app:app`). Running multiple worker processes would split this state across
processes that can't see each other's jobs.
"""
from __future__ import annotations

import csv
import io
import os
import re
import secrets
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
from functools import wraps
from itertools import count

from flask import Flask, jsonify, redirect, render_template, request, send_file, session, url_for

from mailbox_checker import Account, Redact, check, discover_imap_host, mask

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # 5 MB, enough for large TXT imports
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

DASHBOARD_USERNAME = os.environ.get("DASHBOARD_USERNAME", "").strip()
DASHBOARD_PASSWORD = os.environ.get("DASHBOARD_PASSWORD", "")
AUTH_ENABLED = bool(DASHBOARD_USERNAME and DASHBOARD_PASSWORD)

PROVIDER_NAMES = {
    "imap.gmail.com": "Gmail",
    "imap.mail.yahoo.com": "Yahoo",
    "outlook.office365.com": "Outlook / Microsoft 365",
    "imap.mail.me.com": "iCloud",
    "imap.aol.com": "AOL",
    "imap.zoho.com": "Zoho",
    "imap.gmx.com": "GMX",
    "imap.gmx.net": "GMX",
    "imap.mail.com": "Mail.com",
    "imap.fastmail.com": "Fastmail",
}


def provider_for(host: str) -> str:
    return PROVIDER_NAMES.get(host.lower(), host)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def safe_next(target: str | None) -> str:
    """Only follow post-login redirects that stay on this site."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        if not any(ord(c) < 32 for c in target):
            return target
    return url_for("index")


# --------------------------------------------------------------------------
# Rate limiting: a small in-memory sliding-window limiter. No extra
# dependency; fine for a single-process deployment.
# --------------------------------------------------------------------------
_rate_lock = threading.Lock()
_rate_hits: dict[str, deque] = {}


def rate_limited(max_calls: int, period: float = 60.0):
    def decorator(fn):
        @wraps(fn)
        def wrapped(*a, **kw):
            ip = request.headers.get("X-Forwarded-For", request.remote_addr or "unknown").split(",")[0].strip()
            key = f"{fn.__name__}:{ip}"
            now = time.monotonic()
            with _rate_lock:
                hits = _rate_hits.setdefault(key, deque())
                while hits and now - hits[0] > period:
                    hits.popleft()
                if len(hits) >= max_calls:
                    return jsonify(error="Too many requests. Please slow down and try again shortly."), 429
                hits.append(now)
            return fn(*a, **kw)
        return wrapped
    return decorator


# --------------------------------------------------------------------------
# Auth
# --------------------------------------------------------------------------
def login_required(fn):
    @wraps(fn)
    def wrapped(*a, **kw):
        if AUTH_ENABLED and not session.get("authed"):
            if request.path.startswith("/api/"):
                return jsonify(error="Not authenticated."), 401
            return redirect(url_for("login", next=request.path))
        return fn(*a, **kw)
    return wrapped


@app.get("/login")
def login():
    if not AUTH_ENABLED:
        return redirect(url_for("index"))
    return render_template("login.html", error=None)


@app.post("/login")
@rate_limited(max_calls=10, period=60)
def login_post():
    if not AUTH_ENABLED:
        return redirect(url_for("index"))
    username = request.form.get("username", "")
    password = request.form.get("password", "")
    if secrets.compare_digest(username, DASHBOARD_USERNAME) and secrets.compare_digest(password, DASHBOARD_PASSWORD):
        session["authed"] = True
        return redirect(safe_next(request.args.get("next")))
    return render_template("login.html", error="Incorrect username or password."), 401


@app.post("/logout")
def logout():
    session.pop("authed", None)
    return redirect(url_for("login") if AUTH_ENABLED else url_for("index"))


# --------------------------------------------------------------------------
# TXT account import parsing
#   email:password
#   email:password:host
#   email:password:host:port
#   email:password:host:port:ssl(true/false)
#   '#' starts a comment; blank lines are ignored
#
# Passwords may contain ':'. The optional fields are read from the END of the
# line, and only when they really look like a server name, port or SSL flag.
# Problem messages never quote the line, because it may contain a password.
# --------------------------------------------------------------------------
_EMAIL_RE = re.compile(r"[^\s@,;|]+@[^\s@,;|]+")
_HOST_RE = re.compile(
    r"localhost|\d{1,3}(?:\.\d{1,3}){3}|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
)
_SSL_WORDS = {"", "true", "false", "1", "0", "yes", "no"}


def split_account_fields(rest: str) -> tuple[str, str, str, str]:
    """Split "password[:host[:port[:ssl]]]". Raises ValueError for a bad port."""
    f = rest.split(":")
    n = len(f)

    def is_host(value: str) -> bool:
        return bool(_HOST_RE.fullmatch(value.strip()))

    def is_port(value: str) -> bool:
        return value.strip() == "" or value.strip().isdecimal()

    def host_or_blank(value: str) -> bool:
        return value.strip() == "" or is_host(value)

    if n >= 4 and host_or_blank(f[-3]) and is_port(f[-2]) and (
        f[-1].strip().lower() in _SSL_WORDS or (is_host(f[-3]) and f[-2].strip().isdecimal())
    ):
        return ":".join(f[:-3]), f[-3].strip(), f[-2].strip(), f[-1].strip()
    if n >= 3 and host_or_blank(f[-2]) and is_port(f[-1]):
        return ":".join(f[:-2]), f[-2].strip(), f[-1].strip(), ""
    if n >= 2 and is_host(f[-1]):
        return ":".join(f[:-1]), f[-1].strip(), "", ""
    if n == 2 and f[-1].strip() == "":
        return f[0], "", "", ""
    if (n >= 3 and is_host(f[-2])) or (
        n >= 4 and is_host(f[-3]) and f[-1].strip().lower() in _SSL_WORDS
    ):
        raise ValueError("the port is not a number")
    return rest, "", "", ""


def parse_accounts_txt(text: str) -> tuple[list[Account], list[str]]:
    accounts: list[Account] = []
    problems: list[str] = []
    seen: dict[tuple[str, str, int], int] = {}
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        email, separator, rest = line.partition(":")
        if not separator:
            problems.append(f"Line {lineno}: expected email:password")
            continue
        email = email.strip()
        if not _EMAIL_RE.fullmatch(email):
            problems.append(f"Line {lineno}: the first field is not a valid email address")
            continue
        try:
            password, host, port_text, ssl_text = split_account_fields(rest)
        except ValueError as exc:
            problems.append(f"Line {lineno}: {exc}")
            continue
        if not password:
            problems.append(f"Line {lineno}: missing password for {email}")
            continue
        host = host or discover_imap_host(email)
        if not host:
            problems.append(f"Line {lineno}: no IMAP server known for {email} (add it as a 3rd field)")
            continue
        port = int(port_text) if port_text else 993
        if not 0 < port < 65536:
            problems.append(f"Line {lineno}: the port must be between 1 and 65535")
            continue
        ssl_flag = ssl_text.lower() not in ("false", "0", "no")
        # The same mailbox twice would be added twice into the combined totals.
        key = (email.lower(), host.lower(), port)
        if key in seen:
            problems.append(f"Line {lineno}: same mailbox as line {seen[key]}, so it is counted once")
            continue
        seen[key] = lineno
        accounts.append(Account(name=email, host=host, username=email, password=password, port=port, ssl=ssl_flag))
    return accounts, problems


# --------------------------------------------------------------------------
# Job manager: one batch job at a time, processed by a background thread.
# --------------------------------------------------------------------------
class JobManager:
    def __init__(self):
        self.lock = threading.RLock()
        self._ids = count(1)
        self.imported: list[Account] = []
        self.imported_meta = {"filename": None, "size": 0, "count": 0, "problems": []}
        self.job: dict | None = None
        self.logs: deque = deque(maxlen=500)

    def log(self, level: str, message: str):
        with self.lock:
            self.logs.appendleft({
                "time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
                "level": level,
                "message": message,
            })

    def import_accounts(self, accounts: list[Account], problems: list[str], filename: str, size: int):
        with self.lock:
            self.imported = accounts
            self.imported_meta = {"filename": filename, "size": size, "count": len(accounts), "problems": problems}
        self.log("info", f"Imported {len(accounts)} account(s) from {filename}" + (f" ({len(problems)} line(s) skipped)" if problems else ""))

    def imported_preview(self):
        with self.lock:
            return [{"name": a.name, "username": mask(a.username), "host": a.host, "provider": provider_for(a.host)} for a in self.imported]

    def start(self, workers: int, timeout: float, retries: int) -> int:
        with self.lock:
            if self.job and self.job["status"] == "running":
                raise RuntimeError("A job is already running.")
            if not self.imported:
                raise RuntimeError("Import a TXT file of accounts first.")
            accounts = list(self.imported)
            job_id = next(self._ids)
            self.job = {
                "id": job_id,
                "status": "running",
                "paused": False,
                "total": len(accounts),
                "processed": 0,
                "success": 0,
                "failed": 0,
                "inbox_total": 0,
                "unread_total": 0,
                "current": None,
                "results": [],
                "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "finished_at": None,
                "pause_event": threading.Event(),
                "cancel_event": threading.Event(),
            }
            self.job["pause_event"].set()
        threading.Thread(target=self._run, args=(job_id, accounts, workers, timeout, retries), daemon=True).start()
        self.log("info", f"Started job #{job_id} \u2014 {len(accounts)} account(s), {workers} worker(s)")
        return job_id

    def _run(self, job_id, accounts, workers, timeout, retries):
        job = self.job
        redact = Redact([a.password for a in accounts])

        def process(acc: Account):
            job["pause_event"].wait()
            if job["cancel_event"].is_set():
                return
            with self.lock:
                job["current"] = mask(acc.username)
            started = time.monotonic()
            result = check(acc, timeout=timeout, retries=retries, redact=redact)
            elapsed_ms = round((time.monotonic() - started) * 1000)
            with self.lock:
                job["processed"] += 1
                row = {
                    "email": acc.username,
                    "provider": provider_for(acc.host),
                    "processing_time_ms": elapsed_ms,
                    "checked_at": utc_now(),
                }
                if result.ok:
                    job["success"] += 1
                    job["inbox_total"] += result.total or 0
                    job["unread_total"] += result.unread or 0
                    row.update(status="ok", total=result.total, unread=result.unread, error="")
                else:
                    job["failed"] += 1
                    row.update(status="failed", total=None, unread=None, error=result.error)
                job["results"].append(row)
            self.log(
                "success" if result.ok else "error",
                f"{mask(acc.username)}: {result.total} messages, {result.unread} unread" if result.ok else f"{mask(acc.username)}: {result.error}",
            )

        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(accounts)))) as pool:
            list(pool.map(process, accounts))

        with self.lock:
            job["status"] = "cancelled" if job["cancel_event"].is_set() else "completed"
            job["current"] = None
            job["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.log("info", f"Job #{job_id} finished: {job['success']} ok, {job['failed']} failed, {job['processed']} total")

    def pause(self):
        with self.lock:
            if not self.job or self.job["status"] != "running":
                raise RuntimeError("No job is currently running.")
            self.job["paused"] = True
            self.job["pause_event"].clear()
        self.log("warning", f"Job #{self.job['id']} paused")

    def resume(self):
        with self.lock:
            if not self.job or not self.job["paused"]:
                raise RuntimeError("No job is currently paused.")
            self.job["paused"] = False
            self.job["pause_event"].set()
        self.log("info", f"Job #{self.job['id']} resumed")

    def cancel(self):
        with self.lock:
            if not self.job or self.job["status"] != "running":
                raise RuntimeError("No job is currently running.")
            self.job["cancel_event"].set()
            self.job["pause_event"].set()
        self.log("warning", f"Job #{self.job['id']} cancellation requested")

    def snapshot(self) -> dict:
        with self.lock:
            if not self.job:
                return {"status": "idle"}
            j = self.job
            return {
                "id": j["id"], "status": j["status"], "paused": j["paused"],
                "total": j["total"], "processed": j["processed"],
                "success": j["success"], "failed": j["failed"],
                "inbox_total": j["inbox_total"], "unread_total": j["unread_total"],
                "current": j["current"], "started_at": j["started_at"], "finished_at": j["finished_at"],
            }

    def results(self, q: str, status: str, page: int, page_size: int):
        with self.lock:
            rows = list(self.job["results"]) if self.job else []
        if q:
            ql = q.lower()
            rows = [r for r in rows if ql in r["email"].lower() or ql in (r.get("error") or "").lower() or ql in r["provider"].lower()]
        if status and status != "all":
            rows = [r for r in rows if r["status"] == status]
        rows = list(reversed(rows))
        total = len(rows)
        start = max(0, (page - 1) * page_size)
        page_rows = rows[start:start + page_size]
        return page_rows, total


jobs = JobManager()


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------
@app.get("/")
@login_required
def index():
    return render_template("index.html", auth_enabled=AUTH_ENABLED)


# --------------------------------------------------------------------------
# Quick ad hoc single-account check (preserves the original app's behaviour:
# credentials are used for one request only and are never stored or logged).
# --------------------------------------------------------------------------
@app.post("/api/check")
@login_required
@rate_limited(max_calls=12, period=60)
def api_check():
    payload = request.get_json(silent=True) or {}
    email_address = str(payload.get("email", "")).strip()
    password = str(payload.get("password", ""))
    custom_host = str(payload.get("host", "")).strip()

    if not email_address or "@" not in email_address or not password:
        return jsonify(error="Enter a valid email address and password."), 400

    host = custom_host or discover_imap_host(email_address)
    if not host:
        return jsonify(error="IMAP server not recognized. Enter your provider's IMAP server in the optional field."), 400
    if host in {"127.0.0.1", "localhost"}:
        return jsonify(error="This provider needs its own local mail bridge, which cannot run on this hosted server."), 400

    account = Account(name=email_address, host=host, username=email_address, password=password, port=993, ssl=True)
    result = check(account, timeout=15, retries=0, redact=Redact([password]))
    if not result.ok:
        return jsonify(error=result.error), 400

    return jsonify(
        email=email_address, provider=provider_for(host),
        total=result.total, unread=result.unread, status="ok",
        checked_at=utc_now(),
    )


# Backward-compatible alias for the old endpoint name.
@app.post("/check")
def legacy_check():
    return api_check()


# --------------------------------------------------------------------------
# Bulk import + batch processing
# --------------------------------------------------------------------------
@app.post("/api/accounts/import")
@login_required
@rate_limited(max_calls=10, period=60)
def api_import():
    if "file" not in request.files:
        return jsonify(error="No file uploaded."), 400
    f = request.files["file"]
    if not f.filename:
        return jsonify(error="No file selected."), 400
    raw = f.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return jsonify(error="File must be plain UTF-8 text."), 400
    accounts, problems = parse_accounts_txt(text)
    if not accounts:
        return jsonify(error="No valid accounts found in that file.", problems=problems), 400
    jobs.import_accounts(accounts, problems, f.filename, len(raw))
    return jsonify(
        filename=f.filename, size=len(raw), count=len(accounts),
        problems=problems, preview=jobs.imported_preview()[:50],
    )


@app.get("/api/accounts")
@login_required
def api_accounts():
    return jsonify(meta=jobs.imported_meta, preview=jobs.imported_preview()[:50])


@app.post("/api/jobs")
@login_required
@rate_limited(max_calls=6, period=60)
def api_start_job():
    payload = request.get_json(silent=True) or {}
    try:
        workers = max(1, min(int(payload.get("workers", 5) or 5), 20))
        timeout = max(3.0, min(float(payload.get("timeout", 20) or 20), 60.0))
        retries = max(0, min(int(payload.get("retries", 1) or 0), 3))
    except (TypeError, ValueError, OverflowError):
        return jsonify(error="Workers, timeout and retries must be numbers."), 400
    try:
        job_id = jobs.start(workers, timeout, retries)
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 409
    return jsonify(job_id=job_id)


@app.post("/api/jobs/pause")
@login_required
def api_pause():
    try:
        jobs.pause()
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 409
    return jsonify(ok=True)


@app.post("/api/jobs/resume")
@login_required
def api_resume():
    try:
        jobs.resume()
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 409
    return jsonify(ok=True)


@app.post("/api/jobs/cancel")
@login_required
def api_cancel():
    try:
        jobs.cancel()
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 409
    return jsonify(ok=True)


@app.get("/api/jobs/current")
@login_required
def api_job_current():
    return jsonify(jobs.snapshot())


@app.get("/api/results")
@login_required
def api_results():
    q = request.args.get("q", "")
    status = request.args.get("status", "all")
    try:
        page = max(1, int(request.args.get("page", 1) or 1))
        page_size = max(1, min(int(request.args.get("page_size", 10) or 10), 100))
    except ValueError:
        return jsonify(error="Page numbers must be whole numbers."), 400
    rows, total = jobs.results(q, status, page, page_size)
    return jsonify(rows=rows, total=total, page=page, page_size=page_size)


@app.get("/api/results/export")
@login_required
def api_export():
    rows, _ = jobs.results("", "all", 1, 1_000_000)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["email", "provider", "status", "total", "unread", "processing_time_ms", "error", "checked_at"])
    for r in rows:
        # A real count of 0 must be written as 0; only a failed check is left blank.
        writer.writerow([
            r["email"], r["provider"], r["status"],
            "" if r.get("total") is None else r["total"],
            "" if r.get("unread") is None else r["unread"],
            r["processing_time_ms"], r.get("error") or "", r.get("checked_at", ""),
        ])
    data = buf.getvalue().encode("utf-8")
    return send_file(
        io.BytesIO(data), mimetype="text/plain", as_attachment=True,
        download_name=f"inbox-results-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.txt",
    )


@app.get("/api/logs")
@login_required
def api_logs():
    with jobs.lock:
        return jsonify(logs=list(jobs.logs)[:200])


if __name__ == "__main__":
    app.run(debug=True)
