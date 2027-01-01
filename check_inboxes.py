#!/usr/bin/env python3
"""Count total and unread INBOX messages for several IMAP accounts (IMAP STATUS)."""
from __future__ import annotations

import argparse
import base64
import html
import imaplib
import json
import logging
import os
import re
import ssl
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.table import Table
from flask import Flask, request, jsonify

log = logging.getLogger("inbox-check")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Account:
    name: str
    host: str
    username: str
    password: str = field(repr=False)
    port: int = 993
    ssl: bool = True  # False = STARTTLS (never plain text)


@dataclass
class Result:
    name: str
    username: str
    total: int | None = None
    unread: int | None = None
    error: str = ""
    attempts: int = 0

    @property
    def ok(self) -> bool:
        return not self.error


class Redact(logging.Formatter):
    """Removes every known password from log lines, tracebacks included."""

    def __init__(self, secrets: list[str]):
        super().__init__("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
        self.secrets = sorted(filter(None, secrets), key=len, reverse=True)

    def clean(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, "***")
        return text

    def format(self, record: logging.LogRecord) -> str:
        return self.clean(super().format(record))


def load_accounts(path: Path) -> list[Account]:
    raw = os.environ.get("ACCOUNTS_JSON", "").strip()
    source = "ACCOUNTS_JSON"
    if not raw:
        source = str(path)
        try:
            raw = path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise ConfigError(f"ACCOUNTS_JSON is empty and {path} can't be read: {exc.strerror}") from None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Invalid JSON in {source}, line {exc.lineno}, column {exc.colno}") from None
    if not isinstance(data, list) or not data:
        raise ConfigError(f"{source} must contain a non-empty JSON list")

    accounts = []
    for i, item in enumerate(data, 1):
        if not isinstance(item, dict):
            raise ConfigError(f"Account #{i} is not an object")
        missing = [k for k in ("host", "username", "password") if not item.get(k)]
        if missing:
            raise ConfigError(f"Account #{i} is missing: {', '.join(missing)}")
        use_ssl = item.get("ssl", True)
        if not isinstance(use_ssl, bool):
            raise ConfigError(f"Account #{i}: 'ssl' must be true or false")
        try:
            port = int(item.get("port", 993 if use_ssl else 143))
        except (TypeError, ValueError):
            raise ConfigError(f"Account #{i}: 'port' must be a number") from None
        accounts.append(Account(
            name=str(item.get("name") or item["username"]),
            host=str(item["host"]),
            username=str(item["username"]),
            password=str(item["password"]),
            port=port,
            ssl=use_ssl,
        ))
    return accounts


def fetch_counts(acc: Account, timeout: float) -> tuple[int, int]:
    """One connection, one IMAP STATUS. Nothing is selected or marked as read."""
    context = ssl.create_default_context()
    if acc.ssl:
        conn = imaplib.IMAP4_SSL(acc.host, acc.port, ssl_context=context, timeout=timeout)
    else:
        conn = imaplib.IMAP4(acc.host, acc.port, timeout=timeout)
    try:
        if not acc.ssl:
            conn.starttls(ssl_context=context)
        try:
            conn.login(acc.username, acc.password)
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error as exc:
            if "UNAVAILABLE" in str(exc).upper():  # temporary server problem
                raise
            raise PermissionError(f"Login refused: {exc}") from None
        status, data = conn.status("INBOX", "(MESSAGES UNSEEN)")
        reply = b" ".join(x for x in data if isinstance(x, bytes))
        total = re.search(rb"MESSAGES (\d+)", reply)
        unread = re.search(rb"UNSEEN (\d+)", reply)
        if status != "OK" or not total or not unread:
            raise imaplib.IMAP4.error(f"Unexpected STATUS reply: {status} {reply[:120]!r}")
        return int(total[1]), int(unread[1])
    finally:
        try:
            conn.logout()
        except Exception:  # the connection may already be dead
            pass


def check(acc: Account, timeout: float, retries: int, redact: Redact) -> Result:
    result = Result(acc.name, acc.username)
    for attempt in range(1, retries + 2):
        result.attempts = attempt
        retry = False
        try:
            result.total, result.unread = fetch_counts(acc, timeout)
            result.error = ""
            log.info("%s: %d messages, %d unread", acc.name, result.total, result.unread)
            return result
        except PermissionError as exc:  # retrying a bad password can lock the account
            result.error = str(exc)
        except UnicodeError:
            result.error = "Username or password has non-ASCII characters (unsupported by LOGIN)"
        except ssl.SSLCertVerificationError as exc:
            result.error = f"TLS certificate rejected: {exc.verify_message}"
        except TimeoutError:
            result.error, retry = f"Timeout after {timeout:g}s", True
        except (OSError, imaplib.IMAP4.error) as exc:
            result.error, retry = f"{type(exc).__name__}: {exc}", True
        except Exception as exc:  # one broken account must not stop the others
            result.error = f"Unexpected {type(exc).__name__}: {exc}"
        result.error = redact.clean(result.error)
        if not retry or attempt > retries:
            break
        log.warning("%s: attempt %d failed (%s), retrying", acc.name, attempt, result.error)
        time.sleep(2 ** (attempt - 1))
    log.error("%s: %s", acc.name, result.error)
    return result


def mask(address: str) -> str:
    user, sep, domain = address.partition("@")
    return f"{user[:2]}***{sep}{domain}"


def print_console(results: list[Result]) -> None:
    console = Console()
    table = Table(title="📬 INBOX summary", header_style="bold cyan")
    for column, justify in (("", "center"), ("Account", "left"), ("User", "left"),
                            ("Total", "right"), ("Unread", "right"), ("Details", "left")):
        table.add_column(column, justify=justify, overflow="fold")
    for r in results:
        icon = "❌" if not r.ok else "📩" if r.unread else "✅"
        table.add_row(
            icon, escape(r.name), escape(r.username),
            str(r.total) if r.ok else "-",
            f"[bold yellow]{r.unread}[/]" if r.ok else "-",
            f"[red]{escape(r.error)}[/]" if r.error else "[green]OK[/]",
        )
    console.print(table)
    good = [r for r in results if r.ok]
    console.print(f"[bold]Accounts:[/] {len(results)}  [bold]Total:[/] {sum(r.total for r in good)}  "
                  f"[bold yellow]Unread:[/] {sum(r.unread for r in good)}  "
                  f"[bold red]Errors:[/] {len(results) - len(good)}")


PAGE = """<!doctype html>
<html lang="en" dir="ltr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mailbox report</title>
<style>
:root{color-scheme:dark;--ink:#eef0ff;--muted:#a5abd0;--line:#ffffff1f;--panel:#ffffff0d;
--amber:#ffc368;--mint:#6fe3bd;--rose:#ff8095}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;color:var(--ink);font-family:system-ui,"Segoe UI",Tahoma,sans-serif;
background:#08080a;--a:#ffd978;--b:#b9772a;--hue:0deg;--sat:1}
body::before{content:"";position:fixed;inset:0;z-index:-1;background:__BG__ #08080a;
filter:hue-rotate(var(--hue)) saturate(var(--sat)) brightness(1.15)}
.status{position:absolute;top:14px;right:16px;padding:7px 16px;border-radius:999px;font-weight:600;font-size:.9rem;
color:#3dff9a;background:#0d3b2499;border:1px solid #3dff9a80;box-shadow:0 0 16px #3dff9a40}
.status.off{color:var(--rose);background:#3b0d1899;border-color:var(--rose);box-shadow:none}
.swatches{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 22px}
.swatches button{width:34px;height:34px;padding:0;cursor:pointer;border-radius:50%;border:2px solid #fff;
background:linear-gradient(135deg,var(--c1) 50%,var(--c2) 50%);transition:transform .15s}
.swatches button:hover{transform:scale(1.12)}
.swatches button[aria-pressed="true"]{box-shadow:0 0 0 3px var(--c1),0 0 18px var(--c1)}
.swatches button:focus-visible{outline:2px solid #fff;outline-offset:4px}
h1,th{color:var(--a)}
.card,.wrap,input{border-color:color-mix(in srgb,var(--a) 38%,transparent)}
.card{box-shadow:inset 0 3px 0 var(--b),0 8px 28px color-mix(in srgb,var(--a) 14%,transparent)}
main{max-width:980px;margin:auto;padding:64px 18px 40px}
h1{margin:0;font-size:2rem}
.time{color:var(--muted);margin:6px 0 28px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}
.entry{margin:22px 0 8px;padding:18px;border:1px solid var(--line);border-radius:16px;background:var(--panel)}
.entry h2{margin:0 0 14px;color:var(--a);font-size:1.15rem}
#mailbox-form{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;align-items:end}
#mailbox-form label{display:block;color:var(--muted);font-size:.9rem}
#mailbox-form input{margin:6px 0 0}
#mailbox-form button{padding:13px 16px;border:0;border-radius:12px;background:var(--a);color:#151515;font:inherit;font-weight:700;cursor:pointer}
#mailbox-form button:disabled{opacity:.6;cursor:wait}
#form-status{grid-column:1/-1;margin:0;color:var(--a)}
.privacy{margin:10px 0 0;color:var(--muted);font-size:.8rem}
.card{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:18px}
.card b{display:block;font-size:2.4rem;font-variant-numeric:tabular-nums}
.card span{color:var(--muted)}
.unread b{color:var(--a)} .errors b{color:var(--rose)}
input{width:100%;margin:6px 0 12px;padding:13px 16px;border-radius:12px;border:1px solid var(--line);
background:var(--panel);color:var(--ink);font:inherit}
input:focus-visible{outline:2px solid var(--a)}
.wrap{overflow-x:auto;border:1px solid var(--line);border-radius:16px;background:var(--panel)}
table{width:100%;border-collapse:collapse;min-width:640px}
th,td{padding:13px 16px;text-align:start;border-bottom:1px solid var(--line)}
th{color:var(--muted);font-weight:600}
tr:last-child td{border-bottom:0}
.num{font-variant-numeric:tabular-nums}
.ok{color:var(--mint)} .bad{color:var(--rose)}
#empty{padding:20px;text-align:center;color:var(--muted)}
@media(max-width:600px){main{padding-top:58px}.status{font-size:.75rem;right:8px;top:8px}}
</style>
</head>
<body>
__STATUS__
<main>
<nav class="swatches" aria-label="Color theme"></nav>
<h1>📬 Mailbox report</h1>
<p class="time">Last check: <bdi>__TIME__</bdi></p>
<section class="entry">
  <h2>Add mailbox</h2>
  <form id="mailbox-form">
    <label>Email address<input name="email" type="email" autocomplete="username" required placeholder="you@example.com"></label>
    <label>Password / app password<input name="password" type="password" autocomplete="current-password" required placeholder="Use an app password when your provider requires one"></label>
    <label>IMAP server (optional)<input name="host" type="text" placeholder="Leave blank for supported providers"></label>
    <button id="check-btn" type="submit">Check inbox</button>
    <p id="form-status" role="status" aria-live="polite"></p>
  </form>
  <p class="privacy">Credentials are used for this check only and are not saved by this app. Use this only for mailboxes you are authorized to access.</p>
</section>
<section class="cards" id="summary-cards">__CARDS__</section>
<input id="q" type="search" placeholder="Search accounts or errors…" aria-label="Search">
<div class="wrap">
<table>
<thead><tr><th>Account</th><th>User</th><th>Total</th><th>Unread</th><th>Status</th></tr></thead>
<tbody>__ROWS__</tbody>
</table>
<div id="empty" hidden>No accounts match your search.</div>
</div>
</main>
<script>
// name, light color, deep color, background hue shift, background saturation
const themes=[["Gold","#ffd978","#b9772a",0,1],["Emerald","#3dffb0","#00875f",110,1.4],
["Sapphire","#5cb8ff","#1d3fe0",180,1.6],["Violet","#c49bff","#5b16d6",230,1.5],
["Magenta","#ff6ad5","#a3128f",275,1.5],["Ruby","#ff6b7d","#b0002e",315,1.8],
["Turquoise","#2ffff0","#ff2e93",140,1.5],["Sunset","#ffa13d","#e0182d",-20,1.8],
["Silver","#eef2ff","#68779b",0,0]];
const nav=document.querySelector(".swatches");
function apply(i){
  const [,a,b,hue,sat]=themes[i], st=document.body.style;
  st.setProperty("--a",a);st.setProperty("--b",b);st.setProperty("--hue",hue+"deg");st.setProperty("--sat",sat);
  [...nav.children].forEach((el,k)=>el.setAttribute("aria-pressed",k===i));
  try{localStorage.setItem("theme",themes[i][0]);}catch(e){}
}
themes.forEach(([name,a,b],i)=>{
  const el=document.createElement("button");
  el.type="button";el.title=name;el.setAttribute("aria-label",name);
  el.style.setProperty("--c1",a);el.style.setProperty("--c2",b);
  el.onclick=()=>apply(i);nav.append(el);
});
let saved=null;
try{saved=localStorage.getItem("theme");}catch(e){}
apply(Math.max(0,themes.findIndex(t=>t[0]===saved)));
const rows=[...document.querySelectorAll("tbody tr")];
document.getElementById("q").addEventListener("input",e=>{
  const q=e.target.value.trim().toLowerCase();
  let shown=0;
  rows.forEach(r=>{r.hidden=!r.textContent.toLowerCase().includes(q);if(!r.hidden)shown++;});
  document.getElementById("empty").hidden=shown>0;
});
const form=document.getElementById("mailbox-form");
form.addEventListener("submit",async e=>{
  e.preventDefault();
  const button=document.getElementById("check-btn");
  const status=document.getElementById("form-status");
  const data=Object.fromEntries(new FormData(form).entries());
  button.disabled=true; status.textContent="Connecting to mailbox…";
  try{
    const response=await fetch("/check",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
    const result=await response.json();
    if(!response.ok) throw new Error(result.error||"Check failed");
    const tbody=document.querySelector("tbody");
    const tr=document.createElement("tr");
    [result.name,result.username,String(result.total),String(result.unread),result.status].forEach((value,i)=>{
      const td=document.createElement("td");
      td.textContent=value;
      if(i===4) td.className="ok";
      tr.append(td);
    });
    tbody.prepend(tr);
    const rowsNow=[...tbody.querySelectorAll("tr")];
    const successful=rowsNow.filter(row=>row.cells.length===5 && row.cells[4].classList.contains("ok"));
    const total=successful.reduce((sum,row)=>sum+(Number(row.cells[2].textContent)||0),0);
    const unread=successful.reduce((sum,row)=>sum+(Number(row.cells[3].textContent)||0),0);
    document.querySelector("#summary-cards").innerHTML=
      `<div class="card"><b>${rowsNow.length}</b><span>Accounts</span></div>`+
      `<div class="card"><b>${total}</b><span>Total emails</span></div>`+
      `<div class="card unread"><b>${unread}</b><span>Unread</span></div>`+
      `<div class="card errors"><b>${rowsNow.length-successful.length}</b><span>Errors</span></div>`;
    status.textContent="Inbox checked successfully.";
    form.elements.password.value="";
    document.getElementById("q").dispatchEvent(new Event("input"));
  }catch(err){status.textContent=err.message;}
  finally{button.disabled=false;}
});
</script>
</body>
</html>
"""


def background() -> str:
    """background.jpg (next to this script) is embedded, so the report works offline."""
    try:
        data = base64.b64encode(Path(__file__).with_name("background.jpg").read_bytes()).decode()
    except OSError:
        log.warning("background.jpg not found, using a plain background")
        return ""
    return f'url("data:image/jpeg;base64,{data}") center/cover'


def write_report(results: list[Result], path: Path) -> None:
    good = [r for r in results if r.ok]
    cards = "".join(
        f'<div class="card {css}"><b>{value}</b><span>{label}</span></div>'
        for css, value, label in (
            ("", len(results), "Accounts"),
            ("", sum(r.total for r in good), "Total emails"),
            ("unread", sum(r.unread for r in good), "Unread"),
            ("errors", len(results) - len(good), "Errors"),
        )
    )
    esc = html.escape
    rows = "".join(
        f'<tr><td><bdi>{esc(r.name)}</bdi></td><td><bdi>{esc(r.username)}</bdi></td>'
        f'<td class="num">{r.total if r.ok else "-"}</td><td class="num">{r.unread if r.ok else "-"}</td>'
        + (f'<td class="ok">✅ OK</td></tr>' if r.ok
           else f'<td class="bad">❌ <bdi>{esc(r.error)}</bdi></td></tr>')
        for r in results
    )
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    # Green as long as at least one account answered at the last check.
    status = ('<div class="status">● System Online</div>' if good
              else '<div class="status off">● System Offline</div>')
    # Rows go in last so that account text can never be treated as a placeholder.
    page = PAGE.replace("__BG__", background()).replace("__STATUS__", status).replace("__TIME__", now).replace("__CARDS__", cards).replace("__ROWS__", rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Count INBOX messages over IMAP")
    parser.add_argument("--config", type=Path, default=Path("accounts.json"))
    parser.add_argument("--output", type=Path, default=Path("report.html"))
    parser.add_argument("--workers", type=int, default=5, help="max parallel threads")
    parser.add_argument("--timeout", type=float, default=20, help="seconds per network operation")
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--mask", action="store_true", help="hide most of each address in outputs")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    if args.workers < 1 or args.timeout <= 0 or args.retries < 0:
        parser.error("--workers >= 1, --timeout > 0 and --retries >= 0 are required")

    handler = logging.StreamHandler()
    redact = Redact([])
    handler.setFormatter(redact)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, handlers=[handler])

    try:
        accounts = load_accounts(args.config)
    except ConfigError as exc:
        log.error("%s", exc)
        return 2
    redact.secrets = sorted({a.password for a in accounts}, key=len, reverse=True)

    if args.mask:
        accounts = [a if a.name != a.username else
                    Account(mask(a.name), a.host, a.username, a.password, a.port, a.ssl)
                    for a in accounts]

    with ThreadPoolExecutor(max_workers=min(args.workers, len(accounts))) as pool:
        results = list(pool.map(lambda a: check(a, args.timeout, args.retries, redact), accounts))
    if args.mask:
        for r in results:
            r.error = r.error.replace(r.username, mask(r.username))
            r.username = mask(r.username)

    print_console(results)
    write_report(results, args.output)
    return 0 if all(r.ok for r in results) else 1



# Web app: credentials are accepted only for the duration of a single request.
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024


def discover_imap_host(address: str) -> str | None:
    domain = address.rsplit("@", 1)[-1].lower().strip()
    known = {
        "gmail.com": "imap.gmail.com",
        "googlemail.com": "imap.gmail.com",
        "yahoo.com": "imap.mail.yahoo.com",
        "ymail.com": "imap.mail.yahoo.com",
        "rocketmail.com": "imap.mail.yahoo.com",
        "outlook.com": "outlook.office365.com",
        "hotmail.com": "outlook.office365.com",
        "live.com": "outlook.office365.com",
        "msn.com": "outlook.office365.com",
        "icloud.com": "imap.mail.me.com",
        "me.com": "imap.mail.me.com",
        "mac.com": "imap.mail.me.com",
        "aol.com": "imap.aol.com",
        "zoho.com": "imap.zoho.com",
        "zohomail.com": "imap.zoho.com",
        "gmx.com": "imap.gmx.com",
        "gmx.net": "imap.gmx.net",
        "mail.com": "imap.mail.com",
        "fastmail.com": "imap.fastmail.com",
        "proton.me": "127.0.0.1",  # Proton Mail Bridge is local; not usable on Render.
        "protonmail.com": "127.0.0.1",
    }
    return known.get(domain)


@app.get("/")
def home():
    empty_cards = "".join(
        f'<div class="card {css}"><b>0</b><span>{label}</span></div>'
        for css, label in (("", "Accounts"), ("", "Total emails"),
                           ("unread", "Unread"), ("errors", "Errors"))
    )
    page = (PAGE.replace("__BG__", background())
                .replace("__STATUS__", '<div class="status">● System Online</div>')
                .replace("__TIME__", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
                .replace("__CARDS__", empty_cards)
                .replace("__ROWS__", ""))
    return page


@app.post("/check")
def web_check():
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

    account = Account(
        name=email_address,
        host=host,
        username=email_address,
        password=password,
        port=993,
        ssl=True,
    )
    # No retries for web submissions: repeated bad logins can lock an account.
    result = check(account, timeout=15, retries=0, redact=Redact([password]))
    if not result.ok:
        return jsonify(error=result.error), 400

    return jsonify(
        name=email_address,
        username=email_address,
        total=result.total,
        unread=result.unread,
        status="OK",
    )



if __name__ == "__main__":
    sys.exit(main())
