# todusx/xmpp.py
"""Cliente XMPP raw (TLS directo + SASL PLAIN con JWT).

Incluye:
  • Keepalive por whitespace cada KEEPALIVE_INTERVAL s (evita el idle timeout
    del servidor, que es lo que mataba la sesión y provocaba
    'PutUrlIQ sin put/get' con text vacío).
  • Buffer de recepción persistente (no se pierde data entre IQ e IQ).
  • Detección de socket muerto (EOF / OSError) → XMPPDisconnected.
  • is_alive() para que el cliente decida reconectar.
"""
import base64
import re
import socket
import ssl
import threading
import time

XMPP_HOST = "im.todus.cu"
XMPP_PORT = 1756
XMPP_DOMAIN = "im.todus.cu"
KEEPALIVE_INTERVAL = 30.0  # segundos (el APK usa ~30-60)


class XMPPDisconnected(RuntimeError):
    """El socket se cayó (EOF/RST). Hay que reconectar."""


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
        self._dead = False
        self._buf = b""
        self._io_lock = threading.RLock()
        self._keepalive_stop = threading.Event()
        self._keepalive_thread = None

    # ── estado ──
    def is_alive(self) -> bool:
        return self.sock is not None and not self._dead

    # ── recepción ──
    def _recv_until(self, marker, timeout=15.0):
        """Lee hasta que `marker` aparezca en el buffer. Devuelve todo lo
        acumulado y vacía el buffer. Si el socket da EOF lanza
        XMPPDisconnected. NO adquiere el lock: el caller lo hace."""
        if self.sock is None or self._dead:
            raise XMPPDisconnected("socket cerrado")
        self.sock.settimeout(0.5)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if marker in self._buf:
                out = self._buf
                self._buf = b""
                return out
            try:
                chunk = self.sock.recv(8192)
                if not chunk:
                    self._dead = True
                    raise XMPPDisconnected("socket EOF")
                self._buf += chunk
            except socket.timeout:
                continue
            except OSError as e:
                self._dead = True
                raise XMPPDisconnected(f"socket error: {e}")
        out = self._buf
        self._buf = b""
        return out

    # ── conexión ──
    def connect(self):
        self._dead = False
        self._buf = b""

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
            self._dead = True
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

        # keepalive
        self._start_keepalive()

    # ── keepalive ──
    def _start_keepalive(self):
        self._keepalive_stop.clear()
        self._keepalive_thread = threading.Thread(
            target=self._keepalive_loop, daemon=True,
        )
        self._keepalive_thread.start()

    def _keepalive_loop(self):
        while not self._keepalive_stop.wait(KEEPALIVE_INTERVAL):
            if self._dead or self.sock is None:
                break
            try:
                with self._io_lock:
                    if self._dead or self.sock is None:
                        break
                    # whitespace: ignorado por el servidor, resetea idle timer
                    self.sock.sendall(b" ")
            except Exception:
                self._dead = True
                break

    # ── cierre ──
    def close(self):
        self._keepalive_stop.set()
        if self._keepalive_thread is not None:
            try:
                self._keepalive_thread.join(timeout=2)
            except Exception:
                pass
            self._keepalive_thread = None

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
        self._dead = True

    # ── envío ──
    def send_raw(self, xml: str):
        with self._io_lock:
            if self._dead or self.sock is None:
                raise XMPPDisconnected("socket cerrado")
            try:
                self.sock.sendall(xml.encode())
            except OSError as e:
                self._dead = True
                raise XMPPDisconnected(f"sendall: {e}")

    def send_iq(self, xml: str, marker: bytes, timeout=20) -> bytes:
        with self._io_lock:
            if self._dead or self.sock is None:
                raise XMPPDisconnected("socket cerrado")
            if self.verbose:
                _log("SEND", xml[:200])
            try:
                self.sock.sendall(xml.encode())
            except OSError as e:
                self._dead = True
                raise XMPPDisconnected(f"sendall: {e}")
            r = self._recv_until(marker, timeout=timeout)
            if self.verbose:
                _log("RECV", r.decode(errors="replace")[:300])
            return r