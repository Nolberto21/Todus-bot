# todusx/_session.py
"""Persistencia de credenciales + token (JSON) con auto-refresh."""
import json
import os
import time

DEFAULT_PATH = "todusx_credentials.json"


class SessionStore:
    """
    Almacena:
      username, passwd (XMPP + REST), token, expire_time, phone, toDusId
    Auto-renueva el token si expira, vía:
      1) login(username, passwd)
      2) si falla, login_with_phone_only(username)
    """

    def __init__(self, path: str = DEFAULT_PATH, auth=None, verbose=True):
        self.path = path
        self.auth = auth
        self.verbose = verbose
        self.data = {}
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
        """Renueva el token si está por expirar. Retorna True si OK."""
        if self.token_is_valid(margin):
            return True
        if not self.auth:
            raise RuntimeError("SessionStore sin auth; pasa auth=ToDusAuth()")
        user = self.username()
        if not user:
            raise RuntimeError("SessionStore sin username")

        # 1) login con passwd
        passwd = self.passwd()
        if passwd:
            res = self.auth.login(user, passwd)
            if res.get("success"):
                self._persist_login(res)
                self._log("token renovado via login()")
                return True

        # 2) fallback: phone-only
        self._log("login() falló, probando login_with_phone_only()")
        res = self.auth.login_with_phone_only(user)
        if res.get("success"):
            self._persist_login(res)
            self._log("token renovado via login_with_phone_only()")
            return True

        raise RuntimeError(f"No se pudo renovar el token: {res}")

    def _persist_login(self, res):
        self.data["token"] = res["token"]
        self.data["expire_time"] = res["expire_time"]
        # actualizar phone del JWT si falta
        if not self.data.get("phone"):
            from .auth import _jwt_payload
            p = _jwt_payload(res["token"])
            self.data["phone"] = p.get("username", self.data.get("username", ""))
            if p.get("toDusId"):
                self.data["todus_id"] = p["toDusId"]
        self.save()