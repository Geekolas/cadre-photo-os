#!/usr/bin/env python3
"""Interface web locale du cadre photo (Flask)."""
import datetime
import functools
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import zipfile
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cadre_common as cc  # noqa: E402
import recevoir  # noqa: E402
import video  # noqa: E402

from flask import (Flask, Response, abort, flash, g, jsonify, redirect, render_template,  # noqa: E402
                   request, stream_with_context, send_from_directory, session, url_for)
from PIL import Image, ImageOps  # noqa: E402
from werkzeug.security import check_password_hash, generate_password_hash  # noqa: E402

try:
    import pillow_heif  # type: ignore
    pillow_heif.register_heif_opener()
    HAVE_HEIF = True
except Exception:
    HAVE_HEIF = False

try:
    RESAMPLE = Image.Resampling.LANCZOS
except AttributeError:
    RESAMPLE = Image.LANCZOS

AUTH_FILE = os.path.join(cc.CONFIG_DIR, "auth.json")
SECRET_FILE = os.path.join(cc.CONFIG_DIR, "secret.key")
INCOMING = os.path.join(cc.DATA_DIR, ".incoming")
FONT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fonts")
ON_DEVICE = os.environ.get("CADRE_ON_DEVICE", "0") == "1"

cc.ensure_dirs()
os.makedirs(INCOMING, exist_ok=True)
if ON_DEVICE:
    # fichiers envoyés (vidéos de plusieurs centaines de Mo) : sur la carte SD, pas en mémoire
    tempfile.tempdir = INCOMING

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 600 * 1024 * 1024  # 600 Mo par fichier (vidéos)


def _secret():
    try:
        return open(SECRET_FILE, "rb").read()
    except OSError:
        k = secrets.token_bytes(32)
        cc.atomic_write(SECRET_FILE, k)
        return k


app.secret_key = _secret()
app.permanent_session_lifetime = datetime.timedelta(days=90)


# --------------------------------------------------------------------------
# Comptes : un ou plusieurs administrateurs, et des membres (la famille) qui
# peuvent ajouter des photos et gérer les leurs, sans accès aux réglages.
# auth.json = {"users": {"cle": {"name", "hash", "role", "gen"}}}
# --------------------------------------------------------------------------
ROLES = ("admin", "membre")
OWNERS_FILE = os.path.join(cc.CONFIG_DIR, "owners.json")
_lock = threading.Lock()


def clean_name(name):
    return " ".join((name or "").split())[:30]


def user_key(name):
    return clean_name(name).casefold()


def load_users():
    d = cc.read_json(AUTH_FILE, {}) or {}
    if isinstance(d.get("users"), dict):
        return d["users"]
    if d.get("admin"):  # ancien format : un seul mot de passe administrateur
        return {"admin": {"name": "admin", "hash": d["admin"], "role": "admin", "gen": 0}}
    return {}


def save_users(users):
    cc.write_json(AUTH_FILE, {"users": users})


def has_password():
    return bool(load_users())


GUEST_NAME = "Invité"


def current_user():
    """Utilisateur de la session, relu à chaque requête : un compte supprimé ou un
    mot de passe changé déconnecte aussitôt les sessions ouvertes. Un invité (entré par
    le QR code) n'est valable que tant que son jeton est celui de l'accès invité actif."""
    if "me" not in g:
        g.me = None
        k = session.get("user")
        u = load_users().get(k) if k else None
        if u and session.get("gen") == u.get("gen", 0):
            g.me = dict(u, key=k, admin=u.get("role") == "admin", guest=False)
        elif session.get("guest") and session.get("guest") == cc.invite_token():
            g.me = {"key": "invite:" + session.get("gid", ""), "name": GUEST_NAME,
                    "role": "invite", "admin": False, "guest": True}
    return g.me


def display_name(key, users):
    if key and key.startswith("invite:"):
        return GUEST_NAME
    if key and key.startswith("recu:"):  # reçue par Telegram ou e-mail, sans compte associé
        return key[5:]
    return (users.get(key) or {}).get("name", "") if key else ""


def _open_session(key, u):
    session.permanent = True
    session["user"] = key
    session["gen"] = u.get("gen", 0)
    g.pop("me", None)


def login_required(f=None, admin=False):
    if f is None:
        return functools.partial(login_required, admin=admin)

    @functools.wraps(f)
    def wrapper(*a, **kw):
        api = request.path.startswith("/api/")
        if not has_password():
            if api:
                return jsonify(error="configuration initiale requise"), 401
            return redirect(url_for("setup"))
        me = current_user()
        if not me:
            if api:
                return jsonify(error="non connecté"), 401
            return redirect(url_for("login", next=request.path))
        if f.__name__ in GUEST_FORBIDDEN and me["guest"]:
            if api:
                return jsonify(error="non disponible pour un invité"), 403
            return redirect(url_for("index"))
        if admin and not me["admin"]:
            if api:
                return jsonify(error="réservé aux administrateurs"), 403
            flash("Cette page est réservée aux administrateurs du cadre.")
            return redirect(url_for("index"))
        return f(*a, **kw)
    return wrapper


admin_required = login_required(admin=True)
GUEST_FORBIDDEN = {"comptes", "api_users"}  # un invité n'a pas de compte à gérer


# Qui a ajouté quelle photo : {"album/nom.jpg": "cle"}
def owners():
    return cc.read_json(OWNERS_FILE, {}) or {}


def _update_owners(fn):
    with _lock:
        o = owners()
        fn(o)
        cc.write_json(OWNERS_FILE, o)


def can_edit(me, album, name, o=None):
    return me["admin"] or (o if o is not None else owners()).get(album + "/" + name) == me["key"]


def guest_albums(s=None):
    """Albums ouverts aux invités (QR sans compte) : tous, ou ceux choisis par
    l'administrateur dans Affichage (éventuellement aucun)."""
    s = cc.load_settings() if s is None else s
    albums = cc.list_albums()
    if s.get("guest_all", True):
        return albums
    allowed = set(s.get("guest_albums") or [])
    return [a for a in albums if a in allowed]


def visible_albums(me):
    """Albums qu'un utilisateur peut voir : tous pour un compte, ceux ouverts aux
    invités pour un invité."""
    return guest_albums() if me and me["guest"] else cc.list_albums()


def album_visible(me, album):
    return not (me and me["guest"]) or album in guest_albums()


@app.before_request
def captive_portal():
    # en mode point d'accès, toute adresse inconnue renvoie vers le cadre :
    # le téléphone affiche alors automatiquement la page de configuration
    if os.path.exists(cc.AP_FILE):
        host = (request.host or "").split(":")[0].lower()
        if host not in ("10.42.0.1", socket.gethostname().lower() + ".local", "localhost"):
            return redirect("http://10.42.0.1/", code=302)
    return None


@app.before_request
def csrf_check():
    # protection simple : les requêtes POST doivent venir de nos propres pages
    if request.method == "POST":
        tok = request.headers.get("X-Csrf") or request.form.get("csrf")
        if request.endpoint in ("login", "setup"):
            return None
        if not tok or tok != session.get("csrf"):
            abort(403)


@app.context_processor
def inject():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return {"csrf": session["csrf"], "hostname": socket.gethostname(),
            "ap_mode": os.path.exists(cc.AP_FILE), "me": current_user()}


def _check_password(p):
    if len(p) < 6:
        return "Le mot de passe doit faire au moins 6 caractères."
    return None


@app.route("/premier-demarrage", methods=["GET", "POST"])
def setup():
    if has_password():
        return redirect(url_for("index"))
    err = None
    name = clean_name(request.form.get("name", ""))
    if request.method == "POST":
        p1, p2 = request.form.get("p1", ""), request.form.get("p2", "")
        if not name:
            err = "Choisissez un nom pour votre compte."
        else:
            err = _check_password(p1)
        if not err and p1 != p2:
            err = "Les deux mots de passe ne correspondent pas."
        if not err:
            u = {"name": name, "hash": generate_password_hash(p1), "role": "admin", "gen": 0}
            save_users({user_key(name): u})
            _open_session(user_key(name), u)
            return redirect(url_for("systeme") if os.path.exists(cc.AP_FILE) else url_for("index"))
    return render_template("setup.html", err=err, name=name)


@app.route("/connexion", methods=["GET", "POST"])
def login():
    if not has_password():
        return redirect(url_for("setup"))
    err = None
    users = load_users()
    name = clean_name(request.form.get("name", ""))
    if request.method == "POST":
        k = user_key(name)
        if not k and len(users) == 1:  # un seul compte : le nom est facultatif
            k = next(iter(users))
        u = users.get(k)
        if u and check_password_hash(u["hash"], request.form.get("p", "")):
            _open_session(k, u)
            nxt = request.args.get("next") or "/"
            if os.path.exists(cc.AP_FILE) and nxt == "/" and u.get("role") == "admin":
                nxt = url_for("systeme")  # Wi-Fi perdu : directement au choix du réseau
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/")
        time.sleep(1)
        err = "Nom ou mot de passe incorrect."
    return render_template("login.html", err=err, name=name, single=len(users) == 1)


@app.route("/invite/<token>")
def invite(token):
    """Entrée par le QR code invité : session sans compte, limitée à l'ajout de photos."""
    me = current_user()
    if me and not me["guest"]:
        return redirect(url_for("index"))  # déjà connecté avec un vrai compte
    cur = cc.invite_token()
    if not cur or not secrets.compare_digest(token, cur):
        time.sleep(1)
        flash("Ce QR code invité n'est plus valable. Demandez au propriétaire du cadre.")
        return redirect(url_for("login"))
    session.clear()
    session.permanent = True
    session["guest"] = cur
    session["gid"] = secrets.token_hex(4)
    g.pop("me", None)
    return redirect(url_for("index"))


@app.route("/deconnexion")
def logout():
    session.clear()
    return redirect(url_for("login"))


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------
@app.route("/")
@login_required
def index():
    me = current_user()
    albums = visible_albums(me)
    album = request.args.get("album") or (albums[0] if albums else cc.DEFAULT_ALBUM)
    if album not in albums:
        album = albums[0] if albums else cc.DEFAULT_ALBUM
    if not albums and me["guest"]:
        album = None  # aucun album ouvert aux invités
    photos = cc.list_photos(album)[::-1] if album else []  # plus récentes d'abord
    s = cc.load_settings()
    counts = {a: len(cc.list_photos(a)) for a in albums}
    o = owners()
    users = load_users()
    by = {}
    for p in photos:
        k = o.get(album + "/" + p)
        by[p] = {"name": display_name(k, users),
                 "mine": can_edit(me, album, p, o)}
    nb_masquees = sum(len(v) for v in _my_hidden(me, o).values())
    return render_template("index.html", albums=albums, album=album, photos=photos,
                           counts=counts, diffuses=s.get("albums") or [], by=by,
                           heic=True, nb_masquees=nb_masquees)


def _my_hidden(me, o=None):
    """Photos masquées que l'utilisateur peut réafficher : toutes pour un
    administrateur, celles qu'il a ajoutées pour un membre ou un invité."""
    o = owners() if o is None else o
    out = {}
    visible = set(visible_albums(me))
    for a, names in cc.list_hidden().items():
        if me["guest"] and a not in visible:
            continue
        mine = [n for n in names if can_edit(me, a, n, o)]
        if mine:
            out[a] = mine
    return out


@app.route("/masquees")
@login_required
def masquees():
    o, me = owners(), current_user()
    users = load_users()
    hidden = _my_hidden(me, o)
    by = {a + "/" + n: display_name(o.get(a + "/" + n), users) for a in hidden for n in hidden[a]}
    return render_template("masquees.html", hidden=hidden, by=by)


@app.route("/reglages", methods=["GET", "POST"])
@admin_required
def reglages():
    s = cc.load_settings()
    if request.method == "POST":
        f = request.form
        try:
            unit = int(f.get("interval_unit", "1"))
            s["interval"] = max(5, min(86400, int(float(f.get("interval", "15")) * unit)))
        except ValueError:
            pass
        s["order"] = f.get("order") if f.get("order") in ("random", "date", "name") else "random"
        s["transition"] = f.get("transition") if f.get("transition") in ("fade", "slide", "black", "random") else "none"
        s["transition_speed"] = f.get("transition_speed") if f.get("transition_speed") in ("fast", "slow") else "normal"
        s["motion"] = bool(f.get("motion"))
        s["fit"] = "cover" if f.get("fit") == "cover" else "contain"
        s["blur_background"] = bool(f.get("blur_background"))
        try:
            r = int(f.get("rotation", "0"))
            s["rotation"] = r if r in (0, 90, 180, 270) else 0
        except ValueError:
            s["rotation"] = 0
        s["pair_photos"] = bool(f.get("pair_photos"))
        s["video_sound"] = bool(f.get("video_sound"))
        try:
            vm = int(f.get("video_max", s.get("video_max", 60)))
            s["video_max"] = vm if vm in cc.VIDEO_MAX_CHOICES else 60
        except ValueError:
            pass
        if f.get("video_repeat") in cc.VIDEO_REPEAT_CHOICES:
            s["video_repeat"] = f.get("video_repeat")
        s["albums"] = [a for a in f.getlist("albums") if a in cc.list_albums()]
        _text_settings(s, f)
        s["event_mode"] = bool(f.get("event_mode"))
        s["schedule_enabled"] = bool(f.get("schedule_enabled"))
        mode = f.get("qr_mode") if f.get("qr_mode") in ("off", "standard", "invite") else "off"
        if mode != "invite":
            _new_invite(False)  # désactiver = les invités connectés sont déconnectés
        elif s.get("qr_mode") != "invite" or not os.path.exists(cc.INVITE_FILE):
            _new_invite(True)  # réactiver = nouveau QR code, l'ancien ne marche plus
        s["qr_mode"] = mode
        s["qr_corner"] = f.get("qr_corner") if f.get("qr_corner") in ("tr", "tl", "br", "bl") else "tr"
        s["qr_size"] = f.get("qr_size") if f.get("qr_size") in ("s", "m", "l") else "m"
        s["guest_all"] = f.get("guest_all", "1") != "0"
        s["guest_albums"] = [a for a in f.getlist("guest_albums") if a in cc.list_albums()]
        for k in ("schedule_on", "schedule_off"):
            v = f.get(k, "")
            if len(v) == 5 and v[2] == ":":
                s[k] = v
        cc.save_settings(s)
        flash("Réglages enregistrés : le cadre les applique tout de suite.")
        return redirect(url_for("reglages"))
    return render_template("reglages.html", s=s, albums=cc.list_albums(),
                           screen=cc.read_json(cc.SCREEN_FILE, {}) or {},
                           qr_link=cc.qr_url(s.get("qr_mode"), _ip_for_qr(), cc.invite_token()))


def _text_settings(s, f):
    """Heure, date du jour et date de la photo : chacune ses réglages, valeurs
    inconnues ignorées."""
    s.pop("show_clock", None)  # ancien réglage commun
    for p, show, formats in (("time", "show_time", cc.TIME_FORMATS), ("date", "show_date", cc.DATE_FORMATS),
                             ("photo", "show_caption", cc.PHOTO_FORMATS)):
        s[show] = bool(f.get(show))
        s[p + "_italic"] = bool(f.get(p + "_italic"))
        for k, ok in (("pos", cc.TEXT_POSITIONS), ("size", cc.TEXT_SIZES), ("font", cc.TEXT_FONTS),
                      ("weight", cc.TEXT_WEIGHTS), ("effect", cc.TEXT_EFFECTS), ("format", formats)):
            if f.get(p + "_" + k) in ok:
                s[p + "_" + k] = f.get(p + "_" + k)
        c = (f.get(p + "_color") or "").lower()
        if len(c) == 7 and c[0] == "#" and all(x in "0123456789abcdef" for x in c[1:]):
            s[p + "_color"] = c


@app.route("/police/<name>")
@admin_required
def police(name):
    """Polices de l'heure et de la date, pour l'aperçu de la page Affichage."""
    if name in ("dejavu.ttf", "dejavu-bold.ttf"):  # « Classique » : police du système
        name = "DejaVuSans%s.ttf" % ("-Bold" if "bold" in name else "")
        return send_from_directory("/usr/share/fonts/truetype/dejavu", name, max_age=86400)
    return send_from_directory(FONT_DIR, name, max_age=86400)


UI_FONTS = ("inter-regular.otf", "inter-bold.otf", "caladea-bold.ttf")


@app.route("/ui/police/<name>")
def ui_police(name):
    """Polices de l'interface elle-même : servies sans connexion (page de connexion comprise)."""
    if name not in UI_FONTS:
        abort(404)
    return send_from_directory(FONT_DIR, name, max_age=30 * 86400)


# exemples de format dans la page Affichage
app.jinja_env.globals.update(format_time=cc.format_time, format_date=cc.format_date,
                             format_photo_date=cc.format_photo_date, date_exemple=datetime.date(2025, 7, 12),
                             maintenant=datetime.datetime.now)


def _new_invite(active):
    """Nouveau jeton invité (l'ancien QR code ne marche plus), ou aucun si désactivé."""
    if active:
        cc.write_json(cc.INVITE_FILE, {"token": secrets.token_urlsafe(9)})
    elif os.path.exists(cc.INVITE_FILE):
        os.unlink(cc.INVITE_FILE)


def _ip_for_qr():
    return cc.local_ip() or (request.host or "").split(":")[0]


@app.route("/api/invite", methods=["POST"])
@admin_required
def api_invite():
    """Changer le QR code invité : les invités déjà connectés sont déconnectés."""
    if cc.load_settings().get("qr_mode") != "invite":
        return jsonify(error="l'accès invité est désactivé"), 400
    _new_invite(True)
    cc.save_settings(cc.load_settings())  # l'afficheur redessine le QR code aussitôt
    return jsonify(ok=True, url=cc.qr_url("invite", _ip_for_qr(), cc.invite_token()))


@app.route("/qr.png")
@admin_required
def qr_png():
    """Le même QR code que sur l'écran, pour l'envoyer par message par exemple."""
    s = cc.load_settings()
    url = cc.qr_url(s.get("qr_mode"), _ip_for_qr(), cc.invite_token())
    if not url:
        abort(404)
    import io
    import qrcode
    q = qrcode.QRCode(border=2, box_size=8)
    q.add_data(url)
    q.make(fit=True)
    b = io.BytesIO()
    q.make_image(fill_color="black", back_color="white").save(b)
    resp = app.response_class(b.getvalue(), mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _wifi_list():
    if os.path.exists(cc.AP_FILE) or not ON_DEVICE:
        nets = cc.read_json(cc.WIFI_SCAN_FILE, []) or []
    else:
        nets = []
        try:
            out = subprocess.run(["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "dev", "wifi", "list",
                                  "--rescan", "auto"], capture_output=True, text=True, timeout=20).stdout
            for line in out.splitlines():
                parts = line.replace("\\:", "\x00").split(":")
                if len(parts) >= 3 and parts[0]:
                    nets.append({"ssid": parts[0].replace("\x00", ":"),
                                 "signal": int(parts[1] or 0), "security": parts[2]})
        except Exception:
            pass
    best = {}
    for n in nets:
        if n["ssid"] not in best or n["signal"] > best[n["ssid"]]["signal"]:
            best[n["ssid"]] = n
    return sorted(best.values(), key=lambda n: -n["signal"])


def _current_wifi():
    if not ON_DEVICE:
        return None
    try:
        out = subprocess.run(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"],
                             capture_output=True, text=True, timeout=10).stdout
        for line in out.splitlines():
            if line.startswith("yes:"):
                return line[4:]
    except Exception:
        pass
    return None


def _journal(n=150):
    """Derniers messages de l'afficheur, du Wi-Fi et du démarrage (dépannage)."""
    if not ON_DEVICE:
        return ""
    try:
        return subprocess.run(["journalctl", "-u", "cadre-slideshow", "-u", "cadre-network",
                               "-u", "cadre-boot", "-u", "NetworkManager", "-n", str(n), "--no-pager", "-o", "short"],
                              capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return ""


NETLOG = os.path.join(cc.DATA_DIR, "journaux", "reseau.log")


@app.route("/systeme/journal-reseau")
@admin_required
def journal_reseau():
    """Messages réseau gardés sur la carte (cadre-wifi), y compris ceux d'avant la
    dernière extinction : pour comprendre une panne de Wi-Fi survenue ailleurs."""
    parts = []
    for path in (NETLOG + ".1", NETLOG):
        try:
            with open(path, "rb") as f:
                parts.append(f.read())
        except OSError:
            pass
    body = b"".join(parts) or "Aucun message réseau gardé pour l'instant.\n".encode()
    return Response(body, mimetype="text/plain; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=journal-reseau.txt"})


@app.route("/systeme")
@admin_required
def systeme():
    du = shutil.disk_usage(cc.DATA_DIR)
    n = sum(len(cc.list_photos(a)) for a in cc.list_albums())
    try:
        tz = open("/etc/timezone").read().strip()
    except OSError:
        tz = "Europe/Paris"
    try:
        ips = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=3).stdout.split()
    except Exception:
        ips = []
    errors = cc.read_json(os.path.join(cc.RUN_DIR, "errors.json"), {}) or {}
    clock = {"now": time.strftime("%d/%m/%Y %H:%M"), "sync": cc.clock_trusted()}
    return render_template("systeme.html", clock=clock, journal=_journal(), free=du.free, total=du.total, n=n, tz=tz,
                           ips=[i for i in ips if ":" not in i], wifi=_current_wifi(),
                           nets=_wifi_list(), screen=cc.read_json(cc.SCREEN_FILE, {}) or {},
                           errors=errors, maj=_update_info(),
                           auto_update=cc.load_settings().get("auto_update", True),
                           update_time=cc.load_settings().get("update_time") or "03:30",
                           rec=recevoir.public_view(), albums=cc.list_albums(),
                           accounts=sorted(((k, u["name"]) for k, u in load_users().items()),
                                           key=lambda a: a[1].casefold()))


# --------------------------------------------------------------------------
# Export des photos et vidéos (ZIP envoyé au fil de l'eau, réservé à l'admin)
# --------------------------------------------------------------------------
EXPORT_CHUNK = 256 * 1024  # mémoire utilisée par l'export : quelques centaines de Ko


def original_path(album, name, hidden=False):
    """Fichier à exporter pour une photo. Aujourd'hui seul le fichier de l'album existe
    (réduit à l'import pour l'écran) : si un jour l'original est gardé, c'est ici qu'il
    faudra le renvoyer."""
    return os.path.join(cc.HIDDEN_DIR if hidden else cc.PHOTOS_DIR, album, name)


def export_entries(albums, only=None):
    """(chemin dans le ZIP, fichier) pour chaque photo et vidéo des albums, masquées
    comprises (rangées dans « Album/Masquées/ »). only : noms choisis (sélection)."""
    hidden = {} if only is not None else cc.list_hidden()
    for a in albums:
        for n, sub, h in ([(n, "", False) for n in cc.list_photos(a) if only is None or n in only]
                          + [(n, "Masquées/", True) for n in hidden.get(a, [])]):
            src = original_path(a, n, hidden=h)
            # même nom que dans l'album, avec l'extension de l'original
            arc = "%s/%s%s%s" % (a, sub, os.path.splitext(n)[0], os.path.splitext(src)[1].lower() or ".jpg")
            yield arc, src


class _ZipPipe:
    """Fichier en écriture seule, sans retour arrière : zipfile y écrit, le serveur
    envoie au navigateur ce qui s'y est accumulé. Rien n'est écrit sur la carte SD."""
    def __init__(self):
        self.buf, self.pos = [], 0

    def write(self, b):
        self.buf.append(bytes(b))
        self.pos += len(b)
        return len(b)

    def tell(self):
        return self.pos

    def flush(self):
        pass

    def take(self):
        out, self.buf = b"".join(self.buf), []
        return out


def zip_stream(entries):
    """Génère le ZIP morceau par morceau (photos et vidéos déjà compressées : stockées
    telles quelles, sans recompression, pour ménager le processeur du Pi)."""
    pipe = _ZipPipe()
    with zipfile.ZipFile(pipe, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
        for arc, src in entries:
            try:
                st = os.stat(src)
                f = open(src, "rb")
            except OSError:
                continue  # supprimée entre-temps
            with f:
                zi = zipfile.ZipInfo(unicodedata.normalize("NFC", arc),
                                     time.localtime(max(st.st_mtime, 315532800))[:6])
                zi.compress_type = zipfile.ZIP_STORED
                zi.external_attr = 0o644 << 16
                with zf.open(zi, "w", force_zip64=st.st_size > 2**31) as out:
                    while True:
                        b = f.read(EXPORT_CHUNK)
                        if not b:
                            break
                        out.write(b)
                        yield pipe.take()
            yield pipe.take()
    yield pipe.take()


@app.route("/export.zip", methods=["GET", "POST"])
@admin_required
def export_zip():
    """GET : tout, ou un album (?album=). POST (formulaire de la sélection) : album +
    photos choisies (champ « photos » répété)."""
    album = request.values.get("album") or ""
    only = None
    if request.method == "POST":
        only = set(request.form.getlist("photos"))
        if not album or not only:
            abort(400)
    if album:
        album = cc.safe_name(album)
        if album not in cc.list_albums():
            abort(404)
        albums, nom = [album], album + ("-selection" if only is not None else "")
    else:
        albums, nom = cc.list_albums(), "photos"
    fname = "cadre-%s-%s.zip" % (nom, time.strftime("%Y-%m-%d"))
    ascii_name = unicodedata.normalize("NFKD", fname).encode("ascii", "ignore").decode() or "cadre.zip"
    resp = Response(stream_with_context(zip_stream(export_entries(albums, only))), mimetype="application/zip")
    resp.headers["Content-Disposition"] = "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (
        ascii_name.replace('"', ""), quote(fname))
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Accel-Buffering"] = "no"
    return resp


# --------------------------------------------------------------------------
# Recevoir des photos par Telegram et par e-mail (le travail est fait par recevoir.py)
# --------------------------------------------------------------------------
@app.route("/api/recevoir", methods=["POST"])
@admin_required
def api_recevoir():
    d = request.get_json(force=True, silent=True) or {}
    action = d.get("action")
    canal = d.get("canal")
    if action == "telegram":
        token = "".join((d.get("token") or "").split())
        if not token:  # désactiver
            recevoir.update(lambda c: c.__setitem__("telegram", {
                "allowed": c["telegram"]["allowed"], "pending": {}}))
            recevoir.status["telegram"].clear()
            return jsonify(ok=True)
        if not ON_DEVICE and token == "test":
            bot = "CadreTestBot"
        else:
            try:
                bot = recevoir.tg_check_token(token)
            except recevoir.TelegramError:
                return jsonify(error="Telegram refuse ce code. Recopiez-le exactement depuis @BotFather."), 400
            except Exception:
                return jsonify(error="Impossible de joindre Telegram : le cadre est-il connecté à internet ?"), 400

        def f(c):
            t = c["telegram"]
            if t.get("token") != token:
                t["offset"] = 0
            t["token"], t["bot"] = token, bot
        recevoir.update(f)
        recevoir.status["telegram"].clear()
        recevoir.wake("telegram")
        return jsonify(ok=True, bot=bot)
    if action == "mail":
        addr = (d.get("address") or "").strip().lower()
        pwd = d.get("password") or ""
        server = "".join((d.get("server") or "").split())
        if not addr:  # désactiver
            recevoir.update(lambda c: c.__setitem__("mail", {
                "allowed": c["mail"]["allowed"], "pending": {}}))
            recevoir.status["mail"].clear()
            return jsonify(ok=True)
        if not recevoir.is_allowed_address(addr):
            return jsonify(error="Adresse e-mail invalide."), 400
        old = recevoir.load()["mail"]
        if not pwd and old.get("address") == addr:
            pwd = old.get("password") or ""  # mot de passe inchangé
        if not pwd:
            return jsonify(error="Mot de passe manquant."), 400
        if ON_DEVICE:
            err = recevoir.mail_test(addr, pwd, server)
            if err:
                return jsonify(error=err), 400

        def f(c):
            m = c["mail"]
            if m.get("address") != addr:
                m["since"] = datetime.date.today().isoformat()
                m.pop("state", None)
            m.update(address=addr, password=pwd, server=server)
        recevoir.update(f)
        recevoir.status["mail"].clear()
        recevoir.wake("mail")
        return jsonify(ok=True)
    if action == "options":
        album = cc.safe_name(d.get("album", ""))
        if album not in cc.list_albums():
            return jsonify(error="album inconnu"), 400

        def f(c):
            c["album"], c["show_now"] = album, bool(d.get("show_now"))
        recevoir.update(f)
        return jsonify(ok=True)
    if action == "check":
        recevoir.wake(canal if canal in recevoir.CHANNELS else None)
        return jsonify(ok=True)
    if canal not in recevoir.CHANNELS:
        return jsonify(error="canal inconnu"), 400
    key = str(d.get("id") or "").strip()
    if canal == "mail":
        key = key.lower()
    name = clean_name(d.get("name", ""))
    account = d.get("account") or ""
    if account and account not in load_users():
        return jsonify(error="compte inconnu"), 400
    if action == "allow":  # accepter une demande, ou ajouter une adresse e-mail
        if canal == "mail" and not recevoir.is_allowed_address(key):
            return jsonify(error="Adresse e-mail invalide."), 400

        def f(c):
            ch = c[canal]
            p = ch["pending"].pop(key, None)
            if canal == "telegram" and p is None and key not in ch["allowed"]:
                return None, None
            ch["blocked"].pop(key, None)  # autoriser sort de la liste noire
            entry = ch["allowed"].setdefault(key, {})
            entry["name"] = name or (p or {}).get("name") or entry.get("name") or key.split("@")[0]
            entry["account"] = account
            return entry, p
        entry, p = recevoir.update(f)
        if entry is None:
            return jsonify(error="demande introuvable"), 404
        n = len(recevoir.release_pending(canal, key, p, entry)) if p else 0
        if canal == "telegram" and ON_DEVICE:
            token = recevoir.load()["telegram"].get("token")
            if token:
                recevoir.tg_send(token, key, "C'est bon, vous pouvez m'envoyer des photos : "
                                             "elles s'afficheront sur le cadre !")
        return jsonify(ok=True, photos=n)
    if action == "refuse":  # effacer une demande (et ses photos en attente)
        recevoir.drop_pending(canal, key)
        return jsonify(ok=True)
    if action == "block":
        if not key:
            return jsonify(error="adresse manquante"), 400
        recevoir.block(canal, key, name)
        return jsonify(ok=True)
    if action in ("remove", "unblock"):  # sortir de la liste blanche / noire
        recevoir.update(lambda c: c[canal]["allowed" if action == "remove" else "blocked"].pop(key, None))
        return jsonify(ok=True)
    return jsonify(error="action inconnue"), 400


@app.route("/recevoir/attente/<canal>/<hid>/<f>")
@admin_required
def recevoir_vignette(canal, hid, f):
    """Miniature d'une photo envoyée par un expéditeur pas encore autorisé."""
    hid, f = cc.safe_name(hid), cc.safe_name(f)
    src = os.path.join(recevoir.HOLD_DIR, canal, hid, f)
    if canal not in recevoir.CHANNELS or not hid or not f or not os.path.isfile(src):
        abort(404)
    tdir = os.path.join(cc.THUMBS_DIR, ".attente", canal, hid)
    if not os.path.exists(os.path.join(tdir, f)):
        try:
            make_thumb(src, os.path.join(tdir, f))
        except Exception:
            abort(404)
    resp = send_from_directory(tdir, f, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "max-age=86400"
    return resp


# --------------------------------------------------------------------------
# Mises à jour par internet (le travail est fait par /usr/local/sbin/cadre-update)
# --------------------------------------------------------------------------
UPDATER = os.environ.get("CADRE_UPDATER", "/usr/local/sbin/cadre-update")
BUSY_STATES = ("check", "download", "install", "restart")


def _previous_version():
    """Version vers laquelle « Revenir à la version précédente » ramène, ou None."""
    link = os.path.join(cc.APP_UPDATE_DIR, "previous")
    try:
        t = os.readlink(link)
    except OSError:
        return None
    t = t if os.path.isabs(t) else os.path.join(cc.APP_UPDATE_DIR, t)
    for p in (os.path.join(t, "VERSION"), "/etc/cadre-version"):
        try:
            v = open(p, encoding="utf-8").read().strip()
            if v:
                return v
        except OSError:
            pass
    return None


def _update_info():
    st = cc.read_json(cc.UPDATE_STATUS_FILE, {}) or {}
    busy = st.get("state") in BUSY_STATES
    if busy:
        # état resté « en cours » alors que plus rien ne tourne (coupure) : on l'ignore
        try:
            t = datetime.datetime.fromisoformat(st.get("updated_at", ""))
            busy = (datetime.datetime.now(t.tzinfo) - t).total_seconds() < 20 * 60
        except (TypeError, ValueError):
            busy = False
    prev = _previous_version()
    return {"version": cc.app_version(), "latest": st.get("latest"),
            "available": bool(st.get("available")) and st.get("latest") != cc.app_version(),
            "checked_at": (st.get("checked_at") or "")[:16].replace("T", " à "),
            "state": st.get("state") if busy or st.get("state") == "error" else "idle",
            "busy": busy, "message": st.get("message") or "",
            "previous": prev if prev and prev != cc.app_version() else None}


@app.route("/api/maj")
@admin_required
def api_maj():
    return jsonify(_update_info())


@app.route("/api/maj", methods=["POST"])
@admin_required
def api_maj_action():
    d = request.get_json(force=True, silent=True) or {}
    action = d.get("action")
    if action == "auto":
        s = cc.load_settings()
        s["auto_update"] = bool(d.get("on"))
        cc.save_settings(s)
        return jsonify(ok=True, auto_update=s["auto_update"])
    if action == "time":
        t = str(d.get("time") or "")
        if not (len(t) == 5 and t[2] == ":" and t[:2].isdigit() and t[3:].isdigit()
                and int(t[:2]) < 24 and int(t[3:]) < 60):
            return jsonify(error="heure invalide"), 400
        s = cc.load_settings()
        s["update_time"] = t
        cc.save_settings(s)
        return jsonify(ok=True, update_time=t)
    if action not in ("check", "install", "reinstall", "rollback"):
        return jsonify(error="action inconnue"), 400
    if not ON_DEVICE:
        return jsonify(_update_info(), simulated=True)
    if action == "check":
        try:
            subprocess.run([UPDATER, "check"], capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            pass
        return jsonify(_update_info())
    # installation / retour arrière dans un service à part : ils redémarrent cette interface
    r = subprocess.run(["systemctl", "start", "--no-block", "cadre-update@%s.service" % action],
                       capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        return jsonify(error="impossible de lancer la mise à jour"), 500
    return jsonify(ok=True)


# --------------------------------------------------------------------------
# Photos
# --------------------------------------------------------------------------
def _album_or_404(album):
    """Album existant et visible par l'utilisateur connecté (un invité ne voit que
    les albums qui lui sont ouverts)."""
    album = cc.safe_name(album)
    if not album or album not in cc.list_albums() or not album_visible(current_user(), album):
        abort(404)
    return album


@app.route("/photo/<album>/<name>")
@login_required
def photo(album, name):
    return send_from_directory(os.path.join(cc.PHOTOS_DIR, _album_or_404(album)), cc.safe_name(name, 200))


@app.route("/vignette/<album>/<name>")
@login_required
def thumb(album, name):
    album = _album_or_404(album)
    name = cc.safe_name(name, 200)
    tdir = os.path.join(cc.THUMBS_DIR, album)
    if not os.path.exists(os.path.join(tdir, name)):
        src = os.path.join(cc.PHOTOS_DIR, album, name)
        if not os.path.exists(src):
            abort(404)
        try:
            make_thumb(src, os.path.join(tdir, name))
        except Exception:
            abort(404)  # vidéo sans vignette (ffmpeg pas encore installé…)
    resp = send_from_directory(tdir, name, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "max-age=86400"
    return resp


@app.route("/vignette-masquee/<album>/<name>")
@login_required
def hidden_thumb(album, name):
    album = cc.safe_name(album)
    name = cc.safe_name(name, 200)
    src = os.path.join(cc.HIDDEN_DIR, album, name)
    me = current_user()
    if not album or not os.path.isfile(src) or not can_edit(me, album, name) or not album_visible(me, album):
        abort(404)
    tdir = os.path.join(cc.THUMBS_DIR, ".masquees", album)
    if not os.path.exists(os.path.join(tdir, name)):
        try:
            make_thumb(src, os.path.join(tdir, name))
        except Exception:
            abort(404)
    resp = send_from_directory(tdir, name, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "max-age=86400"
    return resp


def make_thumb(src, dst):
    """Vignette JPEG (enregistrée sous le nom du fichier d'origine, même pour une vidéo)."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if cc.is_video(src) or video.is_video_upload(src):
        if not video.poster(src, dst):
            raise ValueError("vignette de la vidéo impossible")
        return
    im = Image.open(src)
    im.draft("RGB", (400, 400))
    im = im.convert("RGB")
    im.thumbnail((360, 360))
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dst), prefix=".tmp-", suffix=".jpg")
    os.close(fd)
    im.save(tmp, "JPEG", quality=80)
    os.replace(tmp, dst)


def _exif_date(im):
    try:
        ex = im.getexif()
        v = ex.get_ifd(0x8769).get(36867) or ex.get(306)
        if v:
            return datetime.datetime.strptime(str(v).strip()[:19], "%Y:%m:%d %H:%M:%S")
    except Exception:
        pass
    return None


def _is_video_file(path):
    """Vidéo d'après son contenu (fichier envoyé sans extension ni type)."""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return False
    if head[4:8] == b"ftyp":  # MP4 / MOV / 3GP… mais pas les photos HEIC
        return head[8:12] not in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"hevc", b"avif")
    return head[:4] == b"\x1aE\xdf\xa3"  # Matroska / WebM


def _is_heic(path, filename):
    if filename.lower().endswith((".heic", ".heif")):
        return True
    try:
        with open(path, "rb") as f:
            head = f.read(16)
        return head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"hevc")
    except OSError:
        return False


class Queued(str):
    """Vidéo reçue, mise en attente de préparation (voir video.py) : pas encore dans l'album."""


def process_upload(fs, album, stem=None, owner=None, show=False):
    """Enregistre une photo : orientation EXIF appliquée, redimensionnée pour l'écran,
    métadonnées (GPS compris) supprimées, nom préfixé par la date de prise de vue.
    stem remplace le nom d'origine (« ~légende » pour une photo avec légende).
    Une vidéo est mise en attente de préparation : renvoie alors Queued(nom d'origine)."""
    orig = fs.filename or "photo"
    fd, tmp = tempfile.mkstemp(dir=INCOMING)
    os.close(fd)
    conv = None
    try:
        fs.save(tmp)
        if video.is_video_upload(orig, getattr(fs, "mimetype", None)) or _is_video_file(tmp):
            size = os.path.getsize(tmp)
            if shutil.disk_usage(cc.DATA_DIR).free < size + 200 * 1024 * 1024:
                raise ValueError("carte SD pleine")
            video.enqueue(tmp, orig, album, owner, stem=stem, show=show)
            return Queued(orig)
        src = tmp
        if _is_heic(tmp, orig) and not HAVE_HEIF:
            conv = tmp + ".jpg"
            r = subprocess.run(["heif-convert", "-q", "92", tmp, conv], capture_output=True, timeout=120)
            if r.returncode != 0 or not os.path.exists(conv):
                # heif-convert peut produire conv-1.jpg pour les images multiples
                alt = tmp + "-1.jpg"
                if os.path.exists(alt):
                    conv = alt
                else:
                    raise ValueError("format HEIC non décodable")
            src = conv
        im = Image.open(src)
        date = _exif_date(im)
        if date is None and conv:  # la date EXIF du HEIC est perdue par heif-convert
            date = None
        im = ImageOps.exif_transpose(im)
        if im.mode != "RGB":
            im = im.convert("RGBA") if "A" in im.mode or im.mode == "P" else im
            if im.mode == "RGBA":
                bg = Image.new("RGB", im.size, (0, 0, 0))
                bg.paste(im, mask=im.split()[3])
                im = bg
            else:
                im = im.convert("RGB")
        scr = cc.read_json(cc.SCREEN_FILE, {}) or {}
        longest = max(int(scr.get("width", 1920)), int(scr.get("height", 1080)))
        # le petit côté de la photo ne dépasse pas le grand côté de l'écran : assez pour
        # remplir l'écran dans toutes les orientations, sans gaspiller la carte SD
        r = longest / min(im.size)
        if r < 1:
            im = im.resize((max(1, round(im.width * r)), max(1, round(im.height * r))), RESAMPLE)
        date = date or datetime.datetime.now()
        stem = cc.safe_name(stem or os.path.splitext(os.path.basename(orig))[0], 60) or "photo"
        base = "%s_%s" % (date.strftime("%Y%m%d-%H%M%S"), stem)
        adir = os.path.join(cc.PHOTOS_DIR, album)
        name = base + ".jpg"
        i = 1
        while os.path.exists(os.path.join(adir, name)):
            i += 1
            name = "%s-%d.jpg" % (base, i)
        out = os.path.join(adir, "." + name + ".part")
        im.save(out, "JPEG", quality=90, optimize=True)
        with open(out, "rb") as f:
            os.fsync(f.fileno())
        os.replace(out, os.path.join(adir, name))  # visible par l'afficheur seulement une fois complète
        try:
            make_thumb(os.path.join(adir, name), os.path.join(cc.THUMBS_DIR, album, name))
        except Exception:
            pass
        return name
    finally:
        for p in (tmp, conv, (tmp + "-1.jpg")):
            if p and os.path.exists(p):
                os.unlink(p)


class _Received:
    """Photo reçue par Telegram ou e-mail, présentée comme un fichier envoyé par la page web."""
    def __init__(self, data, filename):
        self.data, self.filename = data, filename

    def save(self, path):
        with open(path, "wb") as f:
            f.write(self.data)


def _import_received(data, filename, album, entry, caption=""):
    """Ajoute une photo reçue (voir recevoir.py) : même traitement qu'un envoi depuis la
    page web, rattachée au compte associé à l'expéditeur, sinon à son nom."""
    album = cc.safe_name(album) or cc.DEFAULT_ALBUM
    os.makedirs(os.path.join(cc.PHOTOS_DIR, album), exist_ok=True)
    caption = " ".join((caption or "").split())
    acc = entry.get("account")
    owner = acc if acc and acc in load_users() else "recu:" + (clean_name(entry.get("name")) or "?")
    name = process_upload(_Received(data, filename), album, stem=("~" + caption) if caption else None,
                          owner=owner, show=bool(recevoir.load().get("show_now")))
    if isinstance(name, Queued):
        return name  # vidéo : rangée dans l'album (et affichée) une fois prête
    _update_owners(lambda o: o.__setitem__(album + "/" + name, owner))
    return name


def _notify_received(album, names):
    names = [n for n in names if not isinstance(n, Queued)]
    if names and recevoir.load().get("show_now"):
        _poke("show:" + json.dumps([album, names[0]]))  # affichée tout de suite
    else:
        _poke()


@app.route("/api/upload", methods=["POST"])
@login_required
def api_upload():
    album = cc.safe_name(request.form.get("album", "")) or cc.DEFAULT_ALBUM
    me = current_user()
    if me["guest"] and album not in guest_albums():
        return jsonify(error="album non ouvert aux invités"), 403
    os.makedirs(os.path.join(cc.PHOTOS_DIR, album), exist_ok=True)
    ok, queued, errors = [], [], []
    for fs in request.files.getlist("photos"):
        try:
            name = process_upload(fs, album, owner=me["key"])
            if isinstance(name, Queued):
                queued.append(str(name))
                continue
            _update_owners(lambda o: o.__setitem__(album + "/" + name, me["key"]))
            ok.append(name)
        except Exception as e:
            errors.append({"file": fs.filename, "error": str(e)[:200]})
    _poke()
    return jsonify(ok=ok, queued=queued, errors=errors), (200 if ok or queued or not errors else 400)


def _video_ready(album, name, job):
    """Une vidéo vient d'être préparée (fil de video.py) : à son auteur, et à l'écran."""
    if job.get("owner"):
        _update_owners(lambda o: o.__setitem__(album + "/" + name, job["owner"]))
    _poke("show:" + json.dumps([album, name]) if job.get("show") else "reload")


@app.route("/api/videos")
@login_required
def api_videos():
    """Vidéos en cours de préparation (pour la galerie)."""
    album = request.args.get("album")
    if album is not None:
        album = _album_or_404(album)
    elif current_user()["guest"]:
        abort(403)
    return jsonify(video.view(album))


@app.route("/api/photos", methods=["POST"])
@login_required
def api_photos():
    """Actions groupées : supprimer / déplacer / masquer. Un membre n'agit que sur
    les photos qu'il a ajoutées ; un administrateur sur toutes."""
    d = request.get_json(force=True, silent=True) or {}
    album = _album_or_404(d.get("album", ""))
    names = [cc.safe_name(n, 200) for n in d.get("names", [])]
    action = d.get("action")
    target = cc.safe_name(d.get("target", ""))
    me = current_user()
    if action == "move" and not album_visible(me, target):
        return jsonify(error="album non ouvert aux invités"), 403
    o = owners()
    done = []
    for n in names:
        src = os.path.join(cc.PHOTOS_DIR, album, n)
        if not os.path.isfile(src) or not can_edit(me, album, n, o):
            continue
        th = os.path.join(cc.THUMBS_DIR, album, n)
        if action == "delete":
            os.unlink(src)
        elif action == "hide":
            os.makedirs(os.path.join(cc.HIDDEN_DIR, album), exist_ok=True)
            os.replace(src, os.path.join(cc.HIDDEN_DIR, album, n))
        elif action == "move" and target and target != album:
            if os.path.exists(os.path.join(cc.PHOTOS_DIR, target, n)):
                continue
            os.makedirs(os.path.join(cc.PHOTOS_DIR, target), exist_ok=True)
            os.replace(src, os.path.join(cc.PHOTOS_DIR, target, n))
            if os.path.exists(th):
                os.makedirs(os.path.join(cc.THUMBS_DIR, target), exist_ok=True)
                os.replace(th, os.path.join(cc.THUMBS_DIR, target, n))
        else:
            continue
        if os.path.exists(th):
            os.unlink(th)
        done.append(n)

    def upd(o):
        for n in done:
            k = o.pop(album + "/" + n, None)
            if k and action == "move":
                o[target + "/" + n] = k
    if done and action != "hide":
        _update_owners(upd)
    _poke()
    return jsonify(done=len(done))


@app.route("/api/masquees", methods=["POST"])
@login_required
def api_masquees():
    """Photos masquées : « show » les remet dans leur album (recréé s'il a été
    supprimé), « delete » les supprime définitivement."""
    d = request.get_json(force=True, silent=True) or {}
    action = d.get("action")
    if action not in ("show", "delete"):
        return jsonify(error="action inconnue"), 400
    me, o = current_user(), owners()
    done, gone = 0, []
    for item in d.get("photos", []):
        album = cc.safe_name((item or {}).get("album", ""))
        n = cc.safe_name((item or {}).get("name", ""), 200)
        src = os.path.join(cc.HIDDEN_DIR, album, n)
        if not album or not n or not os.path.isfile(src) or not can_edit(me, album, n, o) \
                or not album_visible(me, album):
            continue
        if action == "show":
            dst = os.path.join(cc.PHOTOS_DIR, album, n)
            if os.path.exists(dst):
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.replace(src, dst)
        else:
            os.unlink(src)
            gone.append(album + "/" + n)
        th = os.path.join(cc.THUMBS_DIR, ".masquees", album, n)
        if os.path.exists(th):
            os.unlink(th)
        done += 1
    if gone:
        _update_owners(lambda o: [o.pop(k, None) for k in gone])
    if done and action == "show":
        _poke()
    return jsonify(done=done)


@app.route("/api/albums", methods=["POST"])
@login_required
def api_albums():
    d = request.get_json(force=True, silent=True) or {}
    action = d.get("action")
    name = cc.safe_name(d.get("name", ""))
    if not name:
        return jsonify(error="nom invalide"), 400
    p = os.path.join(cc.PHOTOS_DIR, name)
    if current_user()["guest"]:
        return jsonify(error="non disponible pour un invité"), 403
    if action != "create" and not current_user()["admin"]:
        return jsonify(error="réservé aux administrateurs"), 403
    if action == "create":
        os.makedirs(p, exist_ok=True)
    elif action == "rename":
        new = cc.safe_name(d.get("new", ""))
        if not new or os.path.exists(os.path.join(cc.PHOTOS_DIR, new)) or not os.path.isdir(p):
            return jsonify(error="renommage impossible"), 400
        os.rename(p, os.path.join(cc.PHOTOS_DIR, new))
        for base in (cc.THUMBS_DIR, cc.HIDDEN_DIR, os.path.join(cc.THUMBS_DIR, ".masquees")):
            tp = os.path.join(base, name)
            if os.path.isdir(tp) and not os.path.exists(os.path.join(base, new)):
                os.rename(tp, os.path.join(base, new))
        _update_owners(lambda o: _rename_prefix(o, name, new))
        s = cc.load_settings()
        if name in (s.get("albums") or []) + (s.get("guest_albums") or []):
            for k in ("albums", "guest_albums"):
                s[k] = [new if a == name else a for a in s.get(k) or []]
            cc.save_settings(s)
        name = new
    elif action == "delete":
        if os.path.isdir(p):
            shutil.rmtree(p)
            for base in (cc.THUMBS_DIR, cc.HIDDEN_DIR, os.path.join(cc.THUMBS_DIR, ".masquees")):
                shutil.rmtree(os.path.join(base, name), ignore_errors=True)
            _update_owners(lambda o: _rename_prefix(o, name, None))
        s = cc.load_settings()
        if name in (s.get("guest_albums") or []):  # un album recréé plus tard reste fermé
            s["guest_albums"] = [a for a in s["guest_albums"] if a != name]
            cc.save_settings(s)
        if not cc.list_albums():
            os.makedirs(os.path.join(cc.PHOTOS_DIR, cc.DEFAULT_ALBUM), exist_ok=True)
    else:
        return jsonify(error="action inconnue"), 400
    _poke()
    return jsonify(ok=True, album=name)


def _rename_prefix(o, old, new):
    for k in [k for k in o if k.startswith(old + "/")]:
        v = o.pop(k)
        if new:
            o[new + k[len(old):]] = v


# --------------------------------------------------------------------------
# Pilotage du diaporama
# --------------------------------------------------------------------------
def _poke(cmd="reload"):
    try:
        cc.atomic_write(cc.CMD_FILE, cmd)
    except OSError:
        pass


def _sync_clock(client_ms):
    """Sans internet, le cadre ne connaît pas l'heure : il prend celle du téléphone
    qui affiche l'interface (seulement si son heure n'est pas déjà synchronisée)."""
    try:
        t = float(client_ms) / 1000
    except (TypeError, ValueError):
        return
    if not ON_DEVICE or t < 1.7e9 or cc.clock_trusted():
        return
    if abs(t - time.time()) > 60:
        r = subprocess.run(["date", "-s", "@%d" % t], capture_output=True, timeout=5)
        if r.returncode != 0:
            return
        try:  # gardée pour le prochain démarrage
            subprocess.run(["fake-hwclock", "save"], capture_output=True, timeout=5)
        except OSError:
            pass
    try:
        cc.atomic_write(cc.CLOCK_SET_FILE, "%d\n" % t)
    except OSError:
        pass


def _display_state(cur):
    """Ajoute à l'état de l'écran : afficheur arrêté ou planté, sortie d'affichage absente."""
    if not ON_DEVICE:
        return cur
    err = (cc.read_json(cc.DISPLAY_ERROR_FILE, {}) or {}).get("error")
    try:
        age = time.time() - os.path.getmtime(cc.ALIVE_FILE)
    except OSError:
        age = None
    if err or age is None or abs(age) > 60:
        cur = {"stalled": True, "display_error": err}
    return cur


@app.route("/api/now")
@login_required
def api_now():
    cur = cc.read_json(cc.CURRENT_FILE, {}) or {}
    me = current_user()
    if not me["guest"] and request.args.get("t"):
        _sync_clock(request.args.get("t"))
    cur = _display_state(cur)
    cur["sound"] = bool(cc.load_settings().get("video_sound"))
    if me["guest"]:
        # un invité ne voit pas les photos des albums qui ne lui sont pas ouverts
        for a, p in (("album", "photo"), ("album2", "photo2")):
            if cur.get(a) and not album_visible(me, cur[a]):
                cur[a] = cur[p] = None
                cur["private"] = True
        if not cur.get("photo") and cur.get("photo2"):
            cur["album"], cur["photo"], cur["album2"], cur["photo2"] = cur["album2"], cur["photo2"], None, None
    return jsonify(cur)


@app.route("/api/control", methods=["POST"])
@login_required
def api_control():
    d = request.get_json(force=True, silent=True) or {}
    cmd = d.get("cmd")
    if cmd == "hide":
        if not current_user()["admin"]:
            return jsonify(error="réservé aux administrateurs"), 403
        cur = cc.read_json(cc.CURRENT_FILE, {}) or {}
        if cur.get("album") and cur.get("photo"):
            src = os.path.join(cc.PHOTOS_DIR, cur["album"], cur["photo"])
            if os.path.isfile(src):
                os.makedirs(os.path.join(cc.HIDDEN_DIR, cur["album"]), exist_ok=True)
                os.replace(src, os.path.join(cc.HIDDEN_DIR, cur["album"], cur["photo"]))
        cmd = "reload"
    if cmd == "show":
        # afficher tout de suite une photo choisie dans la galerie (tout compte connecté,
        # comme suivante / précédente / pause)
        album = _album_or_404(d.get("album", ""))
        name = cc.safe_name(d.get("photo", ""), 200)
        if not name or not os.path.isfile(os.path.join(cc.PHOTOS_DIR, album, name)):
            return jsonify(error="photo introuvable"), 404
        if cc.is_video(name) and ON_DEVICE and not video.have_player():
            video.wake(tools=True)  # cadre mis à jour par internet : on installe le lecteur
            return jsonify(error="Le lecteur vidéo du cadre s'installe (quelques minutes, internet "
                                 "nécessaire). Réessayez ensuite."), 409
        _poke("show:" + json.dumps([album, name]))
        return jsonify(ok=True)
    if cmd == "sound":
        # son des vidéos (tout compte connecté, comme pause) ; l'afficheur l'applique tout de suite
        s = cc.load_settings()
        s["video_sound"] = bool(d.get("on"))
        cc.save_settings(s)
        return jsonify(ok=True, sound=s["video_sound"])
    if cmd not in ("next", "prev", "pause", "resume", "toggle", "reload"):
        return jsonify(error="commande inconnue"), 400
    _poke(cmd)
    return jsonify(ok=True)


# --------------------------------------------------------------------------
# Système
# --------------------------------------------------------------------------
def _run_detached(args):
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


@app.route("/api/system", methods=["POST"])
@admin_required
def api_system():
    d = request.get_json(force=True, silent=True) or {}
    action = d.get("action")
    if not ON_DEVICE:
        return jsonify(ok=True, simulated=True)
    if action == "wifi":
        ssid = (d.get("ssid") or "").strip()
        if not ssid:
            return jsonify(error="nom de réseau manquant"), 400
        # lancé en arrière-plan : en mode point d'accès, le téléphone va être déconnecté
        _run_detached(["/usr/local/sbin/cadre-wifi", "connect", ssid, d.get("password") or ""])
        return jsonify(ok=True)
    if action == "hostname":
        name = "".join(c for c in (d.get("name") or "").lower() if c.isalnum() or c == "-").strip("-")[:30]
        if not name:
            return jsonify(error="nom invalide"), 400
        cc.atomic_write(os.path.join(cc.CONFIG_DIR, "hostname"), name + "\n")
        _run_detached(["/usr/local/sbin/cadre-boot", "hostname"])
        return jsonify(ok=True, name=name)
    if action == "timezone":
        tz = d.get("tz", "")
        if not os.path.exists(os.path.join("/usr/share/zoneinfo", tz)) or ".." in tz:
            return jsonify(error="fuseau inconnu"), 400
        cc.atomic_write(os.path.join(cc.CONFIG_DIR, "timezone"), tz + "\n")
        subprocess.run(["timedatectl", "set-timezone", tz], timeout=10)
        return jsonify(ok=True)
    if action == "restart_display":
        _run_detached(["systemctl", "restart", "cadre-slideshow"])
        return jsonify(ok=True)
    if action in ("reboot", "poweroff"):
        _run_detached(["systemctl", action])
        return jsonify(ok=True)
    return jsonify(error="action inconnue"), 400


# --------------------------------------------------------------------------
# Comptes
# --------------------------------------------------------------------------
@app.route("/comptes")
@login_required
def comptes():
    users = load_users()
    o = owners()
    n = {}
    for v in o.values():
        n[v] = n.get(v, 0) + 1
    rows = sorted(({"key": k, "name": u["name"], "role": u.get("role", "membre"), "n": n.get(k, 0)}
                   for k, u in users.items()), key=lambda r: (r["role"] != "admin", r["name"].casefold()))
    return render_template("comptes.html", users=rows)


@app.route("/api/users", methods=["POST"])
@login_required
def api_users():
    d = request.get_json(force=True, silent=True) or {}
    action = d.get("action")
    me = current_user()
    with _lock:
        users = load_users()
        key = user_key(d.get("name", "")) or me["key"]
        if key != me["key"] and not me["admin"]:
            return jsonify(error="réservé aux administrateurs"), 403
        if action == "add":
            if not me["admin"]:
                return jsonify(error="réservé aux administrateurs"), 403
            name = clean_name(d.get("name", ""))
            if not name:
                return jsonify(error="nom manquant"), 400
            if user_key(name) in users:
                return jsonify(error="ce nom existe déjà"), 400
            err = _check_password(d.get("password", ""))
            if err:
                return jsonify(error=err), 400
            users[user_key(name)] = {"name": name, "hash": generate_password_hash(d["password"]),
                                     "role": d.get("role") if d.get("role") in ROLES else "membre",
                                     "gen": 0}
        elif key not in users:
            return jsonify(error="compte inconnu"), 404
        elif action == "password":
            err = _check_password(d.get("password", ""))
            if err:
                return jsonify(error=err), 400
            u = users[key]
            u["hash"] = generate_password_hash(d["password"])
            u["gen"] = u.get("gen", 0) + 1  # déconnecte les autres sessions du compte
        elif action in ("role", "delete"):
            if not me["admin"]:
                return jsonify(error="réservé aux administrateurs"), 403
            role = d.get("role") if action == "role" else None
            if action == "role" and role not in ROLES:
                return jsonify(error="rôle inconnu"), 400
            admins = [k for k, u in users.items() if u.get("role") == "admin"]
            if admins == [key] and role != "admin":
                return jsonify(error="il faut garder au moins un administrateur"), 400
            if action == "delete":
                del users[key]  # ses photos restent ; seuls les administrateurs pourront les gérer
            else:
                users[key]["role"] = role
        else:
            return jsonify(error="action inconnue"), 400
        save_users(users)
    if key == me["key"] and key in users:
        _open_session(key, users[key])  # garder sa propre session ouverte
    return jsonify(ok=True)


@app.template_filter("go")
def human_size(n):
    return "%.1f Go" % (n / 1e9)


@app.template_filter("caption")
def caption(n):
    return cc.caption_from_name(n)


@app.template_test("video")
def is_video(n):
    return cc.is_video(n)


def _sync_system():
    """Wi-Fi et heure : les scripts système suivent les mises à jour par internet."""
    try:
        units = cc.sync_system_files()
        if units:
            print("[cadre-web] fichiers système mis à jour, relance de :", " ".join(units), flush=True)
            subprocess.run(["systemctl", "daemon-reload"], timeout=60)
            subprocess.run(["systemctl", "restart", "--no-block", *units], timeout=60)
    except Exception as e:
        print("[cadre-web] fichiers système non mis à jour :", e, flush=True)


if __name__ == "__main__":
    if ON_DEVICE:
        threading.Thread(target=_sync_system, daemon=True).start()
    recevoir.start(_import_received, _notify_received)
    video.start(_video_ready)
    port = int(os.environ.get("CADRE_PORT", "80"))
    try:
        from waitress import serve
        serve(app, host="0.0.0.0", port=port, threads=4, max_request_body_size=600 * 1024 * 1024)
    except ImportError:
        app.run(host="0.0.0.0", port=port, threaded=True)
