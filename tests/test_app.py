"""End-to-end tests: real Flask routes -> real mailbox_checker -> local IMAP server."""
import csv
import imaplib
import io
import re
import time
from datetime import datetime

import pytest

import app as web
import mailbox_checker
from fake_imap import PASSWORD, FakeIMAP, make_certificate


@pytest.fixture(scope="session")
def certs(tmp_path_factory):
    return make_certificate(tmp_path_factory.mktemp("certs"))


@pytest.fixture()
def imap(certs, monkeypatch):
    ca, cert, key = certs
    monkeypatch.setenv("SSL_CERT_FILE", ca)
    servers = FakeIMAP(cert, key), FakeIMAP(cert, key, implicit_tls=False)
    yield servers
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(web, "jobs", web.JobManager())
    monkeypatch.setattr(web, "AUTH_ENABLED", False)
    web._rate_hits.clear()
    return web.app.test_client()


def line(user, server, password=PASSWORD):
    ssl_field = "" if server.implicit_tls else ":false"
    return f"{user}@test.example:{password}:localhost:{server.port}{ssl_field}"


def upload(client, text):
    return client.post("/api/accounts/import", data={"file": (io.BytesIO(text.encode()), "accounts.txt")},
                       content_type="multipart/form-data")


def wait(client, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        snap = client.get("/api/jobs/current").get_json()
        if snap["status"] != "running":
            return snap
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def export(client):
    return list(csv.DictReader(io.StringIO(client.get("/api/results/export").data.decode())))


def run(client, text, **options):
    assert upload(client, text).status_code == 200
    assert client.post("/api/jobs", json={"retries": 1, "timeout": 5, **options}).status_code == 200
    return wait(client)


def test_exact_counts_errors_retries_and_export(client, imap):
    tls, starttls = imap
    users = ["m1234u56", "m0u0", "flaky", "busy", "badpass", "garbage"]
    snap = run(client, "\n".join([line(u, tls) for u in users] + [line("m5u1", starttls)]))

    assert (snap["status"], snap["processed"], snap["success"], snap["failed"]) == ("completed", 7, 5, 2)
    assert (snap["inbox_total"], snap["unread_total"]) == (1234 + 0 + 7 + 7 + 5, 56 + 0 + 2 + 2 + 1)
    assert tls.logins["flaky"] == 2 and tls.logins["busy"] == 2
    assert tls.logins["badpass"] == 1, "a refused password must never be retried"
    assert "STARTTLS" in starttls.commands
    assert not {"SELECT", "EXAMINE", "FETCH"} & set(tls.commands), "nothing may be opened or marked read"

    rows = {r["email"].split("@")[0]: r for r in client.get("/api/results?page_size=100").get_json()["rows"]}
    assert (rows["m0u0"]["total"], rows["m0u0"]["unread"]) == (0, 0)
    for name in ("badpass", "garbage"):
        assert rows[name]["total"] is None and rows[name]["error"]
    for row in rows.values():
        assert datetime.fromisoformat(row["checked_at"]).utcoffset().total_seconds() == 0

    exported = {r["email"].split("@")[0]: r for r in export(client)}
    assert (exported["m0u0"]["total"], exported["m0u0"]["unread"]) == ("0", "0")
    assert exported["badpass"]["total"] == ""
    for name, row in exported.items():
        assert row["checked_at"] == rows[name]["checked_at"]

    everything = b"".join(client.get(p).data for p in
                          ("/", "/api/results", "/api/results/export", "/api/logs", "/api/accounts", "/api/jobs/current"))
    assert PASSWORD.encode() not in everything and b"Secret#pw" not in everything


def test_filters_and_paging(client, imap):
    tls, _ = imap
    run(client, "\n".join([line(f"m{i}u0", tls) for i in range(12)] + [line("badpass", tls)]))
    page = client.get("/api/results?page=2&page_size=10").get_json()
    assert (page["total"], len(page["rows"])) == (13, 3)
    assert client.get("/api/results?status=failed").get_json()["total"] == 1
    assert client.get("/api/results?q=m11u0").get_json()["total"] == 1
    assert client.get("/api/results?page=x").status_code == 400


def test_pause_resume_cancel(client, imap):
    tls, _ = imap
    assert upload(client, "\n".join(line(f"slow{i}", tls) for i in range(6))).status_code == 200
    assert client.post("/api/jobs", json={"workers": 1}).status_code == 200
    assert client.post("/api/jobs", json={}).status_code == 409
    assert client.post("/api/jobs/pause").status_code == 200
    time.sleep(2)
    paused = client.get("/api/jobs/current").get_json()
    assert paused["paused"] and paused["processed"] <= 1
    assert client.post("/api/jobs/resume").status_code == 200
    time.sleep(1)
    assert client.post("/api/jobs/cancel").status_code == 200
    snap = wait(client)
    assert snap["status"] == "cancelled" and snap["processed"] < 6
    assert len(export(client)) == snap["processed"]
    assert client.post("/api/jobs/pause").status_code == 409


def test_quick_check(client, imap, monkeypatch):
    tls, _ = imap

    class ToTestServer(imaplib.IMAP4_SSL):  # the quick check always uses port 993
        def __init__(self, host, port, **kwargs):
            super().__init__("localhost", tls.port, **kwargs)

    monkeypatch.setattr(mailbox_checker.imaplib, "IMAP4_SSL", ToTestServer)
    for url in ("/api/check", "/check"):
        body = client.post(url, json={"email": "m42u3@test.example", "password": PASSWORD, "host": "imap.test"}).get_json()
        assert (body["total"], body["unread"]) == (42, 3) and body["checked_at"]
        assert "password" not in body
    refused = client.post("/api/check", json={"email": "badpass@test.example", "password": PASSWORD, "host": "imap.test"})
    assert refused.status_code == 400 and "total" not in refused.get_json()


@pytest.mark.parametrize("rest, expected", [
    ("pw", ("pw", "imap.gmail.com", 993, True)),
    ("pa:ss:word", ("pa:ss:word", "imap.gmail.com", 993, True)),
    ("pw:imap.x.com", ("pw", "imap.x.com", 993, True)),
    ("pw:imap.x.com:143:false", ("pw", "imap.x.com", 143, False)),
    ("p:w:imap.x.com:1993", ("p:w", "imap.x.com", 1993, True)),
    ("pw::1993", ("pw", "imap.gmail.com", 1993, True)),
    ("pw:", ("pw", "imap.gmail.com", 993, True)),
])
def test_parser(rest, expected):
    (account,), problems = web.parse_accounts_txt(f"me@gmail.com:{rest}")
    assert not problems
    assert (account.password, account.host, account.port, account.ssl) == expected


def test_parser_never_quotes_secrets_and_counts_duplicates_once(client):
    text = "\n".join([
        "me@gmail.com HUNTER2", "me@gmail.com,HUNTER2:x", "HUNTER2:me@gmail.com",
        "me@gmail.com:HUNTER2:imap.x.com:nope", "ok@gmail.com:pw", "OK@gmail.com:pw",
    ])
    response = upload(client, text)
    body = response.get_json()
    assert body["count"] == 1 and len(body["problems"]) == 5
    assert b"HUNTER2" not in response.data + client.get("/api/logs").data


def test_login_protects_and_redirects_safely(client, monkeypatch):
    monkeypatch.setattr(web, "AUTH_ENABLED", True)
    monkeypatch.setattr(web, "DASHBOARD_USERNAME", "u")
    monkeypatch.setattr(web, "DASHBOARD_PASSWORD", "p")
    assert client.get("/").status_code == 302
    for url in ("/api/results", "/api/results/export", "/api/logs", "/api/jobs/current", "/api/accounts"):
        assert client.get(url).status_code == 401
    assert client.post("/login", data={"username": "u", "password": "x"}).status_code == 401
    for bad in ("https://evil.example", "//evil.example", "/\\evil.example"):
        location = client.post("/login", query_string={"next": bad}, data={"username": "u", "password": "p"}).location
        assert location == "/"
    assert client.get("/").status_code == 200
    assert client.post("/logout").status_code == 302 and client.get("/").status_code == 302


def test_page_has_three_sections_and_ten_themes(client):
    page = client.get("/").data.decode()
    assert re.findall(r'<section class="card[^"]*" id="(\w+)"', page) == ["add", "check", "results"]
    assert page.count("<section") == 3
    themes = client.get("/static/css/themes.css").data.decode()
    assert len(re.findall(r':root\[data-theme="\w+"\]', themes)) == 10
