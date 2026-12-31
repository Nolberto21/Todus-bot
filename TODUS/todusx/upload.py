# todusx/upload.py
"""Upload (PutUrlIQ + PUT con progress) y Download (GetUrlIQ + GET con progress)."""
import re
import time
import requests

try:
    from requests_toolbelt import MultipartEncoderMonitor  # noqa: F401
    from requests_toolbelt import streaming  # noqa: F401
    from requests_toolbelt.streaming_iterator import StreamingIterator
    _HAS_TOOLBELT = True
except ImportError:
    _HAS_TOOLBELT = False

FILE_TYPE = {"file": 0, "voice": 1, "audio": 2, "video": 3, "picture": 4, "profile": 5}
UA_UPLOAD = "ToDus 2.1.1 HTTP-Upload"
UA_DOWNLOAD = "okhttp/4.9.0"


def _log(tag, msg=""):
    print(f"[{tag}] {msg}")


class _ProgressReader:
    """File-like reader que invoca `progress_cb(uploaded, total)` por chunk."""

    def __init__(self, data: bytes, progress_cb=None, chunk_size: int = 64 * 1024):
        self.data = data
        self.total = len(data)
        self.uploaded = 0
        self.chunk_size = chunk_size
        self.progress_cb = progress_cb
        self._finished = False

    def __len__(self):
        return self.total

    def __iter__(self):
        return self

    def __next__(self):
        chunk = self.read(self.chunk_size)
        if not chunk:
            raise StopIteration
        return chunk

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            size = self.total - self.uploaded
        if self.uploaded >= self.total:
            if not self._finished and self.progress_cb:
                self.progress_cb(self.total, self.total)
                self._finished = True
            return b""
        end = min(self.uploaded + size, self.total)
        chunk = self.data[self.uploaded:end]
        self.uploaded = end
        if self.progress_cb and chunk:
            self.progress_cb(self.uploaded, self.total)
        return chunk


def put_url(xmpp, size: int, file_type: int) -> tuple[str, str]:
    iq_id = f"{xmpp.sid}-{int(time.time() * 1000) % 1000}"
    xml = (
        f"<iq i='{iq_id}' t='get'>"
        f"<query xmlns='todus:purl' type='{file_type}' "
        f"persistent='false' size='{size}' room=''></query>"
        f"</iq>"
    )
    r = xmpp.send_iq(xml, b"put='", timeout=15)
    text = r.decode(errors="replace")
    m_put = re.search(r"put='([^']+)'", text)
    m_get = re.search(r"get='([^']+)'", text)
    if not m_put or not m_get:
        raise RuntimeError(
			f"PutUrlIQ sin put/get:\n"
			f"--- text ---\n{text[:500]!r}\n"
			f"--- raw iq ---\n{raw_xml[:1000]!r}"
			)
    return (
        m_put.group(1).replace("&amp;", "&"),
        m_get.group(1).replace("&amp;", "&"),
    )


def put_bytes(put_url_str: str, data: bytes, progress_callback=None,
              chunk_size: int = 64 * 1024, verbose: bool = False):
    """PUT a S3 presigned URL con progress callback opcional.

    progress_callback(uploaded_bytes, total_bytes) -> None
    """
    headers = {
        "Content-Type": "application/octet-stream",
        "Content-Length": str(len(data)),
        "User-Agent": UA_UPLOAD,
    }

    if progress_callback is None:
        r = requests.put(put_url_str, data=data, headers=headers, timeout=300)
    else:
        reader = _ProgressReader(data, progress_callback, chunk_size=chunk_size)
        r = requests.put(put_url_str, data=reader, headers=headers, timeout=300)

    if r.status_code != 200:
        raise RuntimeError(f"PUT falló HTTP {r.status_code}: {r.text[:200]}")

    if progress_callback:
        progress_callback(len(data), len(data))


def get_real_download_url(xmpp, bare_url: str) -> str:
    iq_id = f"{xmpp.sid}-{int(time.time() * 1000) % 1000}"
    xml = (
        f"<iq i='{iq_id}' t='get'>"
        f"<query xmlns='todus:gurl' url='{bare_url}'></query>"
        f"</iq>"
    )
    r = xmpp.send_iq(xml, f"i='{iq_id}'".encode(), timeout=15)
    text = r.decode(errors="replace")
    m = re.search(r"du='([^']+)'", text)
    if not m:
        raise RuntimeError(f"GetUrlIQ sin du: {text[:300]}")
    return m.group(1).replace("&amp;", "&")


def download_file(bare_url: str, out_path: str, xmpp,
                  progress_callback=None, verbose_progress: bool = False,
                  chunk_size: int = 64 * 1024) -> int:
    """Descarga el archivo:
      1. GetUrlIQ(bare_url) → du (presigned)
      2. GET du con progreso → escribe a out_path
    Devuelve bytes descargados.

    progress_callback(downloaded, total) -> None
    verbose_progress=True imprime cada 5%.
    """
    real_url = get_real_download_url(xmpp, bare_url)
    headers = {"User-Agent": UA_DOWNLOAD}
    r = requests.get(real_url, headers=headers, stream=True, timeout=300)
    r.raise_for_status()
    total = int(r.headers.get("Content-Length", 0))
    downloaded = 0
    last_pct = [-1]

    with open(out_path, "wb") as f:
        for chunk in r.iter_content(chunk_size=chunk_size):
            if not chunk:
                continue
            f.write(chunk)
            downloaded += len(chunk)
            if progress_callback:
                progress_callback(downloaded, total)
            elif verbose_progress and total:
                pct = int(downloaded * 100 / total)
                if pct >= last_pct[0] + 5 or pct == 100:
                    last_pct[0] = pct
                    print(f"[DOWNLOAD] {pct:3d}% ({downloaded}/{total})")

    if progress_callback:
        progress_callback(downloaded, total)
    return downloaded