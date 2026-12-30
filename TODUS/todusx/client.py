# todusx/client.py
"""ToDusClient — fachada unificada con auto-refresh y progress."""
import os
import time

from .auth import ToDusAuth, _jwt_payload
from ._session import SessionStore
from . import xmpp as _xmpp
from . import upload as _up
from . import publish as _pub


EXT_KIND = {
    ".jpg": "picture", ".jpeg": "picture", ".png": "picture",
    ".webp": "picture", ".bmp": "picture", ".heic": "picture",
    ".gif": "gif",
    ".mp4": "video", ".mov": "video", ".mkv": "video",
    ".avi": "video", ".webm": "video", ".3gp": "video",
    ".opus": "voice", ".amr": "voice", ".ogg": "voice",
    ".mp3": "audio", ".wav": "audio", ".m4a": "audio",
    ".flac": "audio", ".aac": "audio",
}


def _detect_kind(path):
    return EXT_KIND.get(os.path.splitext(path)[1].lower(), "file")


def _wrap_verbose_cb(progress_callback, verbose_progress, tag="UPLOAD"):
    """Devuelve un callback envuelto que imprime % cada 5% si verbose_progress=True."""
    if not verbose_progress and progress_callback is None:
        return None
    if verbose_progress and progress_callback is None:
        last_pct = [-1]
        def cb(uploaded, total):
            pct = int(uploaded * 100 / total) if total else 0
            if pct >= last_pct[0] + 5 or pct == 100:
                last_pct[0] = pct
                print(f"[{tag}] {pct:3d}% ({uploaded}/{total})")
        return cb
    if verbose_progress and progress_callback is not None:
        last_pct = [-1]
        def cb(uploaded, total):
            pct = int(uploaded * 100 / total) if total else 0
            if pct >= last_pct[0] + 5 or pct == 100:
                last_pct[0] = pct
                print(f"[{tag}] {pct:3d}% ({uploaded}/{total})")
            progress_callback(uploaded, total)
        return cb
    return progress_callback


class ToDusClient:
    def __init__(self, session_store: SessionStore, verbose=True):
        self.store = session_store
        self.auth = session_store.auth or ToDusAuth(verbose=verbose)
        self.store.auth = self.auth
        self.verbose = verbose
        self.xmpp = None

    # ── constructores ──
    @classmethod
    def from_credentials(cls, path="todusx_credentials.json", verbose=True):
        auth = ToDusAuth(verbose=verbose)
        store = SessionStore(path, auth=auth, verbose=verbose)
        return cls(store, verbose=verbose)

    @classmethod
    def from_phone(cls, username, passwd="", path="todusx_credentials.json", verbose=True):
        auth = ToDusAuth(verbose=verbose)
        store = SessionStore(path, auth=auth, verbose=verbose)
        store.data["username"] = username
        if passwd:
            store.data["passwd"] = passwd
        store.save()
        return cls(store, verbose=verbose)

    # ── gestión de token ──
    def ensure_token(self):
        """Garantiza token válido (auto-renueva si hace falta)."""
        self.store.auth = self.auth
        self.store.refresh_if_needed()
        self.auth.token = self.store.token()
        self.auth.username = self.store.username()
        return self.auth.token

    def ensure_session(self):
        """Token válido + conexión XMPP activa."""
        self.ensure_token()
        if self.xmpp is None or self.xmpp.sock is None:
            self._open_xmpp()
        return self.xmpp

    def _open_xmpp(self):
        phone = self.store.phone()
        token = self.store.token()
        self.xmpp = _xmpp.XMPPClient(phone, token, verbose=self.verbose)
        self.xmpp.connect()

    # ── upload ──
    def upload_file(self, path, kind=None, progress_callback=None,
                    verbose_progress: bool = False):
        """
        Sube archivo y devuelve {put_url, get_url, name, size, kind}.

        progress_callback(uploaded, total) -> None
        verbose_progress=True imprime porcentaje cada 5%.
        """
        self.ensure_session()
        if kind is None:
            kind = _detect_kind(path)
        size = os.path.getsize(path)
        ft = _up.FILE_TYPE[kind]
        put_url, get_url = _up.put_url(self.xmpp, size, ft)

        with open(path, "rb") as f:
            data = f.read()

        cb = _wrap_verbose_cb(progress_callback, verbose_progress, "UPLOAD")
        _up.put_bytes(put_url, data, progress_callback=cb)
        return {
            "put_url": put_url, "get_url": get_url,
            "name": os.path.basename(path), "size": size, "kind": kind,
        }

    # ── download ──
    def resolve_download_url(self, bare_url):
        self.ensure_session()
        return _up.get_real_download_url(self.xmpp, bare_url)

    def download_file(self, bare_url, out_path, progress_callback=None,
                      verbose_progress: bool = True):
        """Descarga archivo completo (GetUrlIQ + GET con progress)."""
        self.ensure_session()
        cb = _wrap_verbose_cb(progress_callback, verbose_progress, "DOWNLOAD")
        return _up.download_file(
            bare_url, out_path, self.xmpp,
            progress_callback=cb,
        )

    # ── canales ──
    def list_channels(self):
        self.ensure_session()
        return _pub.list_my_channels(self.xmpp)

    def ensure_channel(self, name="PythonChannel", link_prefix="py"):
        """Devuelve el primer canal o crea uno."""
        channels = self.list_channels()
        if channels:
            return f"{channels[0]}@ch"
        link = f"{link_prefix}{int(time.time()) % 100000}"
        ch_id = _pub.create_channel(self.xmpp, name=name, link=link, public=1)
        if not ch_id:
            raise RuntimeError("no se pudo crear canal")
        return f"{ch_id}@ch"

    def publish(self, channel_jid, publ_xml):
        self.ensure_session()
        return _pub.publish_iq(self.xmpp, channel_jid, publ_xml)

    # ── combos ──
    def upload_and_publish(self, path, channel_jid=None, caption="",
                           kind=None, msg_type="c", duration=0,
                           width=0, height=0, progress_callback=None,
                           verbose_progress: bool = False):
        """Sube archivo y lo publica en canal (con progress)."""
        self.ensure_session()
        if channel_jid is None:
            channel_jid = self.ensure_channel()
        up = self.upload_file(
            path, kind=kind,
            progress_callback=progress_callback,
            verbose_progress=verbose_progress,
        )
        msg = _pub.build_msg(
            channel_jid=channel_jid, kind=up["kind"],
            get_url=up["get_url"], name=up["name"], size=up["size"],
            caption=caption, duration=duration, width=width, height=height,
            msg_type=msg_type,
        )
        res = self.publish(channel_jid, msg)
        res["upload"] = up
        res["channel_jid"] = channel_jid
        return res

    def publish_text(self, channel_jid, text, msg_type="c"):
        self.ensure_session()
        return self.publish(channel_jid, _pub.build_text_msg(channel_jid, text, msg_type))

    # ── cierre ──
    def close(self):
        if self.xmpp:
            self.xmpp.close()
            self.xmpp = None