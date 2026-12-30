# todusx/__init__.py
"""
ToDus X client — librería completa con auto-refresh de token.

Uso rápido:
    from todusx import ToDusClient
    c = ToDusClient.from_credentials()       # carga credentials.json
    c.ensure_session()                        # connect + auto-refresh si hace falta
    ch = c.ensure_channel()                   # primer canal o crea uno
    res = c.upload_file("video.mp4")
    pub = c.publish(ch, res, caption="hola")
    print(pub["pub_id"], res["get_url"])
"""
from .client import ToDusClient
from .auth import ToDusAuth
from ._session import SessionStore

__all__ = ["ToDusClient", "ToDusAuth", "SessionStore"]
__version__ = "1.0.0"