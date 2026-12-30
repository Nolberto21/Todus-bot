# todusx/_session.py
"""Persistencia de credenciales + token (JSON) con auto-refresh y SMS flow."""
import json
import os
import time

DEFAULT_PATH = "todusx_credentials.json"


class SessionStore:
    """
    Almacena:
      username, passwd (XMPP + REST), token, expire_time, phone, toDusId

    Auto-renueva el token si expira:
      1) login(username, passwd)
      2) si no hay passwd → marca needs_sms=True y espera a que se lo pasen
    """

    def __init__(self, path: str = DEFAULT_PATH, auth=None, verbose=True):
        self.path = path
        self.auth = auth
        self.verbose = verbose
        self.data = {}
        self.needs_sms = False
        self.sms_pending_phone = ""
        if os.path.exists(path):
            self._load()

    def _log(self, msg):
        if self.verbose:
            print(f"[SESSION] {msg}")

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)
            self._log(f"cargado {self.path}")
        except Exception as e:
            self._log(f"error cargando: {e}")
            self.data = {}

    def save(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2)
        self._log(f"guardado {self.path}")

    # ── getters/setters ──
    def get(self, key, default=""):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        self.save()

    def username(self):
        return self.data.get("username", "")

    def passwd(self):
        return self.data.get("passwd", "")

    def token(self):
        return self.data.get("token", "")

    def expire_time(self):
        return int(self.data.get("expire_time", 0) or 0)

    def phone(self):
        return self.data.get("phone", "") or self.username()

    def to_dus_id(self):
        return self.data.get("todus_id", "")

    # ── token logic ──
    def token_is_valid(self, margin=300):
        t = self.token()
        exp = self.expire_time()
        return bool(t) and (time.time() + margin < exp)

    def refresh_if_needed(self, margin=300):
        """
        Renueva el token si está por expirar.
        Retorna (True, None) si OK.
        Retorna (False, "needs_sms") si falta passwd o login falló → hay que pedir SMS.
        """
        if self.token_is_valid(margin):
            return True, None

        if not self.auth:
            return False, {"error": "SessionStore sin auth"}

        user = self.username()
        if not user:
            return False, {"error": "SessionStore sin username"}

        passwd = self.passwd()
        if not passwd:
            self.needs_sms = True
            self.sms_pending_phone = user
            self._log("sin passwd → necesita SMS")
            return False, "needs_sms"

        res = self.auth.login(user, passwd)
        if res.get("success"):
            self._persist_login(res)
            self._log("token renovado via login()")
            return True, None

        # login falló (passwd caducado o inválido) → pedir SMS nuevo
        self.needs_sms = True
        self.sms_pending_phone = user
        self._log(f"login() falló ({res.get('http')}) → necesita SMS")
        return False, "needs_sms"

    def _persist_login(self, res):
        self.data["token"] = res["token"]
        self.data["expire_time"] = res["expire_time"]
        if not self.data.get("phone"):
            from .auth import _jwt_payload
            p = _jwt_payload(res["token"])
            self.data["phone"] = p.get("username", self.data.get("username", ""))
            if p.get("toDusId"):
                self.data["todus_id"] = p["toDusId"]
        self.save()

    # ── SMS flow ──
    def request_sms(self):
        """Llama reserve() → envía SMS. Marca needs_sms=True."""
        if not self.auth:
            return False, {"error": "sin auth"}
        user = self.username()
        if not user:
            return False, {"error": "sin username"}
        r = self.auth.reserve(user)
        if r.status_code != 200:
            return False, {"http": r.status_code, "body": r.text[:200]}
        self.needs_sms = True
        self.sms_pending_phone = user
        return True, {"sent_to": user}

    def finish_sms(self, code: str):
        """
        Completa el register con el código SMS y hace login.
        Retorna (True, {"passwd", "token"}) o (False, error_dict).
        """
        if not self.auth:
            return False, {"error": "sin auth"}
        user = self.username()
        if not user:
            return False, {"error": "sin username"}
        info = self.auth.register(user, code)
        if "error" in info:
            return False, info
        passwd = info.get("passwd", "")
        if not passwd:
            return False, {"error": "no passwd in response"}
        self.data["passwd"] = passwd
        self.data["token"] = ""
        self.data["expire_time"] = 0
        self.needs_sms = False
        self.save()

        res = self.auth.login(user, passwd)
        if res.get("success"):
            self._persist_login(res)
            return True, {"passwd": passwd, "token": res["token"]}
        return False, res