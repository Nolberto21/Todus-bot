# todusx/publish.py
"""Canales + publicación + mensajes."""
import random
import re
import time

BLURHASH = "U6688O?Hr=xu^-w2sp-;,^VZnm-;_3xHMyt5"


def _log(tag, msg=""):
    print(f"[{tag}] {msg}")


def gen_id(n=32):
    return "".join(random.choice("0123456789abcdef") for _ in range(n))


def escape_xml(s: str) -> str:
    return (
        s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
         .replace("'", "&apos;").replace('"', "&quot;")
    )


def list_my_channels(xmpp):
    iq_id = gen_id()
    xml = f"<iq i='{iq_id}' t='get' o='ch'><query xmlns='todus:ch:my_channels:2'/></iq>"
    r = xmpp.send_iq(xml, f"i='{iq_id}'".encode(), timeout=15)
    text = r.decode(errors="replace")
    m = re.search(r"channels='([^']*)'", text)
    return [c for c in m.group(1).split(",") if c] if (m and m.group(1)) else []


def create_channel(xmpp, name, link, public=1, desc=""):
    iq_id = gen_id()
    attrs = [f"name='{escape_xml(name)}'", f"link='{escape_xml(link)}'", f"public='{public}'"]
    if desc:
        attrs.append(f"desc='{escape_xml(desc)}'")
    xml = (
        f"<iq i='{iq_id}' t='set' o='ch'>"
        f"<query xmlns='todus:ch:create' {' '.join(attrs)}/>"
        f"</iq>"
    )
    r = xmpp.send_iq(xml, f"i='{iq_id}'".encode(), timeout=20)
    text = r.decode(errors="replace")
    for pat in (r"ch_id='([^']+)'", r"channelUsername='([^']+)'"):
        m = re.search(pat, text)
        if m:
            return m.group(1)
    return ""


def publish_iq(xmpp, channel_jid, publ_xml):
    iq_id = gen_id()
    publ_esc = escape_xml(publ_xml)
    xml = (
        f"<iq t='set' i='{iq_id}' o='{channel_jid}'>"
        f"<query xmlns='todus:ch:publish' publ='{publ_esc}'/>"
        f"</iq>"
    )
    r = xmpp.send_iq(xml, f"i='{iq_id}'".encode(), timeout=25)
    text = r.decode(errors="replace")
    m = re.search(r"pub_id='([^']+)'", text)
    return {"pub_id": m.group(1) if m else "", "raw": text}


# ── builders ──
def build_msg(channel_jid, kind, get_url, name, size, caption="",
              duration=0, width=0, height=0, msg_type="c",
              thumbnail=BLURHASH, wave_sample=""):
    mid = gen_id()
    fid = gen_id()
    body = f"<b>{escape_xml(caption)}</b>" if caption else "<b/>"
    url = escape_xml(get_url)
    nm = escape_xml(name)
    k = "<k xmlns='x8'/>"

    if kind in ("picture", "profile"):
        el = (f"<image xmlns='image:n' i='{fid}' mi='{mid}' url='{url}' "
              f"n='{nm}' s='{size}' h='' w='{width}' he='{height}' tnail='{thumbnail}'/>")
    elif kind == "video":
        el = (f"<video xmlns='video:n' i='{fid}' mi='{mid}' url='{url}' "
              f"s='{size}' h='' d='{duration}' n='{nm}' w='{width}' he='{height}' "
              f"tnail='{thumbnail}'/>")
    elif kind == "voice":
        el = (f"<voice xmlns='voice:n' i='{fid}' mi='{mid}' url='{url}' "
              f"s='{size}' h='' d='{duration}' n='{nm}' ws='{escape_xml(wave_sample)}'/>")
    elif kind == "gif":
        el = (f"<gif xmlns='gif:n' i='{fid}' mi='{mid}' url='{url}' "
              f"n='{nm}' s='{size}' h='' w='{width}' he='{height}' tnail='{thumbnail}'/>")
    else:
        el = (f"<file xmlns='file:n' i='{fid}' mi='{mid}' n='{nm}' "
              f"url='{url}' s='{size}' h=''/>")
    return f"<m o='{channel_jid}' t='{msg_type}' i='{mid}' xmlns='jc'>{k}{el}{body}</m>"


def build_text_msg(channel_jid, text, msg_type="c"):
    mid = gen_id()
    return (f"<m o='{channel_jid}' t='{msg_type}' i='{mid}' xmlns='jc'>"
            f"<k xmlns='x8'/><b>{escape_xml(text)}</b></m>")