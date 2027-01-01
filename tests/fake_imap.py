"""A small local IMAP server (TLS and STARTTLS) for tests. It knows each mailbox's exact counts.

The part of the address before '@' selects the behaviour:
  m<total>u<unread>  that many messages        badpass  login refused
  flaky              drops the first session   garbage  reply without counts
  busy               UNAVAILABLE once          slow<n>  answers after a short delay
"""
import re
import socketserver
import ssl
import subprocess
import threading
import time
from collections import Counter

PASSWORD = "Sup3r:Secret#pw"


def make_certificate(directory):
    """A throwaway CA and server certificate, trusted through SSL_CERT_FILE."""
    d = str(directory)
    run = lambda *a: subprocess.run(["openssl", *a], check=True, capture_output=True, cwd=d)
    run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem", "-days", "2",
        "-subj", "/CN=Test CA", "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    run("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "key.pem", "-out", "req.pem", "-subj", "/CN=localhost")
    with open(f"{d}/ext.cnf", "w") as f:
        f.write("subjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=CA:FALSE\n"
                "extendedKeyUsage=serverAuth\nauthorityKeyIdentifier=keyid\n")
    run("x509", "-req", "-in", "req.pem", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
        "-out", "cert.pem", "-days", "2", "-extfile", "ext.cnf")
    return f"{d}/ca.pem", f"{d}/cert.pem", f"{d}/key.pem"


class FakeIMAP(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, cert, key, implicit_tls=True):
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(cert, key)
        self.implicit_tls = implicit_tls
        self.logins = Counter()
        self.commands = []
        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self):
        return self.server_address[1]


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        server, sock, user = self.server, self.request, ""
        try:
            if server.implicit_tls:
                sock = server.context.wrap_socket(sock, server_side=True)
            reader = sock.makefile("rb")
            send = lambda text: sock.sendall(text.encode() + b"\r\n")
            send("* OK ready")
            while line := reader.readline():
                tag, command, *rest = line.decode().rstrip("\r\n").split(" ", 2)
                command, args = command.upper(), rest[0] if rest else ""
                server.commands.append(command)
                if command == "CAPABILITY":
                    send("* CAPABILITY IMAP4rev1" + ("" if server.implicit_tls else " STARTTLS"))
                    send(f"{tag} OK done")
                elif command == "STARTTLS":
                    send(f"{tag} OK begin")
                    sock = server.context.wrap_socket(sock, server_side=True)
                    reader = sock.makefile("rb")
                elif command == "LOGIN":
                    address, secret = re.fullmatch(r'(\S+) "?(.*?)"?', args).groups()
                    user = address.strip('"').split("@")[0]
                    server.logins[user] += 1
                    if user == "badpass" or secret != PASSWORD:
                        send(f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials")
                    elif user == "busy" and server.logins[user] == 1:
                        send(f"{tag} NO [UNAVAILABLE] try again")
                    else:
                        send(f"{tag} OK logged in")
                elif command == "STATUS":
                    if user == "flaky" and server.logins[user] == 1:
                        return  # connection dropped
                    if user.startswith("slow"):
                        time.sleep(0.8)
                    found = re.fullmatch(r"m(\d+)u(\d+)", user)
                    total, unread = found.groups() if found else (7, 2)
                    if user != "garbage":
                        send(f"* STATUS INBOX (MESSAGES {total} UNSEEN {unread})")
                    else:
                        send("* STATUS INBOX (RECENT 0)")
                    send(f"{tag} OK done")
                elif command == "LOGOUT":
                    send("* BYE")
                    send(f"{tag} OK bye")
                    return
                else:
                    send(f"{tag} BAD unsupported")
        except (OSError, ssl.SSLError):
            pass
