#!/usr/bin/env python3
"""CLI entry point: count total and unread INBOX messages for several IMAP
accounts (IMAP STATUS) and write a static HTML report.

This is what the scheduled GitHub Action runs. The checking logic itself now
lives in mailbox_checker.py, shared with the interactive dashboard in app.py.

For backward compatibility, `app` is re-exported here too, so a Render start
command of `gunicorn check_inboxes:app` (the old module name) keeps working.
The recommended start command going forward is `gunicorn app:app` -- see the
Procfile.
"""
import sys

from mailbox_checker import main

try:
    from app import app  # noqa: F401  (re-exported for `gunicorn check_inboxes:app`)
except Exception:  # pragma: no cover - CLI/CI usage never needs the Flask app
    app = None

if __name__ == "__main__":
    sys.exit(main())
