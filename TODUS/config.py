"""
config.py — Carga de config.ini y variables de entorno (.env > config.ini).
"""
import os
import random
import configparser

from dotenv import load_dotenv

from todus_helper import ToDusHelper

_HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(_HERE, "config.ini")
DB_FILE     = os.path.join(_HERE, "users.db")

# ─── Carpeta ÚNICA (antes TEMP_DIR + LOCAL_DIR) ───
_CFG_TMP = configparser.ConfigParser()
if os.path.exists(CONFIG_FILE):
    _CFG_TMP.read(CONFIG_FILE, encoding="utf-8")
_STORAGE_RAW = _CFG_TMP.get("Bot", "storage_dir", fallback="TODUS/storage")
if not os.path.isabs(_STORAGE_RAW):
    _STORAGE_RAW = os.path.join(_HERE, _STORAGE_RAW)

STORAGE_DIR = _STORAGE_RAW
LOCAL_DIR   = STORAGE_DIR      # alias de compatibilidad
TEMP_DIR    = STORAGE_DIR      # alias de compatibilidad

load_dotenv(os.path.join(_HERE, ".env"))


def _load_config():
    config = configparser.ConfigParser()
    if os.path.exists(CONFIG_FILE):
        config.read(CONFIG_FILE, encoding="utf-8")
    return config


cfg = _load_config()

API_ID    = int(os.environ.get("API_ID",    cfg.get("Telegram", "api_id",    fallback="0")))
API_HASH  =     os.environ.get("API_HASH",  cfg.get("Telegram", "api_hash",  fallback=""))
BOT_TOKEN =     os.environ.get("BOT_TOKEN", cfg.get("Telegram", "bot_token", fallback=""))

BOT_NAME = cfg.get("Bot", "bot_name", fallback="ToDus S3 Cloud")

DAILY_QUOTA_BYTES = cfg.getint("Bot", "daily_quota_mb", fallback=0) * 1024 * 1024
MAX_FILE_BYTES    = cfg.getint("Bot", "max_file_size_mb", fallback=2048) * 1024 * 1024

AUTO_RECOVERY_ENABLED  = cfg.getboolean("Bot", "auto_recovery_enabled", fallback=True)
AUTO_RECOVERY_INTERVAL = cfg.getint("Bot", "auto_recovery_interval_minutes", fallback=60) * 60

NAMESPACE_PREFIX  = cfg.get("ToDus", "namespace_prefix",  fallback="nc")
DEFAULT_HOST      = cfg.get("ToDus", "default_host",      fallback="todus").lower()
STICKERS_BASE_URL = cfg.get("ToDus", "stickers_base_url", fallback="https://stickers.todus.cu").rstrip("/")
STREAM_BASE_URL   = cfg.get("ToDus", "stream_base_url",   fallback="https://s3.todus.cu/stream").rstrip("/")

_env_admins = os.environ.get("ADMIN_IDS", "")
if _env_admins:
    ADMIN_IDS = {int(p.strip()) for p in _env_admins.split(",") if p.strip().isdigit()}
else:
    raw_admins = cfg.get("Admin", "admin_ids", fallback="0")
    ADMIN_IDS = {int(p.strip()) for p in raw_admins.split(",") if p.strip().isdigit()}

ADMIN_ID = min(ADMIN_IDS) if ADMIN_IDS else 0

def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS

_root_raw = (cfg.get("ToDus", "root_prefix", fallback="public/todus").strip().strip("/")) or "public/todus"
ROOT_PREFIX = _root_raw.replace("{admin_id}", str(ADMIN_ID))

# ─── MANTENIMIENTO ───
MAINTENANCE_MODE = False
def set_maintenance(value: bool):
    global MAINTENANCE_MODE
    MAINTENANCE_MODE = bool(value)
def is_maintenance() -> bool:
    return MAINTENANCE_MODE

# ─── MODO ANÓNIMO (camufla archivos) ───
ANONIMO_ENABLED = cfg.getboolean("Bot", "anonimo_enabled", fallback=False)
def set_anonimo(value: bool):
    global ANONIMO_ENABLED
    ANONIMO_ENABLED = bool(value)
def is_anonimo() -> bool:
    return ANONIMO_ENABLED

def make_anonymous_name() -> str:
    """Nombre aleatorio tipo 738291045612.tar.gz"""
    n = random.randint(10**11, 10**13 - 1)
    return f"{n}.tar.gz"

os.makedirs(STORAGE_DIR, exist_ok=True)

# ─── HOST TODUS (XMPP / channels) ───
TODUS_PHONE = os.environ.get(
    "TODUS_PHONE", cfg.get("ToDus", "todus_phone", fallback="")
)
TODUS_PASSWORD = os.environ.get(
    "TODUS_PASSWORD", cfg.get("ToDus", "todus_password", fallback="")
)

TODUS_CHANNEL_NAME = cfg.get("ToDus", "todus_channel_name", fallback="Mi_Canal2")
TODUS_CHANNEL_LINK = cfg.get("ToDus", "todus_channel_link", fallback="mi_canal2")
TODUS_CHANNEL_DESC = cfg.get("ToDus", "todus_channel_desc", fallback="Canal de prueba")
TODUS_CHANNEL_PUBLIC = cfg.getint("ToDus", "todus_channel_public", fallback=1)
TODUS_CHANNEL_CAPTION = cfg.get("ToDus", "todus_channel_caption", fallback="")

todus = ToDusHelper(
    namespace_prefix=NAMESPACE_PREFIX,
    max_file_size_mb=MAX_FILE_BYTES // (1024 * 1024),
    default_host=DEFAULT_HOST,
    stickers_base_url=STICKERS_BASE_URL,
    stream_base_url=STREAM_BASE_URL,
    root_prefix=ROOT_PREFIX,
    todus_phone=TODUS_PHONE,
    todus_password=TODUS_PASSWORD,
    todus_channel_name=TODUS_CHANNEL_NAME,
    todus_channel_link=TODUS_CHANNEL_LINK,
    todus_channel_desc=TODUS_CHANNEL_DESC,
    todus_channel_public=TODUS_CHANNEL_PUBLIC,
    todus_channel_caption=TODUS_CHANNEL_CAPTION,
)

BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
DEFAULT_HEADERS    = {"User-Agent": BROWSER_UA, "Accept": "*/*",
                      "Accept-Encoding": "identity",
                      "Referer": "https://www.google.com/"}
MEDIAFIRE_HEADERS  = {**DEFAULT_HEADERS, "Referer": "https://www.mediafire.com/"}
FACEBOOK_HEADERS   = {**DEFAULT_HEADERS, "Referer": "https://www.facebook.com/"}
INSTAGRAM_HEADERS  = {**DEFAULT_HEADERS, "Referer": "https://www.instagram.com/"}
YOUTUBE_HEADERS    = {**DEFAULT_HEADERS, "Referer": "https://www.youtube.com/"}
MEGA_HEADERS       = {**DEFAULT_HEADERS, "Referer": "https://mega.nz/"}

USE_DESCRIPTION = True