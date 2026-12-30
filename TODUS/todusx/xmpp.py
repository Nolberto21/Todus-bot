# todusx/xmpp.py
"""Cliente XMPP raw (TLS directo + SASL PLAIN con JWT)."""
import base64
import re
import socket
import ssl
import time

XMPP_HOST = "im.todus.cu"
XMPP_PORT = 1756
XMPP_DOMAIN = "im.todus.cu"


def _log(tag, msg=""):
    print(f"[{tag}] {msg}")


class XMPPClient:
    def __init__(self, phone, token, resource="todus_py", verbose=False):
        self.phone = phone
        self.token = token
        self.resource = resource
        self.verbose = verbose
        self.sock = None
        self.sid = None
        self.jid = ""

    def _recv_until(self, marker, timeout=15.0):
        self.sock.settimeout(0.5)
        buf = b""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                chunk = self.sock.recv(8192)
                if not chunk:
                    break
                buf += chunk
                if marker in buf:
                    break
            except socket.timeout:
                continue
            except OSError:
                break
        return buf

    def connect(self):
        raw = socket.create_connection((XMPP_HOST, XMPP_PORT), timeout=10)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self.sock = ctx.wrap_socket(raw, server_hostname=XMPP_HOST)

        # stream
        self.sock.sendall(
            f"<stream:stream to='{XMPP_DOMAIN}' "
            f"xmlns:stream='http://etherx.jabber.org/streams' "
            f"xmlns='jabber:client' xml:lang='en' version='1.0'>".encode()
        )
        self._recv_until(b"<es xmlns='x2'>", timeout=5)

        # SASL PLAIN con JWT
        authstr = base64.b64encode(
            (chr(0) + self.phone + chr(0) + self.token).encode()
        ).decode()
        self.sock.sendall(
            f"<auth xmlns='urn:ietf:params:xml:ns:xmpp-sasl' "
            f"mechanism='PLAIN'>{authstr}</auth>".encode()
        )
        r = self._recv_until(b"<ok xmlns='x2'", timeout=10)
        if b"<ok" not in r:
            raise RuntimeError(f"SASL falló: {r[:200]!r}")

        # stream restart
        self.sock.sendall(
            f"<stream:stream to='{XMPP_DOMAIN}' "
            f"xmlns:stream='http://etherx.jabber.org/streams' "
            f"xmlns='jabber:client' xml:lang='en' version='1.0'>".encode()
        )
        self._recv_until(b"<b1 xmlns='x4'", timeout=5)

        # bind
        self.sid = f"s{int(time.time() * 1000) % 10000000}"
        bind_id = f"{self.sid}-1"
        self.sock.sendall(
            f"<iq type='set' id='{bind_id}'>"
            f"<bind xmlns='urn:ietf:params:xml:ns:xmpp-bind'>"
            f"<resource>{self.resource}</resource>"
            f"</bind></iq>".encode()
        )
        r = self._recv_until(f"i='{bind_id}'".encode(), timeout=10)
        m = re.search(rb"<jid>([^<]+)</jid>", r)
        if m:
            self.jid = m.group(1).decode()
        if self.verbose:
            _log("XMPP", f"conectado jid={self.jid}")

        # presence
        self.sock.sendall(b"<presence/>")
        time.sleep(0.3)
        try:
            self.sock.settimeout(0.5)
            self.sock.recv(2048)
        except socket.timeout:
            pass

    def close(self):
        if self.sock:
            try:
                self.sock.sendall(b"</stream:stream>")
            except Exception:
                pass
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None

    def send_raw(self, xml: str):
        self.sock.sendall(xml.encode())

    def send_iq(self, xml: str, marker: bytes, timeout=20) -> bytes:
        if self.verbose:
            _log("SEND", xml[:200])
        self.sock.sendall(xml.encode())
        r = self._recv_until(marker, timeout=timeout)
        if self.verbose:
            _log("RECV", r.decode(errors="replace")[:300])
        return r