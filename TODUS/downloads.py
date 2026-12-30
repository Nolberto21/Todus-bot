"""
handlers/downloads.py — Recepción de archivos de Telegram y URLs directas.
"""
import asyncio
import hashlib
import os
import re
import time
import uuid

from pyrogram import filters
from pyrogram.types import Message

from config import DEFAULT_HEADERS, LOCAL_DIR, is_admin
from db import get_effective_quota, get_user_plan, get_user_quota, touch_user
from keyboards import get_cancel_keyboard
from state import (
    MAX_USER_DOWNLOAD_JOBS, _can_enqueue_download, _download_register,
    _download_position, _download_unregister, _get_download_sem_for,
    _limpiar_cancelacion, _registrar_cancelacion,
    SMS_FLOW,
)
from transfer import _do_download_with_queue, _watch_position
from upload import process_and_upload
from utils import (
    _eliminar_archivo_seguro, _run_blocking, _sanitize, encode_filename,
    format_eta, format_size, format_speed, make_progress_bar,
)

_TEXT_EXCLUDE_COMMANDS = [
    "start", "help", "myID", "myid", "plan", "msg", "users",
    "historial", "buscar", "status", "delete_all", "list_txt",
    "list_files", "host", "usedescription", "mantenimiento",
    "anonimo", "chunk", "delete", "recover", "cancelar", "yt", "sync",
    "cancel_sms",
]

_TRANSLIT = str.maketrans({
    "á": "a", "é": "e", "í": "i", "ó": "o", "ú": "u",
    "Á": "A", "É": "E", "Í": "I", "Ó": "O", "Ú": "U",
    "ñ": "n", "Ñ": "N", "ü": "u", "Ü": "U",
})


def _stable_suffix(text: str, length: int = 8) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:length]


def _unique_dest(file_name: str, user_id: int = None) -> str:
    if user_id is not None:
        directory = os.path.join(LOCAL_DIR, f"u{user_id}")
        os.makedirs(directory, exist_ok=True)
        return os.path.join(directory, file_name)
    return os.path.join(LOCAL_DIR, file_name)


def _build_name_from_caption(caption: str, original_name: str) -> str:
    ext = os.path.splitext(original_name)[1] or ".bin"

    if not caption:
        return original_name

    text = re.sub(
        r"[\U0001F000-\U0001FAFF\U00002600-\U000027BF"
        r"\U0001F1E6-\U0001F1FF\U0000FE0F\U0000200D]",
        " ",
        caption,
    )
    text = re.sub(r"[\r\n]+", " ", text)
    text = re.sub(r"\s*:\s*", ": ", text)
    text = re.sub(r"[ \t]+", " ", text).strip()

    cap_num = None
    match_cap = re.search(
        r"(?i)\b(?:cap[ií]tulo|cap\.?|episodio|ep\.?|e)\s*[:\.]?\s*(\d{1,4})\b",
        text,
    )
    if match_cap:
        cap_num = match_cap.group(1)

    sub_lang = None
    match_sub = re.search(
        r"(?i)\b(?:sub(?:titulad[oa]s?)?|subt[ií]tulos?)\s*[:\.]?\s*"
        r"(espa[ñn]ol|latino|castellano|ingl[eé]s|japon[eé]s|portugu[eé]s)\b",
        text,
    )
    if match_sub:
        sub_lang = match_sub.group(1)
    else:
        match_sub = re.search(
            r"(?i)\b(espa[ñn]ol|latino|castellano)\b",
            text,
        )
        if match_sub:
            sub_lang = match_sub.group(1)

    title = None
    match_split = re.search(
        r"(?i)\b(?:cap[ií]tulo|cap\.?|episodio|ep\.?|e\s*\d)\b",
        text,
    )

    if match_split:
        title = text[:match_split.start()].strip(" -:|")
    else:
        title = text[:80].strip(" -:|")

    if title:
        title = re.sub(
            r"(?i)\b(?:audio|temporada|sub(?:titulad[oa]s?)?|subt[ií]tulos?|"
            r"idioma|calidad|resoluci[oó]n)\s*:\s*[^|]+$",
            "",
            title,
        ).strip(" -:|")
        title = re.sub(r"\s{2,}", " ", title).strip()

    parts = []
    if title:
        parts.append(title)
    if cap_num:
        parts.append(f"Cap{cap_num}")
    if sub_lang:
        parts.append(f"Sub {sub_lang}")

    name = " ".join(parts).strip() or text[:60].strip() or "archivo"
    name = name.translate(_TRANSLIT)

    safe = encode_filename(name)
    if not safe or safe == "archivo.bin":
        return original_name

    if ext and not safe.lower().endswith(ext.lower()):
        return f"{safe}{ext}"

    return safe


def register_downloads(app):

    # ─── RECIBIR ARCHIVOS DE TELEGRAM ───
    @app.on_message(
        (
            filters.document
            | filters.video
            | filters.audio
            | filters.photo
        )
        & filters.incoming
    )
    async def receive_file(client, message: Message):
        user = message.from_user
        touch_user(user.id, user.username, user.first_name)

        from recovery import start_user_sync_task
        start_user_sync_task(client, user.id)

        import config as cfgmod
        if cfgmod.is_maintenance() and not is_admin(user.id):
            return await message.reply(
                "🚧 **Bot en mantenimiento**\n\n"
                "El bot se encuentra temporalmente fuera de servicio.\n"
                "Por favor, intenta más tarde."
            )

        file_obj = (
            message.document
            or message.video
            or message.audio
            or message.photo
        )

        original_name = (
            getattr(file_obj, "file_name", None)
            or f"media_{_stable_suffix(str(message.id))}.bin"
        )
        file_size = getattr(file_obj, "file_size", 0)

        file_name = original_name
        if cfgmod.USE_DESCRIPTION and message.caption:
            file_name = _build_name_from_caption(
                message.caption,
                original_name,
            )

        used, admin_flag = get_user_quota(user.id)
        effective = get_effective_quota(user.id)

        if not admin_flag and used + file_size > effective:
            plan = get_user_plan(user.id)
            tipo = "plan" if plan else "gratis"

            return await message.reply(
                f"❌ **Cuota diaria excedida ({tipo}).**\n"
                f"• Usado: {format_size(used)} / {format_size(effective)}\n"
                f"• *Contacta al administrador para solicitar un plan.*"
            )

        if not _can_enqueue_download(user.id):
            return await message.reply(
                f"❌ **Límite de cola alcanzado.**\n"
                f"Ya tienes {MAX_USER_DOWNLOAD_JOBS} descargas activas o en espera.\n"
                f"Espera a que terminen antes de enviar otro archivo."
            )

        cancel_id = uuid.uuid4().hex[:8]
        cancel_event = _registrar_cancelacion(cancel_id)

        status_msg = await message.reply(
            f"⬇️ **Preparando descarga...**\n"
            f"📄 `{file_name}`\n"
            f"📦 {format_size(file_size)}",
            reply_markup=get_cancel_keyboard(cancel_id),
        )

        state = {
            "start": time.time(),
            "last_update": 0.0,
            "downloaded": 0,
        }
        dest_path = None
        cancelled = False

        async def progress(current, total, *args):
            if cancel_event.is_set():
                raise asyncio.CancelledError("Descarga cancelada")

            state["downloaded"] = current
            now = time.time()

            if now - state["last_update"] < 1.2:
                return

            state["last_update"] = now
            elapsed = now - state["start"] or 0.001
            speed = current / elapsed
            percent = current * 100 / total if total else 0
            bar = make_progress_bar(percent)
            eta = (total - current) / speed if speed > 0 else 0

            try:
                await status_msg.edit_text(
                    f"⬇️ **Descargando desde Telegram...**\n"
                    f"📄 `{file_name}`\n"
                    f"`{bar}` {percent:.1f}%\n"
                    f"📦 {format_size(current)} / {format_size(total)}\n"
                    f"🚀 {format_speed(speed)}\n"
                    f"⏳ ETA: {format_eta(eta)}",
                    reply_markup=get_cancel_keyboard(cancel_id),
                )
            except Exception:
                pass

        try:
            dest_path = _unique_dest(file_name, user_id=user.id)
            sem = _get_download_sem_for(user.id)
            dl_job = _download_register(user.id, file_name)

            def _build_pending(pos):
                return (
                    f"🕒 **En cola de descarga...**\n"
                    f"📄 `{file_name}`\n"
                    f"📦 {format_size(file_size)}\n"
                    f"🔢 Posición: **{pos}**"
                )

            def _build_next():
                return (
                    f"⏳ **Eres el siguiente en descargar...**\n"
                    f"📄 `{file_name}`\n"
                    f"📦 {format_size(file_size)}"
                )

            watcher_task = asyncio.create_task(_watch_position(
                job_id=dl_job,
                status_msg=status_msg,
                cancel_event=cancel_event,
                cancel_id=cancel_id,
                build_text_pending=_build_pending,
                build_text_next=_build_next,
                pos_fn=_download_position,
                job_status_fn=lambda jid: "downloading",
                get_status_trigger="downloading",
            ))

            try:
                async with sem:
                    if cancel_event.is_set():
                        raise asyncio.CancelledError(
                            "Cancelado antes de descargar"
                        )

                    watcher_task.cancel()
                    download_path = await message.download(
                        file_name=dest_path,
                        progress=progress,
                    )

                real_size = (
                    os.path.getsize(download_path)
                    if os.path.exists(download_path)
                    else 0
                )

                if real_size == 0:
                    raise IOError("Descarga Telegram vacía (0 bytes)")

                if file_size and real_size != file_size:
                    raise IOError(
                        f"Descarga Telegram incompleta: "
                        f"{real_size}/{file_size} bytes"
                    )

            finally:
                watcher_task.cancel()
                _download_unregister(dl_job)

            if cancel_event.is_set():
                cancelled = True
                raise asyncio.CancelledError("Descarga cancelada")

            await process_and_upload(
                client,
                message,
                download_path,
                file_name,
                "telegram",
                status_message=status_msg,
            )

        except asyncio.CancelledError:
            cancelled = True
            _eliminar_archivo_seguro(dest_path)

            try:
                await status_msg.edit_text(
                    "🛑 **Descarga cancelada.**\n"
                    "El archivo temporal fue eliminado."
                )
            except Exception:
                pass

        except Exception as error:
            _eliminar_archivo_seguro(dest_path)

            try:
                await status_msg.edit_text(f"❌ Error: {error}")
            except Exception:
                pass

        finally:
            _limpiar_cancelacion(cancel_id)
            if cancelled:
                _eliminar_archivo_seguro(dest_path)

    # ─── URLs DIRECTAS ───
    @app.on_message(
        filters.text
        & ~filters.command(_TEXT_EXCLUDE_COMMANDS)
        & filters.incoming
    )
    async def text_handler(client, message: Message):
        # Si hay flujo SMS activo, IGNORAR (deja pasar al sms_handler)
        if SMS_FLOW.get("active"):
            print(f"[TEXT] SMS_FLOW activo, ignorando texto: {message.text!r}")
            return

        user_id = message.from_user.id

        touch_user(
            user_id,
            message.from_user.username,
            message.from_user.first_name,
        )

        from recovery import start_user_sync_task
        start_user_sync_task(client, user_id)

        import config as cfgmod
        if cfgmod.is_maintenance() and not is_admin(user_id):
            return await message.reply(
                "🚧 **Bot en mantenimiento**\n\n"
                "El bot se encuentra temporalmente fuera de servicio.\n"
                "Por favor, intenta más tarde."
            )

        text = message.text.strip()

        admin_flag = is_admin(user_id)
        used, _ = get_user_quota(user_id)
        effective = get_effective_quota(user_id)

        if not admin_flag and used >= effective:
            return await message.reply(
                "❌ **Cuota diaria excedida.**\n"
                "*Contacta al administrador para solicitar un plan.*"
            )

        if not _can_enqueue_download(user_id):
            return await message.reply(
                f"❌ **Límite de cola alcanzado.**\n"
                f"Ya tienes {MAX_USER_DOWNLOAD_JOBS} descargas activas "
                f"o en espera.\n"
                f"Espera a que terminen antes de enviar otro enlace."
            )

        # ─── URL DIRECTA ───
        if text.startswith("http://") or text.startswith("https://"):
            cancel_id = uuid.uuid4().hex[:8]
            cancel_event = _registrar_cancelacion(cancel_id)

            status_msg = await message.reply(
                "🔗 **Procesando URL directa...**",
                reply_markup=get_cancel_keyboard(cancel_id),
            )

            tmp_path = None

            try:
                clean = text.split("?")[0].split("#")[0]
                basename = clean.rsplit("/", 1)[-1]

                if basename and "." in basename:
                    safe_name = encode_filename(basename)
                else:
                    extension = os.path.splitext(clean)[1] or ".bin"
                    safe_name = encode_filename(
                        f"url_{_stable_suffix(text)}{extension}"
                    )

                tmp_path = _unique_dest(safe_name, user_id=user_id)

                await _do_download_with_queue(
                    user_id=user_id,
                    status_msg=status_msg,
                    cancel_id=cancel_id,
                    cancel_event=cancel_event,
                    url=text,
                    dest_path=tmp_path,
                    title=f"URL: {safe_name}",
                    headers=DEFAULT_HEADERS,
                    label=f"URL: {safe_name}",
                )

                if cancel_event.is_set():
                    raise asyncio.CancelledError()

                real_size = (
                    os.path.getsize(tmp_path)
                    if os.path.exists(tmp_path)
                    else 0
                )

                if real_size == 0:
                    raise Exception("Descarga vacía (0 bytes)")

                await process_and_upload(
                    client,
                    message,
                    tmp_path,
                    safe_name,
                    "url",
                    status_message=status_msg,
                )

            except asyncio.CancelledError:
                _eliminar_archivo_seguro(tmp_path)

                try:
                    await status_msg.edit_text("🛑 **Descarga cancelada.**")
                except Exception:
                    pass

            except Exception as error:
                _eliminar_archivo_seguro(tmp_path)

                try:
                    await status_msg.edit_text(f"❌ Error URL: {error}")
                except Exception:
                    pass

            finally:
                _limpiar_cancelacion(cancel_id)

            return

        # ─── Cualquier otro texto: aviso ───
        await message.reply(
            "❌ Solo se admiten **archivos de Telegram** y **URLs directas** (http/https).\n"
            "Las demás fuentes (YouTube, Facebook, Instagram, MediaFire, MEGA) "
            "fueron deshabilitadas."
        )