# InboxPulse — Mailbox Inbox Counter

A bright, one-page dashboard for checking IMAP INBOX message counts across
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

- **Blueprint:** push to GitHub, then choose New > Blueprint in Render. `render.yaml`
  sets the build and start commands and asks for your dashboard login.
- **Existing web service:** set the start command in Render's settings to
  `gunicorn -w 1 --threads 8 --timeout 120 app:app` (same as the `Procfile`).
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
    on the page.
  - `ACCOUNTS_JSON` — only used by the CLI/GitHub Action, unrelated to the
    web dashboard's own TXT import.

## Using the dashboard

One page, three sections, and ten color themes in the header.

1. **Add accounts**: upload a `.txt` file, one account per line, `email:password`
   with optional `:host:port:ssl` (see `accounts.example.txt`). Passwords may
   contain `:`. A password that ends in something shaped like a server name
   (for example `abc:my.host`) is ambiguous, so add the real server after it.
   A duplicated mailbox is counted once. "Check one mailbox" does a one-off,
   nothing-stored check.
2. **Check inboxes**: start, pause, resume or cancel, with live progress.
   Speed, timeout and retries are under "Speed and retries".
3. **Results**: totals, search, filters, address masking, `checked_at` (UTC),
   **Export TXT** (comma-separated, `checked_at` is the last column) and the
   activity log.

## About the counts

Counts come from IMAP `STATUS INBOX (MESSAGES UNSEEN)`; nothing is opened or
marked as read. Only the INBOX folder is counted, as individual messages (not
conversations). A failed check shows no number, and the combined total says when
it is partial.

Gmail, Yahoo and iCloud need an app password. Microsoft accounts (Outlook,
Hotmail, Live) often refuse password logins over IMAP because Microsoft expects
OAuth, which this app does not support.

## Security notes

- Passwords are never written to disk, logged, or exported.
- Results and imported accounts are shared by everyone who can open the
  dashboard, so set a login before deploying.
- A simple per-IP rate limiter guards login, check, import and job routes.
- Only check mailboxes you are authorized to access.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests run the real Flask routes and checking code against a local IMAP
server (`tests/fake_imap.py`). They need the `openssl` command.
