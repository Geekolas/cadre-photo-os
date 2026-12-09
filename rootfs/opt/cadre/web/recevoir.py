"""Recevoir des photos sans ouvrir l'interface web : par un bot Telegram et par e-mail.

Tourne dans le processus de l'interface web (deux fils d'exécution légers), pour arriver
avec les mises à jour de l'appli sans nouveau service système. Aucun port à ouvrir :
le cadre va chercher les messages lui-même (long-polling Telegram, relève IMAP).

Réglages et secrets dans /data/config/recevoir.json (jamais dans le dépôt) :
  {"album": "Général", "show_now": true,
   "telegram": {"token", "bot", "offset", "allowed": {id: {"name", "account"}}, "pending": {...}},
   "mail": {"address", "password", "server", "since", "state", "allowed": {adresse: {...}}, "pending": {...}}}
"""
import datetime
import email
import email.policy
import email.utils
import hashlib
import imaplib
import json
import os
import re
import shutil
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request

import cadre_common as cc

CONFIG_FILE = os.path.join(cc.CONFIG_DIR, "recevoir.json")
TG_API = os.environ.get("CADRE_TELEGRAM_API", "https://api.telegram.org")
IMAP = imaplib.IMAP4_SSL          # remplacé dans les tests
MAIL_EVERY = 180                  # relève de la boîte toutes les 3 minutes
MAX_PHOTO = 25 * 1024 * 1024      # Telegram ne donne pas plus de 20 Mo aux bots
MAX_MAIL = 60 * 1024 * 1024
MIN_IMAGE = 15000                 # en dessous : logo, signature, pixel espion…
MAX_PENDING = 12
MAX_HELD = 6                      # photos gardées en attente par expéditeur inconnu
HOLD_DIR = os.path.join(cc.DATA_DIR, ".attente")
CHANNELS = ("telegram", "mail")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif")
VIDEO_EXT = cc.VIDEO_IN_EXT
MAX_VIDEO_MAIL = MAX_MAIL         # une vidéo jointe à un e-mail
TG_MAX_FILE = 20 * 1024 * 1024    # limite de Telegram pour les fichiers lus par un bot

_lock = threading.RLock()
_wake = {c: threading.Event() for c in CHANNELS}
_started = False
status = {c: {} for c in CHANNELS}   # état affiché dans la page Système (en mémoire)
_importer = None                     # fonction fournie par app.py
_notify = None


class TelegramError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


# --------------------------------------------------------------------------
# Réglages
# --------------------------------------------------------------------------
def load():
    d = cc.read_json(CONFIG_FILE, {}) or {}
    d.setdefault("album", cc.DEFAULT_ALBUM)
    d.setdefault("show_now", True)
    for c in CHANNELS:
        ch = d.setdefault(c, {})
        ch.setdefault("allowed", {})
        ch.setdefault("pending", {})
        ch.setdefault("blocked", {})   # liste noire : ignorés sans rien proposer
    return d


def update(fn):
    """Lecture-modification-écriture sous verrou (l'interface et les relèves écrivent)."""
    with _lock:
        d = load()
        r = fn(d)
        cc.write_json(CONFIG_FILE, d)  # fichier créé en 0600 par atomic_write
        return r


def wake(channel=None):
    for c in ([channel] if channel else CHANNELS):
        _wake[c].set()


def _now():
    return datetime.datetime.now().strftime("%d/%m à %H:%M")


def _set_status(channel, ok, message, **kw):
    st = status[channel]
    st.update(kw, ok=ok, message=message, at=_now())


def hold_id(key):
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def hold_dir(channel, key):
    """Dossier où attendent les photos d'un expéditeur inconnu, le temps qu'on l'autorise."""
    return os.path.join(HOLD_DIR, channel, hold_id(key))


def _rm_hold(channel, key):
    for base in (HOLD_DIR, os.path.join(cc.THUMBS_DIR, ".attente")):
        shutil.rmtree(os.path.join(base, channel, hold_id(key)), ignore_errors=True)


def add_pending(channel, key, name, detail="", subject="", images=()):
    """Personne inconnue qui a écrit : proposée dans la page Système, avec ses dernières
    photos gardées de côté (images = [(données, nom du fichier)]). True si nouvelle.
    Une personne de la liste noire est ignorée."""
    def f(d):
        ch = d[channel]
        if key in ch["allowed"] or key in ch["blocked"]:
            return False
        new = key not in ch["pending"]
        p = ch["pending"].pop(key, None) or {}
        files = p.get("files", [])
        hd = hold_dir(channel, key)
        for data, fn in images:
            os.makedirs(hd, exist_ok=True)
            n = p.get("seq", 0) + 1
            p["seq"] = n
            ext = os.path.splitext(fn)[1].lower()
            f_name = "%d%s" % (n, ext if ext in IMAGE_EXT + VIDEO_EXT else ".jpg")
            cc.atomic_write(os.path.join(hd, f_name), data)
            files.append({"f": f_name, "fn": fn[:80], "cap": subject})
        for old in files[:-MAX_HELD]:  # on ne garde que les plus récentes
            try:
                os.unlink(os.path.join(hd, old["f"]))
            except OSError:
                pass
        p.update(name=name[:40], detail=detail[:60], at=_now(), files=files[-MAX_HELD:],
                 hid=hold_id(key), n=p.get("n", 0) + len(images))
        if subject:
            p["subject"] = subject
        ch["pending"][key] = p  # en dernier : la plus récente
        while len(ch["pending"]) > MAX_PENDING:  # on garde les plus récentes
            oldest = next(iter(ch["pending"]))
            ch["pending"].pop(oldest)
            _rm_hold(channel, oldest)
        return new
    return update(f)


def drop_pending(channel, key):
    """Oublie une demande et les photos qui l'attendaient. Renvoie la demande."""
    p = update(lambda d: d[channel]["pending"].pop(key, None))
    _rm_hold(channel, key)
    return p


def release_pending(channel, key, pending, entry):
    """Expéditeur autorisé : ses photos en attente arrivent sur le cadre."""
    names = []
    cfg = load()
    hd = hold_dir(channel, key)
    for it in (pending or {}).get("files", []):
        try:
            with open(os.path.join(hd, it["f"]), "rb") as fh:
                data = fh.read()
            names.append(_importer(data, it.get("fn") or it["f"], cfg["album"], entry, it.get("cap") or ""))
        except Exception:
            continue
    _rm_hold(channel, key)
    if names:
        _received(channel, cfg["album"], names, entry)
    return names


def block(channel, key, name=""):
    """Liste noire : plus rien n'est proposé ni importé de cet expéditeur."""
    def f(d):
        ch = d[channel]
        p = ch["pending"].pop(key, None) or {}
        a = ch["allowed"].pop(key, None) or {}
        ch["blocked"][key] = {"name": name or p.get("name") or a.get("name") or key.split("@")[0],
                              "at": _now()}
    update(f)
    _rm_hold(channel, key)


def public_view():
    """Ce que la page Système affiche : tout sauf les secrets."""
    d = load()
    t, m = d["telegram"], d["mail"]
    return {
        "album": d["album"], "show_now": d["show_now"],
        "telegram": {"on": bool(t.get("token")), "bot": t.get("bot", ""),
                     "allowed": t["allowed"], "pending": t["pending"], "blocked": t["blocked"],
                     "status": dict(status["telegram"])},
        "mail": {"on": bool(m.get("address") and m.get("password")),
                 "address": m.get("address", ""), "server": m.get("server", ""),
                 "auto_server": imap_server({"address": m.get("address", "")}) if m.get("address") else "",
                 "allowed": m["allowed"], "pending": m["pending"], "blocked": m["blocked"],
                 "status": dict(status["mail"])},
    }


# --------------------------------------------------------------------------
# Telegram
# --------------------------------------------------------------------------
def _hide(text, token):
    return str(text).replace(token, "…") if token else str(text)


def tg_call(token, method, params=None, timeout=20):
    url = "%s/bot%s/%s" % (TG_API, token, method)
    data = urllib.parse.urlencode(params or {}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read().decode("utf-8"))
        except Exception:
            raise TelegramError(e.code, "erreur %d" % e.code)
    if not j.get("ok"):
        raise TelegramError(j.get("error_code"), _hide(j.get("description") or "erreur", token))
    return j.get("result")


class TooBig(ValueError):
    pass


def tg_download(token, file_id):
    f = tg_call(token, "getFile", {"file_id": file_id})
    if (f.get("file_size") or 0) > MAX_PHOTO or not f.get("file_path"):
        raise TooBig("fichier trop gros")
    url = "%s/file/bot%s/%s" % (TG_API, token, f["file_path"])
    with urllib.request.urlopen(url, timeout=120) as r:
        data = r.read(MAX_PHOTO + 1)
    if len(data) > MAX_PHOTO:
        raise TooBig("fichier trop gros")
    return data, os.path.basename(f["file_path"])


def tg_send(token, chat_id, text):
    try:
        tg_call(token, "sendMessage", {"chat_id": chat_id, "text": text})
    except Exception:
        pass


def tg_check_token(token):
    """Vérifie un jeton auprès de Telegram ; renvoie le nom du bot. Lève TelegramError."""
    me = tg_call(token, "getMe")
    try:
        tg_call(token, "deleteWebhook")  # sinon getUpdates est refusé
    except TelegramError:
        pass
    return me.get("username") or ""


def _photo_of(m):
    """(file_id, nom, taille) de la photo ou de la vidéo du message (en meilleure
    qualité), ou (None, None, 0)."""
    if m.get("photo"):
        best = max(m["photo"], key=lambda p: (p.get("width", 0) * p.get("height", 0), p.get("file_size", 0)))
        return best["file_id"], "telegram.jpg", best.get("file_size") or 0
    for k in ("video", "video_note"):  # vidéo, ou vidéo ronde enregistrée dans Telegram
        v = m.get(k) or {}
        if v.get("file_id"):
            return v["file_id"], v.get("file_name") or "telegram.mp4", v.get("file_size") or 0
    doc = m.get("document") or {}
    fn = doc.get("file_name") or "photo"
    mime = doc.get("mime_type") or ""
    if doc.get("file_id") and (mime.startswith(("image/", "video/")) or fn.lower().endswith(IMAGE_EXT + VIDEO_EXT)):
        return doc["file_id"], fn, doc.get("file_size") or 0
    return None, None, 0


def _is_video_name(fn):
    return (fn or "").lower().endswith(VIDEO_EXT)


WELCOME_PENDING = ("Bonjour ! Je suis un cadre photo. J'ai transmis votre demande : dès que le "
                   "propriétaire du cadre l'aura acceptée, les photos que vous m'enverrez "
                   "s'afficheront sur le cadre.")
HELP = ("Envoyez-moi des photos ou des vidéos : elles s'afficheront sur le cadre. Le texte que "
        "vous ajoutez à une photo devient sa légende.")
TOO_BIG_VIDEO = ("Cette vidéo est trop lourde pour passer par Telegram (20 Mo au plus pour un bot). "
                 "Envoyez-la depuis la page web du cadre, ou raccourcissez-la.")


def tg_handle(token, u, last_group):
    """Traite un message reçu. Renvoie le media_group_id traité (pour ne répondre
    qu'une fois à un envoi de plusieurs photos)."""
    m = u.get("message") or {}
    frm = m.get("from") or {}
    uid = str(frm.get("id") or "")
    private = (m.get("chat") or {}).get("type") == "private"
    if not uid or frm.get("is_bot"):
        return last_group
    cfg = load()
    entry = cfg["telegram"]["allowed"].get(uid)
    file_id, fname, fsize = _photo_of(m)
    if entry is None:
        if private and uid not in cfg["telegram"]["blocked"]:
            name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x) or uid
            add_pending("telegram", uid, name, "@" + frm["username"] if frm.get("username") else "")
            tg_send(token, m["chat"]["id"], WELCOME_PENDING)
        return last_group
    group = m.get("media_group_id")
    if not file_id:
        if private and (m.get("text") or m.get("animation") or m.get("sticker")):
            tg_send(token, m["chat"]["id"], HELP if m.get("text") else
                    "Seules les photos et les vidéos s'affichent sur le cadre.")
        return group
    is_vid = _is_video_name(fname) or bool(m.get("video") or m.get("video_note"))
    if is_vid and fsize > TG_MAX_FILE:
        if private:
            tg_send(token, m["chat"]["id"], TOO_BIG_VIDEO)
        return group
    try:
        data, path_name = tg_download(token, file_id)
        if fname in ("telegram.jpg", "telegram.mp4"):
            fname = path_name
        name = _importer(data, fname, cfg["album"], entry, m.get("caption") or "")
        _received("telegram", cfg["album"], [name], entry)
        if private and (not group or group != last_group):
            tg_send(token, m["chat"]["id"], "🎬 Merci ! La vidéo sera sur le cadre dans quelques minutes."
                    if is_vid else "📷 Merci, c'est sur le cadre !")
    except TooBig:
        if private:
            tg_send(token, m["chat"]["id"], TOO_BIG_VIDEO if is_vid else "Cette photo est trop lourde.")
    except Exception as e:
        if private:
            tg_send(token, m["chat"]["id"], "Je n'ai pas pu lire %s (%s)." % (
                "cette vidéo" if is_vid else "cette photo", _hide(e, token)[:100]))
    return group


def tg_poll_once(timeout=25):
    """Un appel getUpdates (attente longue côté Telegram) et le traitement des messages."""
    t = load()["telegram"]
    token = t.get("token")
    if not token:
        return False
    ups = tg_call(token, "getUpdates", {"offset": t.get("offset", 0), "timeout": timeout,
                                        "allowed_updates": json.dumps(["message"])},
                  timeout=timeout + 15)
    group = None
    for u in ups or []:
        try:
            group = tg_handle(token, u, group)
        finally:
            def f(d, uid=u["update_id"]):
                if d["telegram"].get("token") == token:
                    d["telegram"]["offset"] = uid + 1
            update(f)
    return True


def _tg_loop():
    pause = 5
    while True:
        token = load()["telegram"].get("token")
        if not token or os.path.exists(cc.AP_FILE):
            _wake["telegram"].wait(30)
            _wake["telegram"].clear()
            continue
        try:
            tg_poll_once()
            if not status["telegram"].get("ok"):
                _set_status("telegram", True, "Connecté, en attente de photos.")
            pause = 5
            continue
        except TelegramError as e:
            if e.code in (401, 404):
                msg = "Telegram refuse ce jeton : recopiez-le depuis @BotFather."
                pause = 600
            elif e.code == 409:
                msg = "Ce bot est déjà utilisé par un autre cadre ou programme."
                try:
                    tg_call(token, "deleteWebhook")
                except Exception:
                    pass
                pause = 60
            else:
                msg = "Erreur Telegram : %s" % e
                pause = min(pause * 2, 300)
            _set_status("telegram", False, msg)
        except Exception:
            _set_status("telegram", False, "Pas de connexion à Telegram pour l'instant, nouvel essai bientôt.")
            pause = min(pause * 2, 300)
        _wake["telegram"].wait(pause)
        _wake["telegram"].clear()


# --------------------------------------------------------------------------
# E-mail (IMAP)
# --------------------------------------------------------------------------
_SERVERS = {
    "gmail.com": "imap.gmail.com", "googlemail.com": "imap.gmail.com",
    "outlook.com": "outlook.office365.com", "outlook.fr": "outlook.office365.com",
    "hotmail.com": "outlook.office365.com", "hotmail.fr": "outlook.office365.com",
    "live.com": "outlook.office365.com", "live.fr": "outlook.office365.com",
    "msn.com": "outlook.office365.com",
    "yahoo.com": "imap.mail.yahoo.com", "yahoo.fr": "imap.mail.yahoo.com",
    "icloud.com": "imap.mail.me.com", "me.com": "imap.mail.me.com",
    "orange.fr": "imap.orange.fr", "wanadoo.fr": "imap.orange.fr",
    "free.fr": "imap.free.fr", "laposte.net": "imap.laposte.net", "sfr.fr": "imap.sfr.fr",
    "gmx.fr": "imap.gmx.net", "gmx.com": "imap.gmx.net",
}
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def imap_server(m):
    if (m.get("server") or "").strip():
        return m["server"].strip()
    dom = (m.get("address") or "").rpartition("@")[2].lower()
    return _SERVERS.get(dom, "imap." + dom if dom else "")


def clean_subject(s):
    s = " ".join((s or "").split())
    s = re.sub(r"^((re|fwd?|tr|transf|wg|aw)\s*:\s*)+", "", s, flags=re.I)
    return s[:60]


def is_allowed_address(addr):
    return re.match(r"^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$", addr or "", re.I) is not None


def mail_images(msg):
    """Photos et vidéos d'un e-mail (pièces jointes et images dans le texte) : [(données, nom)].
    Les petites images (logos, signatures) et les formats animés sont ignorés."""
    out = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        fn = part.get_filename() or ""
        if ctype.startswith("video/") or _is_video_name(fn):
            data = part.get_payload(decode=True)
            if data and len(data) <= MAX_VIDEO_MAIL:
                out.append((data, fn or "mail" + mimetype_ext(ctype)))
            continue
        if not (ctype.startswith("image/") or fn.lower().endswith(IMAGE_EXT)):
            continue
        if ctype in ("image/gif", "image/svg+xml", "image/x-icon", "image/bmp"):
            continue
        data = part.get_payload(decode=True)
        if not data or len(data) < MIN_IMAGE or len(data) > MAX_PHOTO:
            continue
        out.append((data, fn or "mail" + mimetype_ext(ctype)))
    return out


def mail_handle(raw):
    """Traite un e-mail brut. Renvoie le nombre de photos ajoutées, ou None si
    l'expéditeur n'est pas autorisé. Les photos d'un inconnu attendent dans la page
    Système qu'on l'autorise (elles arrivent alors) ou qu'on le bloque."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    name, addr = email.utils.parseaddr(str(msg.get("From") or ""))
    addr = addr.strip().lower()
    cfg = load()
    entry = cfg["mail"]["allowed"].get(addr)
    auth = " ".join(str(h) for h in (msg.get_all("Authentication-Results") or [])).lower()
    if "dmarc=fail" in auth or addr in cfg["mail"]["blocked"]:  # usurpation, liste noire
        return None
    caption = clean_subject(str(msg.get("Subject") or ""))
    images = mail_images(msg)
    if entry is None:
        if images and is_allowed_address(addr):  # sans photo : rien à proposer
            add_pending("mail", addr, name or addr.split("@")[0], addr, caption, images)
        return None
    names = []
    for data, fn in images:
        try:
            names.append(_importer(data, fn, cfg["album"], entry, caption))
        except Exception:
            continue
    if names:
        _received("mail", cfg["album"], names, entry)
    return len(names)


def mimetype_ext(ctype):
    return {"image/png": ".png", "image/webp": ".webp", "image/heic": ".heic",
            "image/heif": ".heif", "video/mp4": ".mp4", "video/quicktime": ".mov",
            "video/3gpp": ".3gp", "video/webm": ".webm", "video/x-matroska": ".mkv"}.get(
        ctype, ".mp4" if ctype.startswith("video/") else ".jpg")


def mail_check_once():
    """Relève la boîte : traite les messages arrivés depuis la dernière relève (par UID,
    pour ne rien manquer même si quelqu'un lit la boîte sur son téléphone)."""
    m = load()["mail"]
    if not (m.get("address") and m.get("password")):
        return None
    server = imap_server(m)
    pwd = m["password"].replace(" ", "") if "gmail" in server else m["password"]
    conn = IMAP(server, 993, timeout=60)
    added = 0
    try:
        conn.login(m["address"], pwd)
        conn.select("INBOX")
        validity = (conn.response("UIDVALIDITY")[1] or [b""])[0]
        validity = validity.decode() if isinstance(validity, bytes) else str(validity or "")
        st = m.get("state") or {}
        last = int(st.get("last", 0)) if st.get("validity") == validity else 0
        if last:
            crit = "UID %d:*" % (last + 1)
        else:  # première relève : les messages arrivés depuis que la boîte a été configurée
            since = datetime.date.fromisoformat(m.get("since") or datetime.date.today().isoformat())
            crit = "SINCE %02d-%s-%d" % (since.day, _MONTHS[since.month - 1], since.year)
        typ, data = conn.uid("search", None, crit)
        uids = sorted(int(x) for x in (data[0] or b"").split() if int(x) > last)
        for uid in uids[:40]:
            typ, d = conn.uid("fetch", str(uid), "(RFC822.SIZE)")
            msize = re.search(rb"RFC822\.SIZE (\d+)", d[0] if isinstance(d[0], bytes) else d[0][0])
            if not msize or int(msize.group(1)) <= MAX_MAIL:
                typ, d = conn.uid("fetch", str(uid), "(BODY.PEEK[])")
                raw = next((x[1] for x in d if isinstance(x, tuple)), None)
                if raw:
                    n = mail_handle(raw)
                    if n is not None:
                        added += n
                        conn.uid("store", str(uid), "+FLAGS", "(\\Seen)")

            def f(d, uid=uid):
                if d["mail"].get("address") == m["address"]:
                    d["mail"]["state"] = {"validity": validity, "last": uid}
            update(f)
        if not uids and not last:  # boîte vide : on retient où on en est
            typ, d = conn.uid("search", None, "ALL")
            top = max([int(x) for x in (d[0] or b"").split()] or [0])

            def f(d):
                if d["mail"].get("address") == m["address"]:
                    d["mail"]["state"] = {"validity": validity, "last": top}
            update(f)
    finally:
        try:
            conn.logout()
        except Exception:
            pass
    return added


def mail_test(address, password, server=""):
    """Essaie de se connecter ; renvoie None si c'est bon, sinon un message d'erreur."""
    srv = imap_server({"address": address, "server": server})
    if not srv:
        return "Adresse invalide."
    if "gmail" in srv:
        password = password.replace(" ", "")
    try:
        conn = IMAP(srv, 993, timeout=30)
    except (OSError, imaplib.IMAP4.error):
        return "Serveur %s injoignable. Indiquez le serveur IMAP de votre messagerie." % srv
    try:
        conn.login(address, password)
        return None
    except imaplib.IMAP4.error:
        if "gmail" in srv:
            return ("Gmail refuse la connexion. Il faut un « mot de passe d'application » "
                    "(compte Google > Sécurité > Validation en deux étapes > Mots de passe des applications).")
        return "Connexion refusée : vérifiez l'adresse et le mot de passe."
    except OSError:
        return "Serveur %s injoignable." % srv
    finally:
        try:
            conn.logout()
        except Exception:
            pass


def _mail_loop():
    while True:
        m = load()["mail"]
        if m.get("address") and m.get("password") and not os.path.exists(cc.AP_FILE):
            try:
                n = mail_check_once()
                prev = status["mail"].get("count", 0)
                _set_status("mail", True, "Boîte relevée." if not n else
                            "%d photo%s reçue%s." % (n, "s" if n > 1 else "", "s" if n > 1 else ""),
                            count=prev + (n or 0))
            except imaplib.IMAP4.error:
                _set_status("mail", False, "La messagerie refuse la connexion : vérifiez le mot de passe.")
            except (OSError, socket.timeout):
                _set_status("mail", False, "Messagerie injoignable pour l'instant, nouvel essai bientôt.")
            except Exception as e:
                _set_status("mail", False, "Erreur : %s" % str(e)[:120])
        _wake["mail"].wait(MAIL_EVERY)
        _wake["mail"].clear()


# --------------------------------------------------------------------------
def _received(channel, album, names, entry):
    st = status[channel]
    st["last_photo"] = "%s, le %s" % (entry.get("name") or "?", _now())
    if _notify:
        try:
            _notify(album, names)
        except Exception:
            pass


def start(importer, notify=None):
    """Lance les deux relèves en arrière-plan. importer(data, nom, album, entrée, légende)
    enregistre une photo et renvoie son nom ; notify(album, noms) prévient l'afficheur."""
    global _started, _importer, _notify
    _importer, _notify = importer, notify
    if _started:
        return
    _started = True
    for fn in (_tg_loop, _mail_loop):
        threading.Thread(target=fn, daemon=True, name=fn.__name__).start()


def set_importer(importer, notify=None):
    """Pour les tests : branche les fonctions sans lancer les relèves."""
    global _importer, _notify
    _importer, _notify = importer, notify
