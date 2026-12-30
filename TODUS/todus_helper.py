"""
todus_helper.py — Wrapper de ToDus usando todusx (ToDusClient).

Solo existe el host `todus` (XMPP/canales vía todusx).
"""
import os
import sys
import re
import logging
from dataclasses import dataclass
from typing import Optional, Callable

_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent not in sys.path:
    sys.path.insert(0, _parent)

try:
    from todusx import ToDusClient
    _TODUSX_AVAILABLE = True
except ImportError:
    _TODUSX_AVAILABLE = False

log = logging.getLogger(__name__)
_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class UploadCancelled(Exception):
    pass


def _sanitize_filename(name: str, fallback: str = "archivo.bin") -> str:
    name = _INVALID_FILENAME_CHARS.sub("_", name or "").strip()
    return name or fallback


@dataclass
class UploadResult:
    success: bool
    key: str = ""
    size: int = 0
    error: Optional[str] = None
    url: Optional[str] = None
    extra: Optional[dict] = None


@dataclass
class ShareLink:
    url: str
    original_filename: str
    size: int = 0


class ToDusHelper:
    HOST_TODUS = "todus"

    def __init__(self, namespace_prefix="hi", max_file_size_mb=2048,
                 default_host="todus", root_prefix="public/todus",
                 todus_phone="", todus_password="",
                 todus_credentials_path="todusx_credentials.json",
                 todus_channel_name="Mi_Canal2",
                 todus_channel_link="mi_canal2",
                 todus_channel_desc="Canal de prueba",
                 todus_channel_public=1,
                 todus_channel_caption="", **_ignored):
        self.max_file_size_mb = max_file_size_mb
        self.default_host = self.HOST_TODUS
        self.namespace_prefix = (namespace_prefix or "hi").strip("/") or "hi"
        self.bot_prefix = (root_prefix or "public/todus").strip("/")
        self.todus_phone = todus_phone or ""
        self.todus_password = todus_password or ""
        self.todus_credentials_path = todus_credentials_path or "todusx_credentials.json"
        self.todus_channel_name = todus_channel_name or "Mi_Canal2"
        self.todus_channel_link = todus_channel_link or "mi_canal2"
        self.todus_channel_desc = todus_channel_desc or "Canal de prueba"
        self.todus_channel_public = int(todus_channel_public or 1)
        self.todus_channel_caption = todus_channel_caption or ""
        self._client = None
        self._channel_jid = None

    # ── compat ──
    def _client_for(self, host=None):
        return self._get_client()

    def _public_base_for(self, host=None):
        return "https://s3.todus.cu/todus"

    @property
    def s3(self):
        return None

    @property
    def public_base(self):
        return self._public_base_for()

    def _user_prefix(self, uploader_id):
        return f"{self.bot_prefix}/tg_{uploader_id}/"

    # ── cliente todusx (lazy) ──
    def _get_client(self):
        if not _TODUSX_AVAILABLE:
            raise RuntimeError("todusx no disponible")
        if self._client is None:
            # Solo from_credentials: el SMS flow lo maneja el bot
            self._client = ToDusClient.from_credentials(
                path=self.todus_credentials_path,
            )
            # Rellenar username/phone si no están
            if not self._client.store.username() and self.todus_phone:
                self._client.store.data["username"] = self.todus_phone
                self._client.store.data["phone"] = self.todus_phone
                self._client.store.save()
            # Si hay passwd en config y no en store, pasarlo
            if self.todus_password and not self._client.store.passwd():
                self._client.store.data["passwd"] = self.todus_password
                self._client.store.save()
        return self._client

    # ── SMS flow (para runtime.py) ──
    def needs_sms(self) -> bool:
        c = self._get_client()
        return c.needs_sms()

    def request_sms(self):
        c = self._get_client()
        return c.request_sms()

    def finish_sms(self, code: str):
        c = self._get_client()
        return c.finish_sms(code)

    def ensure_session_soft(self) -> bool:
        """Intenta sesión sin lanzar. Retorna True si OK."""
        try:
            c = self._get_client()
            xmpp = c.ensure_session()
            return xmpp is not None
        except Exception as e:
            log.warning(f"[todus] ensure_session_soft falló: {e}")
            return False

    # ── canal ──
    def _ensure_channel(self, client):
        if self._channel_jid:
            return self._channel_jid

        link = self.todus_channel_link
        channel_jid_fallback = f"{link}@ch"

        try:
            channels = client.list_channels()
        except Exception as e:
            log.warning(f"[todus] list_channels falló: {e}")
            channels = []

        if channels:
            for ch in channels:
                if ch == link or ch.startswith(f"{link}@"):
                    self._channel_jid = ch if "@" in ch else f"{ch}@ch"
                    log.info(f"[todus] canal: {self._channel_jid}")
                    return self._channel_jid
            ch = channels[0]
            self._channel_jid = ch if "@" in ch else f"{ch}@ch"
            log.info(f"[todus] canal (fallback): {self._channel_jid}")
            return self._channel_jid

        try:
            created = client.ensure_channel(
                name=self.todus_channel_name,
                link_prefix=self.todus_channel_link,
            )
            self._channel_jid = created
            log.info(f"[todus] canal creado: {self._channel_jid}")
            return self._channel_jid
        except Exception as e:
            log.warning(f"[todus] ensure_channel falló: {e}")
            self._channel_jid = channel_jid_fallback
            return self._channel_jid

    # ── upload ──
    def _upload_todus(self, local_path, original_name,
                      progress_callback=None, cancel_event=None):
        size = os.path.getsize(local_path)
        filename = _sanitize_filename(original_name)

        if cancel_event is not None and cancel_event.is_set():
            return UploadResult(success=False, size=size, error="cancelado")

        # Verificar sesión antes de subir
        if not self.ensure_session_soft():
            if self.needs_sms():
                return UploadResult(
                    success=False, size=size,
                    error="Falta autorización de ToDus. "
                          "Pide al admin que envíe el código SMS."
                )
            return UploadResult(success=False, size=size,
                                error="No se pudo conectar a ToDus")

        try:
            client = self._get_client()
        except Exception as e:
            return UploadResult(success=False, size=size, error=str(e))

        if cancel_event is not None and cancel_event.is_set():
            return UploadResult(success=False, size=size, error="cancelado")

        cb = progress_callback
        if cancel_event is not None:
            _user_cb = progress_callback
            def _guarded_cb(uploaded, total):
                if cancel_event.is_set():
                    raise UploadCancelled("cancelado")
                if _user_cb:
                    _user_cb(uploaded, total)
            cb = _guarded_cb

        try:
            channel_jid = self._ensure_channel(client)
            log.info(f"[todus] upload -> channel={channel_jid}")
            res = client.upload_and_publish(
                local_path,
                channel_jid=channel_jid,
                caption=self.todus_channel_caption or filename,
                progress_callback=cb,
                verbose_progress=False,
            )
        except UploadCancelled:
            return UploadResult(success=False, size=size, error="cancelado")
        except Exception as e:
            log.exception("[todus] upload_and_publish falló")
            return UploadResult(success=False, size=size, error=str(e))

        if cancel_event is not None and cancel_event.is_set():
            return UploadResult(success=False, size=size, error="cancelado")

        upload = res.get("upload") or {}
        if not isinstance(upload, dict):
            return UploadResult(success=False, size=size,
                                error=f"upload no dict: {type(upload).__name__}")
        get_url = upload.get("get_url") or ""
        pub_id = res.get("pub_id") or ""
        used_channel = res.get("channel_jid") or channel_jid

        if not get_url:
            return UploadResult(success=False, size=size,
                                error="todusx no devolvió get_url")

        url_date = ""
        url_hash = ""
        try:
            m = re.search(
                r"/todus/(?:video|image|file|audio|voice|gif)/"
                r"(\d{4}-\d{2}-\d{2})/[0-9a-f]+/([0-9a-f]+)",
                get_url,
            )
            if m:
                url_date = m.group(1)
                url_hash = m.group(2)
        except Exception:
            pass

        return UploadResult(
            success=True, key=filename, size=size, error=None, url=get_url,
            extra={
                "channel_jid": used_channel,
                "channel_msg_id": pub_id,
                "url_date": url_date,
                "url_hash": url_hash,
            },
        )

    def upload_to_user(self, owner_id, uploader_id, local_path, path,
                       original_name, host=None, progress_callback=None,
                       chunk_bytes=None, cancel_event=None):
        if not os.path.isfile(local_path):
            return UploadResult(success=False, error=f"Archivo local inexistente: {local_path}")
        size = os.path.getsize(local_path)
        if size == 0:
            return UploadResult(success=False, error="Archivo local vacío (0 bytes)")
        max_bytes = int(self.max_file_size_mb) * 1024 * 1024
        if size > max_bytes:
            return UploadResult(success=False,
                                error=f"Archivo muy grande: {size/1024/1024:.1f} MB")
        return self._upload_todus(local_path, original_name,
                                  progress_callback=progress_callback,
                                  cancel_event=cancel_event)

    def share_user_file(self, owner_id, key, host=None, url=None):
        if url:
            return ShareLink(url=url,
                             original_filename=key.split("/")[-1],
                             size=0)
        return ShareLink(url="",
                         original_filename=key.split("/")[-1],
                         size=0)

    def delete_user_file(self, owner_id, key, host=None):
        return False

    def list_prefix(self, prefix):
        return []

    def public_url(self, key, host=None):
        return f"{self._public_base_for()}/{key.lstrip('/')}"

    def exists(self, key):
        return False