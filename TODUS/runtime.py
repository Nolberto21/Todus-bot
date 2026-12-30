"""
runtime.py — Arranque/parada del bot + flujo de SMS login.
"""
import asyncio
import threading
import time

from pyrogram import Client, filters
from pyrogram.types import Message

from config import API_ID, API_HASH, BOT_TOKEN, ADMIN_ID, todus, is_admin
from commands import register_commands
from downloads import register_downloads
from callbacks import register_callbacks
from recovery import run_recovery_loop, start_default_sync_tasks
from sync import register_sync_commands
from state import SMS_FLOW


_app_instance = None
_bot_loop = None


def _register_sms_handler(app):
    """
    Handler que intercepta mensajes del ADMIN cuando el flujo SMS está activo.

    IMPORTANTE: se registra en group=1 para que se ejecute SIEMPRE después
    de los handlers de group=0 (commands, downloads, callbacks), evitando
    que el text_handler de downloads.py consuma el update antes de que
    sms_handler pueda verlo.
    """
    print(f"[SMS] _register_sms_handler registrado (ADMIN_ID={ADMIN_ID}, group=1)")

    @app.on_message(filters.private, group=1)
    async def sms_handler(client, message: Message):
        user_id = message.from_user.id if message.from_user else 0
        text = (message.text or "").strip() if message.text else ""
        print(f"[SMS] HANDLER disparado: user={user_id} text={text!r} active={SMS_FLOW.get('active')}")

        # 1. Solo del admin
        if user_id != ADMIN_ID:
            print(f"[SMS] no es admin ({user_id} != {ADMIN_ID})")
            return

        # 2. Solo si el flujo está activo
        if not SMS_FLOW.get("active"):
            print(f"[SMS] SMS_FLOW.active=False, ignorando")
            return

        # 3. Comando cancel
        if text == "/cancel_sms":
            SMS_FLOW["active"] = False
            await message.reply_text("✅ Flujo SMS cancelado.")
            print("[SMS] cancelado por admin")
            return

        # 4. Debe ser 6 dígitos
        if len(text) != 6 or not text.isdigit():
            print(f"[SMS] no es 6 dígitos: {text!r}")
            await message.reply_text(
                "⚠️ Esperando código de 6 dígitos.\n"
                "Envía solo el código (ej. `123456`) o `/cancel_sms` para abortar."
            )
            return

        # 5. Procesar
        print(f"[SMS] ✅ procesando código: {text}")
        await message.reply_text("📨 Código recibido. Registrando...")
        try:
            ok, info = todus.finish_sms(text)
        except Exception as e:
            print(f"[SMS] finish_sms excepción: {e}")
            await message.reply_text(f"❌ Error: {e}")
            return

        if ok:
            SMS_FLOW["active"] = False
            token = info.get("token", "")
            phone = todus.todus_phone
            await message.reply_text(
                "✅ ToDus autorizado.\n\n"
                "🔑 **Credenciales para el APK**:\n"
                f"📱 Número: `{phone}`\n"
                f"🎫 Token:\n`{token}`\n\n"
                "Pégalas en el APK: Ajustes → Cuenta ToDus"
            )
            print("[BOT] ✅ ToDus autorizado por SMS")
        else:
            print(f"[SMS] finish_sms falló: {info}")
            await message.reply_text(f"❌ Código inválido: {info}")


async def _ensure_todus_ready(app):
    """
    Verifica el estado de ToDus. Si no hay token/passwd,
    inicia el flujo de SMS con el admin.
    Retorna True si ya está listo, False si necesita SMS.
    """
    print(f"[BOT] _ensure_todus_ready: ADMIN_ID={ADMIN_ID}")

    if not ADMIN_ID:
        print("[BOT] ❌ ADMIN_ID no configurado. No puedo pedir SMS.")
        return False

    ready = todus.ensure_session_soft()
    if ready:
        print("[BOT] ✅ ToDus ya está autorizado.")
        return True

    print("[BOT] ⚠ ToDus necesita autorización. Pidiendo SMS al admin...")
    SMS_FLOW["active"] = True
    SMS_FLOW["admin_id"] = ADMIN_ID
    SMS_FLOW["phone"] = todus.todus_phone
    SMS_FLOW["requested_at"] = time.time()
    SMS_FLOW["resend_count"] = 0

    ok, info = todus.request_sms()
    print(f"[BOT] request_sms() → ok={ok} info={info}")
    if not ok:
        print(f"[BOT] ❌ No se pudo enviar SMS: {info}")
        SMS_FLOW["active"] = False
        return False

    try:
        await app.send_message(
            ADMIN_ID,
            "🔐 **ToDus necesita autorización**\n\n"
            f"📱 Número: `{todus.todus_phone}`\n"
            "Se ha enviado un SMS con un código de 6 dígitos.\n\n"
            "⚠️ **Pega el código aquí** (chat privado con el bot).\n\n"
            "⏱ El código caduca en ~5 minutos.\n"
            "Escribe `/cancel_sms` para abortar.",
        )
        print(f"[BOT] ✅ mensaje enviado al admin")
    except Exception as e:
        print(f"[BOT] ❌ No pude enviar mensaje al admin: {e}")
    print(f"[BOT] 📨 SMS enviado. Esperando código del admin {ADMIN_ID}...")
    return False


def iniciar_todus_bot():
    print("[INICIANDO] Bot de ToDus S3 (Kurigram) en hilo separado...")

    def run_bot():
        global _app_instance, _bot_loop
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        _bot_loop = loop

        try:
            _app_instance = Client(
                "todus_bot_session",
                api_id=API_ID,
                api_hash=API_HASH,
                bot_token=BOT_TOKEN,
                workers=8,
                sleep_threshold=5,
                max_concurrent_transmissions=8,
            )

            register_commands(_app_instance)
            register_sync_commands(_app_instance)
            register_downloads(_app_instance)
            register_callbacks(_app_instance)
            _register_sms_handler(_app_instance)

            async def start_bot():
                await _app_instance.start()
                print("[OK] Bot de ToDus conectado y escuchando.")

                ready = await _ensure_todus_ready(_app_instance)
                if not ready:
                    print("[BOT] ⏳ Bot en espera de SMS. "
                          "El admin debe enviar el código.")

                asyncio.create_task(run_recovery_loop(_app_instance))
                await start_default_sync_tasks(_app_instance)
                print("[OK] Loop global y sincronización predeterminada iniciados.")

                await asyncio.Event().wait()

            loop.run_until_complete(start_bot())

        except Exception as error:
            print(f"[ERROR] Fallo en el hilo del bot de ToDus: {error}")
        finally:
            if _app_instance and _app_instance.is_connected:
                try:
                    loop.run_until_complete(_app_instance.stop())
                except Exception:
                    pass
            loop.close()

    bot_thread = threading.Thread(target=run_bot, daemon=True)
    bot_thread.start()
    time.sleep(2)
    print("[OK] Bot de ToDus S3 lanzado en segundo plano.")
    return _app_instance


def detener_todus_bot():
    global _app_instance
    print("[DETENIENDO] Bot de ToDus S3...")
    if _app_instance is None:
        print("[WARN] No hay instancia activa que detener.")
        return
    try:
        _app_instance.stop()
        print("[OK] Bot de ToDus S3 detenido.")
    except Exception as error:
        print(f"[ERROR] Al detener el bot de ToDus: {error}")