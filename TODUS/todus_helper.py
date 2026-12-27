"""
todus_helper.py — Wrapper de ToDus S3 para subir, compartir y borrar archivos.

Mantiene DOS clientes S3 (uno por host: stickers / stream) y expone el activo
según `self.default_host`. El comando /host alterna entre ambos y todo el bot
(subidas, URLs públicas, borrados) usa automáticamente el endpoint correcto.

Además soporta un tercer host `todus` que usa ToDusClient2 (XMPP/channels):
solo sube y devuelve la URL (no soporta delete/list).

Estructura de archivos (igual para stickers/stream):
    {root_prefix}/tg_{user_id}/{archivo}

Este módulo NO importa `config`. Toda la configuración (incluida la del host
`todus`/XMPP) se recibe por el constructor.
"""

import re
import logging
import mimetypes
from dataclasses import dataclass
from typing import Optional, Callable
import os, sys
import hashlib

# Asegura que el directorio padre (raíz del repo) esté en sys.path
# para que `import TODUS.todusx` funcione aunque se ejecute desde TODUS/
_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent not in sys.path:
    sys.path.insert(0, _parent)

# ── ToDusClient2 (XMPP/channels) — opcional, solo para host 'todus' ──
try:
    from todus import ToDusClient2, util
    from todus.types import FileType
    from todus.stanzas.channels import get_channel_info_iq
    from todus.stanzas.private import file_message as private_file_message
    _TODUS_XMPP_AVAILABLE = True
except ImportError:
    _TODUS_XMPP_AVAILABLE = False

# ── Usar el clon parcheado (todusx) en lugar del original (todus) ──
try:
    from .todusx import S3Client
    from .todusx.exceptions import ToDusError
except ImportError:
    try:
        from .todusx.client import S3Client
        from .todusx.exceptions import ToDusError
    except ImportError:
        # Fallback for direct execution (e.g. running todus_helper.py alone)
        try:
            from todusx import S3Client
            from todusx.exceptions import ToDusError
        except ImportError:
            try:
                from todusx.client import S3Client
                from todusx.exceptions import ToDusError
            except ImportError:
                raise ImportError(
                    "No se pudo importar S3Client desde 'todusx'. "
                    "Ejecuta: python TODUS/clone_todusx.py"
                )

log = logging.getLogger(__name__)
_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

DEFAULT_STICKERS_URL = "https://stickers.todus.cu"
DEFAULT_STREAM_URL = "https://s3.todus.cu/stream"


# ─── Excepción de cancelación dura ───
class UploadCancelled(Exception):
    """Se lanza desde el progress_callback para abortar el PUT en curso."""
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
    HOST_STREAM = "stream"
    HOST_STICKERS = "stickers"
    HOST_TODUS = "todus"

    def __init__(
        self,
        namespace_prefix: str = "hi",
        max_file_size_mb: int = 2048,
        default_host: str = HOST_STICKERS,
        stickers_base_url: str = DEFAULT_STICKERS_URL,
        stream_base_url: str = DEFAULT_STREAM_URL,
        root_prefix: str = "public/todus",
        # ── ToDus XMPP (host 'todus') ──
        todus_phone: str = "",
        todus_password: str = "",
        todus_channel_name: str = "Mi_Canal2",
        todus_channel_link: str = "mi_canal2",
        todus_channel_desc: str = "Canal de prueba",
        todus_channel_public: int = 1,
        todus_channel_caption: str = "",
    ):
        self.max_file_size_mb = max_file_size_mb
        self.default_host = (default_host or self.HOST_STICKERS).lower()
        self.namespace_prefix = (namespace_prefix or "hi").strip("/") or "hi"

        # Prefijo raíz del bot (igual para ambos hosts)
        self.bot_prefix = (root_prefix or "public/todus").strip("/")

        # URLs de cada endpoint
        self.stickers_base = (stickers_base_url or DEFAULT_STICKERS_URL).rstrip("/")
        self.stream_base = (stream_base_url or DEFAULT_STREAM_URL).rstrip("/")

        # Un cliente por endpoint
        self._s3_stickers = S3Client(base_url=self.stickers_base)
        self._s3_stream = S3Client(base_url=self.stream_base)

        # ── Configuración ToDus XMPP (host 'todus') ──
        self.todus_phone = todus_phone or ""
        self.todus_password = todus_password or ""
        self.todus_channel_name = todus_channel_name or "Mi_Canal2"
        self.todus_channel_link = todus_channel_link or "mi_canal2"
        self.todus_channel_desc = todus_channel_desc or "Canal de prueba"
        self.todus_channel_public = int(todus_channel_public or 1)
        self.todus_channel_caption = todus_channel_caption or ""

        # Cliente XMPP ToDus (lazy: se loguea en la primera subida)
        self._todus_client = None
        self._todus_channel_ready = False

    # ─── Selección de cliente / URL según host ───
    def _client_for(self, host: str = None):
        h = (host or self.default_host).lower()
        if h == self.HOST_TODUS:
            return None
        return self._s3_stream if h == self.HOST_STREAM else self._s3_stickers

    def _public_base_for(self, host: str = None) -> str:
        h = (host or self.default_host).lower()
        if h == self.HOST_TODUS:
            return "https://s3.todus.cu/todus"
        return self.stream_base if h == self.HOST_STREAM else self.stickers_base

    @property
    def s3(self):
        """Cliente S3 activo (según default_host). Compatibilidad con el resto del código."""
        return self._client_for(self.default_host)

    @property
    def public_base(self) -> str:
        """URL pública activa (según default_host)."""
        return self._public_base_for(self.default_host)

    # ─── Construcción de rutas ───
    def _user_prefix(self, uploader_id: int) -> str:
        return f"{self.bot_prefix}/tg_{uploader_id}/"

    def _build_key(self, host: str, owner_id: int, uploader_id: int,
                   path: str, filename: str) -> str:
        return f"{self._user_prefix(uploader_id)}{filename}"

    # ─── Host TODUS (XMPP / channels) ───
    def _get_todus_client(self):
        """Login lazy del ToDusClient2. Reutiliza la sesión."""
        if not _TODUS_XMPP_AVAILABLE:
            raise RuntimeError(
                "El paquete 'todus' (ToDusClient2) no está instalado. "
                "Instálalo para usar el host 'todus'."
            )
        if self._todus_client is None:
            phone = self.todus_phone
            password = self.todus_password
            if not phone or not password:
                raise RuntimeError(
                    "Faltan TODUS_PHONE / TODUS_PASSWORD "
                    "(env o config.ini [ToDus])."
                )
            client = ToDusClient2(phone, password=password, verify_ssl=False)
            client.login()
            self._todus_client = client
        return self._todus_client

    @staticmethod
    def _todus_find_iq_type(resp: str, msg_id: str):
        for m in re.finditer(r"<iq\b[^>]*>", resp):
            tag = m.group(0)
            if f"i='{msg_id}'" in tag:
                if "t='result'" in tag:
                    return "result"
                if "t='error'" in tag:
                    return "error"
        return None

    def _todus_channel_exists(self, client, link: str) -> bool:
        mid = hashlib.md5(util.generate_token(16).encode()).hexdigest()
        iq_xml = get_channel_info_iq(link, msg_id=mid)
        try:
            chunks = []
            with client._xmpp_session(client._token) as sock:
                sock.sendall(iq_xml.encode())
                for _ in range(3):
                    r = client._recv_all(sock)
                    if not r:
                        break
                    chunks.append(r)
            resp = "".join(chunks)
        except Exception as e:
            log.warning(f"[todus] error comprobando canal '{link}': {e}")
            return False
        if not resp:
            return False
        return self._todus_find_iq_type(resp, mid) == "result"

    def _ensure_todus_channel(self, client):
        if self._todus_channel_ready:
            return
        link = self.todus_channel_link
        if self._todus_channel_exists(client, link):
            self._todus_channel_ready = True
            return
        client.create_channel(
            name=self.todus_channel_name,
            link=link,
            public=self.todus_channel_public,
            desc=self.todus_channel_desc,
        )
        self._todus_channel_ready = True

    def _upload_todus(self, local_path: str, original_name: str,
                      progress_callback=None, cancel_event=None) -> UploadResult:
        size = os.path.getsize(local_path)
        filename = _sanitize_filename(original_name)

        try:
            client = self._get_todus_client()
        except Exception as e:
            return UploadResult(success=False, size=size, error=str(e))

        if cancel_event is not None and cancel_event.is_set():
            return UploadResult(success=False, size=size, error="cancelado")

        try:
            with open(local_path, "rb") as f:
                data = f.read()
        except Exception as e:
            return UploadResult(success=False, size=size, error=str(e))

        # ─── Envolver progress_callback con cancel_event ───
        cb = progress_callback
        if cancel_event is not None:
            _user_cb = progress_callback
            def _guarded_cb(uploaded, total):
                if cancel_event.is_set():
                    raise UploadCancelled("Subida cancelada por el usuario")
                if _user_cb:
                    _user_cb(uploaded, total)
            cb = _guarded_cb

        try:
            url = client.upload_file(
                data,
                file_type=FileType.FILE,
                file_name=filename,
                timeout=600,
                progress_callback=cb,
            )
        except UploadCancelled:
            return UploadResult(success=False, size=size, error="cancelado")
        except Exception as e:
            return UploadResult(success=False, size=size, error=str(e))

        if cancel_event is not None and cancel_event.is_set():
            return UploadResult(success=False, size=size, error="cancelado")

        # ─── Publicar en canal ───
        channel_msg_id = ""
        channel_jid = ""
        try:
            self._ensure_todus_channel(client)
            link = self.todus_channel_link
            channel_jid = link if "@" in link else f"{link}@ch.todus.cu"
            caption = self.todus_channel_caption or filename
            publ_xml = private_file_message(
                to=channel_jid,
                url=url,
                file_type=int(FileType.FILE),
                caption=caption,
                file_name=filename,
                file_size=size,
            )
            channel_msg_id = client.publish_to_channel(channel_jid, publ_xml)
        except Exception as e:
            log.warning(f"[todus] fallo publicando en canal: {e}")

        # ─── Extraer fecha y hash de la URL ───
        # URL tipo: https://s3.todus.cu/todus/file/2026-12-27/e09/e09fdfc3...
        url_date = ""
        url_hash = ""
        try:
            m = re.search(r"/file/(\d{4}-\d{2}-\d{2})/([0-9a-f]+)/([0-9a-f]+)", url)
            if m:
                url_date = m.group(1)
                url_hash = m.group(3)
        except Exception:
            pass

        return UploadResult(
            success=True, key=filename, size=size, error=None, url=url,
            extra={
                "channel_jid": channel_jid,
                "channel_msg_id": channel_msg_id,
                "url_date": url_date,
                "url_hash": url_hash,
            },
        )

    # ─── Subida ───
    def upload_to_user(
        self,
        owner_id: int,
        uploader_id: int,
        local_path: str,
        path: str,
        original_name: str,
        host: str = None,
        progress_callback: Callable[[int, int], None] = None,
        chunk_bytes: int = None,
        cancel_event=None,      # ── threading.Event o None ──
    ) -> UploadResult:
        if not os.path.isfile(local_path):
            return UploadResult(success=False, error=f"Archivo local inexistente: {local_path}")

        size = os.path.getsize(local_path)
        if size == 0:
            return UploadResult(success=False, error="Archivo local vacío (0 bytes)")

        max_bytes = int(self.max_file_size_mb) * 1024 * 1024
        if size > max_bytes:
            return UploadResult(success=False,
                                error=f"Archivo muy grande: {size / 1024 / 1024:.1f} MB")

        active_host = (host or self.default_host).lower()
        if active_host == self.HOST_TODUS:
            return self._upload_todus(
                local_path, original_name,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            )

        filename = _sanitize_filename(original_name)
        key = self._build_key(active_host, owner_id, uploader_id, path, filename)

        client = self._client_for(active_host)

        # Aplicar chunk a AMBOS clientes (por si el usuario cambia de host)
        if chunk_bytes:
            self._s3_stickers.chunk_size = chunk_bytes
            self._s3_stream.chunk_size = chunk_bytes

        # ── envolver progress_callback con comprobación de cancelación ──
        if cancel_event is not None:
            _user_cb = progress_callback
            def _guarded_cb(uploaded, total):
                if cancel_event.is_set():
                    raise UploadCancelled("Subida cancelada por el usuario")
                if _user_cb:
                    _user_cb(uploaded, total)
            progress_callback = _guarded_cb

        try:
            content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            raw = client.put(
                local_path=local_path,
                key=key,
                content_type=content_type,
                filename=filename,
                show_progress=False,
                progress_callback=progress_callback,
            )
            if not raw.get("success", False):
                return UploadResult(success=False, key=key, size=size,
                                    error=raw.get("error") or "Error desconocido en S3")
        except UploadCancelled:
            # Cancelación dura: el generador lanzó y requests cerró el socket.
            try:
                client.delete(key)
            except Exception:
                pass
            return UploadResult(success=False, key=key, size=size, error="cancelado")
        except Exception as e:
            return UploadResult(success=False, key=key, size=size, error=str(e))

        # Verificación de tamaño remoto
        try:
            listed = client.list(prefix=key) or []
            if isinstance(listed, dict):
                listed = listed.get("Contents") or listed.get("contents") or []
            remote = next((f for f in listed if f.get("Key") == key), None)
            remote_size = int(remote.get("Size", 0)) if remote else -1
            if remote_size != size:
                try:
                    client.delete(key)
                except Exception:
                    pass
                if remote_size < size:
                    error = (f"Tamaño remoto ({remote_size}) menor que el original "
                             f"({size}). Subida incompleta.")
                else:
                    error = f"Tamaño remoto ({remote_size}) != local ({size}). Subida interrumpida."
                return UploadResult(
                    success=False, key=key, size=size, error=error)
        except Exception as e:
            log.warning(f"No se pudo verificar tamaño remoto de {key}: {e}")

        return UploadResult(success=True, key=key, size=size, error=None)

    # ─── Compartir ───
    def share_user_file(self, owner_id: int, key: str, host: str = None,
                        url: str = None) -> ShareLink:
        h = (host or self.default_host).lower()
        if h == self.HOST_TODUS:
            if url:
                return ShareLink(url=url,
                                 original_filename=key.split("/")[-1],
                                 size=0)
            return ShareLink(url="",
                             original_filename=key.split("/")[-1],
                             size=0)

        key = (key or "").strip("/")
        if "/" not in key:
            key = f"{self._user_prefix(owner_id)}{key}"
        elif not key.startswith(self.bot_prefix + "/"):
            key = f"{self.bot_prefix}/{key.lstrip('/')}"

        base = self._public_base_for(h)
        return ShareLink(url=f"{base}/{key}",
                         original_filename=key.split("/")[-1],
                         size=0)

    # ─── Eliminar ───
    def delete_user_file(self, owner_id: int, key: str, host: str = None) -> bool:
        if (host or self.default_host).lower() == self.HOST_TODUS:
            return False

        key = (key or "").strip("/")
        if "/" not in key:
            key = f"{self._user_prefix(owner_id)}{key}"

        client = self._client_for(host)
        try:
            return bool(client.delete(key))
        except Exception as e:
            log.error(f"Error al eliminar {key}: {e}")
            return False

    # ─── Listar / URLs ───
    def list_prefix(self, prefix: str) -> list:
        if (self.default_host or "").lower() == self.HOST_TODUS:
            return []
        try:
            raw = self.s3.list(prefix=prefix) or []
        except Exception as e:
            log.error(f"list_prefix({prefix}): {e}")
            return []
        if isinstance(raw, dict):
            raw = raw.get("Contents") or raw.get("contents") or []
        return [f for f in raw if f.get("Key") and not f["Key"].endswith("/")]

    def public_url(self, key: str, host: str = None) -> str:
        base = self._public_base_for(host)
        return f"{base}/{key.lstrip('/')}"

    def exists(self, key: str) -> bool:
        if (self.default_host or "").lower() == self.HOST_TODUS:
            return False
        try:
            return bool(self.s3.exists(key))
        except Exception:
            return False