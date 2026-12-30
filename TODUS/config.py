"""
config.py — Carga de config.ini, variables de entorno (.env) y secrets.
Prioridad: env (GitHub Actions secrets / .env) > secrets.json > config.ini > fallback
"""
import os
import random
import configparser

from dotenv import load_dotenv

from todus_helper import ToDusHelper

_HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(_HERE, "config.ini")
DB_FILE     = os.path.join(_HERE, "users.db")
SECRETS_FILE = os.path.join(_HERE, "secrets.json")

# ─── .env ───
load_dotenv(os.path.join(_HERE, ".env"))

# ─── secrets.json (opcional) ───
_secrets = {}
if os.path.exists(SECRETS_FILE):
    try:
        import json
        with open(SECRETS_FILE, encoding="utf-8") as f:
            _secrets = json.load(f) or {}
    except Exception as e:
        print(f"[CONFIG] Error leyendo secrets.json: {e}")
        _secrets = {}


def _secret(key: str, default: str = "") -> str:
    """Busca en env → secrets.json → default.
    En GitHub Actions, los secrets se inyectan como env vars,
    así que `os.environ.get(key)` los encuentra directamente.
    """
    v = os.environ.get(key)
    if v:
        return v
    if key in _secrets and _secrets[key]:
        return str(_secrets[key])
    return default


# ─── config.ini ───
_CFG_TMP = configparser.ConfigParser()
if os.path.exists(CONFIG_FILE):
    _CFG_TMP.read(CONFIG_FILE, encoding="utf-8")

_STORAGE_RAW = _secret(
    "STORAGE_DIR",
    _CFG_TMP.get("Bot", "storage_dir", fallback="TODUS/storage"),
)
if not os.path.isabs(_STORAGE_RAW):
    _STORAGE_RAW = os.path.join(_HERE, _STORAGE_RAW)

STORAGE_DIR = _STORAGE_RAW
LOCAL_DIR   = STORAGE_DIR
TEMP_DIR    = STORAGE_DIR


def _load_config():
    config = configparser.ConfigParser()
    if os.path.exists(CONFIG_FILE):
        config.read(CONFIG_FILE, encoding="utf-8")
    return config


cfg = _load_config()


def _int_secret(key: str, ini_section: str, ini_key: str, fallback: int) -> int:
    """Lee un entero desde env → secrets.json → config.ini → fallback."""
    raw = _secret(key)
    if raw:
        try:
            return int(raw)
        except ValueError:
            pass
    try:
        return cfg.getint(ini_section, ini_key)
    except Exception:
        return fallback


def _bool_secret(key: str, ini_section: str, ini_key: str, fallback: bool) -> bool:
    """Lee un bool desde env → secrets.json → config.ini → fallback."""
    raw = _secret(key)
    if raw:
        low = raw.strip().lower()
        if low in ("1", "true", "yes", "on", "si", "sí"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
    try:
        return cfg.getboolean(ini_section, ini_key)
    except Exception:
        return fallback


# ─── Telegram ───
API_ID    = _int_secret("API_ID",    "Telegram", "api_id",    0)
API_HASH  = _secret("API_HASH",      cfg.get("Telegram", "api_hash",  fallback=""))
BOT_TOKEN = _secret("BOT_TOKEN",     cfg.get("Telegram", "bot_token", fallback=""))

BOT_NAME = _secret("BOT_NAME", cfg.get("Bot", "bot_name", fallback="ToDus S3 Cloud"))

DAILY_QUOTA_BYTES = _int_secret(
    "DAILY_QUOTA_MB", "Bot", "daily_quota_mb", 0
) * 1024 * 1024
MAX_FILE_BYTES = _int_secret(
    "MAX_FILE_SIZE_MB", "Bot", "max_file_size_mb", 2048
) * 1024 * 1024

AUTO_RECOVERY_ENABLED = _bool_secret(
    "AUTO_RECOVERY_ENABLED", "Bot", "auto_recovery_enabled", False
)
AUTO_RECOVERY_INTERVAL = _int_secret(
    "AUTO_RECOVERY_INTERVAL_MINUTES", "Bot", "auto_recovery_interval_minutes", 60
) * 60

NAMESPACE_PREFIX = _secret(
    "NAMESPACE_PREFIX",
    cfg.get("ToDus", "namespace_prefix", fallback="nc"),
)
DEFAULT_HOST = "todus"

# ─── Admins ───
_raw_admins = _secret(
    "ADMIN_IDS",
    cfg.get("Admin", "admin_ids", fallback="0"),
)
ADMIN_IDS = {int(p.strip()) for p in _raw_admins.split(",") if p.strip().isdigit()}
ADMIN_ID = min(ADMIN_IDS) if ADMIN_IDS else 0

def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS

_root_raw = _secret(
    "ROOT_PREFIX",
    cfg.get("ToDus", "root_prefix", fallback="public/todus"),
).strip().strip("/") or "public/todus"
ROOT_PREFIX = _root_raw.replace("{admin_id}", str(ADMIN_ID))

# ─── MANTENIMIENTO ───
MAINTENANCE_MODE = _bool_secret("MAINTENANCE_MODE", "Bot", "maintenance_mode", False)
def set_maintenance(value: bool):
    global MAINTENANCE_MODE
    MAINTENANCE_MODE = bool(value)
def is_maintenance() -> bool:
    return MAINTENANCE_MODE

# ─── MODO ANÓNIMO ───
ANONIMO_ENABLED = _bool_secret("ANONIMO_ENABLED", "Bot", "anonimo_enabled", False)
def set_anonimo(value: bool):
    global ANONIMO_ENABLED
    ANONIMO_ENABLED = bool(value)
def is_anonimo() -> bool:
    return ANONIMO_ENABLED

def make_anonymous_name() -> str:
    n = random.randint(10**11, 10**13 - 1)
    return f"{n}.tar.gz"

os.makedirs(STORAGE_DIR, exist_ok=True)

# ─── HOST TODUS ───
TODUS_PHONE = _secret(
    "TODUS_PHONE",
    cfg.get("ToDus", "todus_phone", fallback=""),
)
TODUS_PASSWORD = _secret(
    "TODUS_PASSWORD",
    cfg.get("ToDus", "todus_password", fallback=""),
)
TODUS_CREDENTIALS_PATH = _secret(
    "TODUS_CREDENTIALS_PATH",
    cfg.get("ToDus", "todus_credentials_path", fallback="todusx_credentials.json"),
)

TODUS_CHANNEL_NAME = _secret(
    "TODUS_CHANNEL_NAME",
    cfg.get("ToDus", "todus_channel_name", fallback="Mi_Canal2"),
)
TODUS_CHANNEL_LINK = _secret(
    "TODUS_CHANNEL_LINK",
    cfg.get("ToDus", "todus_channel_link", fallback="mi_canal2"),
)
TODUS_CHANNEL_DESC = _secret(
    "TODUS_CHANNEL_DESC",
    cfg.get("ToDus", "todus_channel_desc", fallback="Canal de prueba"),
)
TODUS_CHANNEL_PUBLIC = _int_secret(
    "TODUS_CHANNEL_PUBLIC", "ToDus", "todus_channel_public", 1
)
TODUS_CHANNEL_CAPTION = _secret(
    "TODUS_CHANNEL_CAPTION",
    cfg.get("ToDus", "todus_channel_caption", fallback=""),
)

todus = ToDusHelper(
    namespace_prefix=NAMESPACE_PREFIX,
    max_file_size_mb=MAX_FILE_BYTES // (1024 * 1024),
    default_host=DEFAULT_HOST,
    root_prefix=ROOT_PREFIX,
    todus_phone=TODUS_PHONE,
    todus_password=TODUS_PASSWORD,
    todus_credentials_path=TODUS_CREDENTIALS_PATH,
    todus_channel_name=TODUS_CHANNEL_NAME,
    todus_channel_link=TODUS_CHANNEL_LINK,
    todus_channel_desc=TODUS_CHANNEL_DESC,
    todus_channel_public=TODUS_CHANNEL_PUBLIC,
    todus_channel_caption=TODUS_CHANNEL_CAPTION,
)

BROWSER_UA = _secret(
    "BROWSER_UA",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
)
DEFAULT_HEADERS = {
    "User-Agent": BROWSER_UA,
    "Accept": "*/*",
    "Accept-Encoding": "identity",
    "Referer": "https://www.google.com/",
}

USE_DESCRIPTION = _bool_secret("USE_DESCRIPTION", "Bot", "use_description", True)