# InboxPulse — Mailbox Inbox Counter

A premium dark-luxury dashboard for checking IMAP INBOX message counts across
many accounts, plus the original lightweight scheduled CLI/report.

## What's here

- **`mailbox_checker.py`** — the core IMAP logic (unchanged behaviour): `Account`,
  `Result`, `check()`, `fetch_counts()`, `discover_imap_host()`, password
  redaction, and the CLI's static-report generator.
- **`check_inboxes.py`** — CLI entry point. Same invocation as before:
  `python check_inboxes.py --config accounts.json --output report.html`.
  This is what the scheduled GitHub Action (`.github/workflows/check.yml`)
  runs; it is untouched.
- **`app.py`** — the interactive dashboard: Flask routes, login, rate
  limiting, TXT import, and the background batch-processing job manager
  (start/pause/resume/cancel).
- **`templates/`, `static/`** — the dashboard's HTML/CSS/JS.

## Running locally

```bash
pip install -r requirements.txt
python app.py        # dev server at http://127.0.0.1:5000
```

## Deploying on Render

- Start command (`Procfile`, already set): `gunicorn -w 1 --threads 8 --timeout 120 app:app`
- **Use exactly one worker process.** Batch job state and the activity log
  live in this process's memory; a second worker process can't see jobs
  started on the first one. `--threads 8` still gives you concurrency for
  serving requests while a job's background thread runs.
- Environment variables:
  - `SECRET_KEY` — set this in production (Flask session signing key).
    Without it, a random key is generated at startup, which logs everyone
    out on every restart.
  - `DASHBOARD_USERNAME`, `DASHBOARD_PASSWORD` — set both to require login
    before the dashboard and its API can be used. **Strongly recommended**
    before deploying publicly, since the dashboard can trigger real IMAP
    logins. If unset, the app runs without a login wall and shows a warning
    in Settings.
  - `ACCOUNTS_JSON` — only used by the CLI/GitHub Action, unrelated to the
    web dashboard's own TXT import.

## Using the dashboard

1. **Import Accounts** — drag & drop (or browse to) a `.txt` file, one
   account per line: `email:password`, optionally `:host`, `:port`, `:ssl`.
   See `accounts.example.txt`. Invalid lines are reported and skipped; valid
   ones are parsed and held in memory only (never written to disk).
2. **Check Mailboxes** — set workers/timeout/retries and click **Start
   Processing**. Watch live progress, pause/resume, or cancel. A **Quick
   single check** widget is also here for the original one-off, nothing-
   stored check.
3. **Results** — search/filter the table, page through it, or **Export TXT**.
4. **Activity Logs** — a running feed of job lifecycle and per-account
   events. Emails are masked in the log (e.g. `jo***@gmail.com`); the
   Results table itself shows full addresses since that's the data you
   asked to see there.
5. **Settings** — the color theme (10 palettes), default workers/timeout/retries, an email-masking toggle
   for Results.

## Security notes

- Passwords are **never** written to disk, logged, or included in the
  activity log or exported file — only email, provider, status, counts and
  timing are exported.
- The quick single check's password is used for that one request only, as
  before.
- A simple in-memory, per-IP rate limiter guards the check/import/job
  endpoints against abuse. It resets if the process restarts.
- Only check mailboxes you're authorized to access.
