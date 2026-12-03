"""Code partagé entre l'afficheur et l'interface web du cadre photo."""
import json
import os
import re
import tempfile

DATA_DIR = os.environ.get("CADRE_DATA", "/data")
RUN_DIR = os.environ.get("CADRE_RUN", "/run/cadre")
BOOT_CONF = os.environ.get("CADRE_BOOT_CONF", "/boot/firmware/cadre.txt")

PHOTOS_DIR = os.path.join(DATA_DIR, "photos")
THUMBS_DIR = os.path.join(DATA_DIR, "thumbs")
HIDDEN_DIR = os.path.join(DATA_DIR, "masquees")
CONFIG_DIR = os.path.join(DATA_DIR, "config")
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")
INVITE_FILE = os.path.join(CONFIG_DIR, "invite.json")  # {"token": "..."} : accès invité

CMD_FILE = os.path.join(RUN_DIR, "cmd")
CURRENT_FILE = os.path.join(RUN_DIR, "current.json")
SCREEN_FILE = os.path.join(RUN_DIR, "screen.json")
AP_FILE = os.path.join(RUN_DIR, "ap-mode")
WIFI_SCAN_FILE = os.path.join(RUN_DIR, "wifi-scan.json")

# mises à jour par internet (voir /usr/local/sbin/cadre-update) : l'appli seule, hors photos
APP_UPDATE_DIR = os.environ.get("CADRE_APP_DIR", os.path.join(DATA_DIR, "app"))
UPDATE_STATUS_FILE = os.path.join(APP_UPDATE_DIR, "status.json")

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
DEFAULT_ALBUM = "Général"

DEFAULT_SETTINGS = {
    "interval": 15,             # secondes par photo (5 s à 24 h)
    "order": "random",          # random | date | name
    "transition": "fade",       # none | fade
    "fit": "contain",           # contain (ajuster) | cover (remplir)
    "blur_background": True,    # fond flou pour combler les bandes
    "rotation": 0,              # 0 / 90 / 180 / 270
    "pair_photos": False,       # 2 portraits côte à côte (écran en largeur) / 2 paysages (en hauteur)
    "albums": [],               # [] = tous les albums
    "show_clock": False,
    "show_caption": False,
    "schedule_enabled": False,
    "schedule_on": "07:00",
    "schedule_off": "23:00",
    "event_mode": False,        # nouvelles photos en priorité
    "qr_mode": "off",           # off | standard (page de connexion) | invite (sans compte)
    "qr_corner": "tr",          # tr | tl | br | bl : coin de l'écran pour le QR code
    "qr_size": "m",             # s | m | l : taille du QR code dans le coin
    "guest_all": True,          # invités (QR sans compte) : tous les albums…
    "guest_albums": [],         # …sinon seulement ceux-ci (liste vide = aucun)
    "auto_update": True,        # installer automatiquement la nouvelle version de l'appli
    "update_time": "03:30",     # heure de la mise à jour automatique
}


def ensure_dirs():
    for d in (PHOTOS_DIR, THUMBS_DIR, HIDDEN_DIR, CONFIG_DIR,
              os.path.join(PHOTOS_DIR, DEFAULT_ALBUM)):
        os.makedirs(d, exist_ok=True)
    try:
        os.makedirs(RUN_DIR, exist_ok=True)
    except OSError:
        pass


def atomic_write(path, data):
    """Écriture atomique (fichier temporaire + rename) : résiste aux coupures."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path, obj):
    atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=1))


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    s.update(read_json(SETTINGS_FILE, {}) or {})
    return s


def save_settings(s):
    clean = dict(DEFAULT_SETTINGS)
    clean.update({k: v for k, v in s.items() if k in DEFAULT_SETTINGS})
    write_json(SETTINGS_FILE, clean)


_bad = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def safe_name(name, maxlen=80):
    """Nom de fichier/album sûr (pas de chemin, pas de caractères spéciaux)."""
    name = _bad.sub("_", (name or "").strip()).strip(". ")
    return name[:maxlen]


def list_albums():
    try:
        return sorted(d for d in os.listdir(PHOTOS_DIR)
                      if os.path.isdir(os.path.join(PHOTOS_DIR, d)) and not d.startswith("."))
    except OSError:
        return []


def list_photos(album):
    d = os.path.join(PHOTOS_DIR, album)
    try:
        return sorted(f for f in os.listdir(d)
                      if f.lower().endswith(IMAGE_EXT) and not f.startswith("."))
    except OSError:
        return []


def list_hidden():
    """Photos masquées (retirées du diaporama), par album : {"album": ["nom.jpg", ...]}."""
    out = {}
    try:
        albums = sorted(d for d in os.listdir(HIDDEN_DIR)
                        if os.path.isdir(os.path.join(HIDDEN_DIR, d)) and not d.startswith("."))
    except OSError:
        return out
    for a in albums:
        try:
            names = sorted(f for f in os.listdir(os.path.join(HIDDEN_DIR, a))
                           if f.lower().endswith(IMAGE_EXT) and not f.startswith("."))
        except OSError:
            continue
        if names:
            out[a] = names
    return out


def caption_from_name(fname):
    """Légende lisible à partir du nom 'AAAAMMJJ-HHMMSS_nom.jpg' : la date, précédée
    du texte quand le nom est 'AAAAMMJJ-HHMMSS_~texte.jpg' (photo reçue avec légende)."""
    base = os.path.splitext(fname)[0]
    m = re.match(r"^(\d{4})(\d{2})(\d{2})-\d{6}_(.*)$", base)
    if m:
        date = "%s/%s/%s" % (m.group(3), m.group(2), m.group(1))
        if m.group(4).startswith("~"):
            text = re.sub(r"-\d{1,3}$", "", m.group(4)[1:]).strip()  # « -2 » : nom en double
            if text:
                return "%s · %s" % (text, date)
        return date
    return base


def read_boot_conf(path=None):
    """Lit cadre.txt (CLE=valeur, tolère les fins de ligne Windows et le BOM)."""
    conf = {}
    try:
        with open(path or BOOT_CONF, "r", encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                conf[k.strip().upper()] = v
    except OSError:
        pass
    return conf


def is_yes(v):
    return str(v).strip().lower() in ("1", "oui", "yes", "true", "vrai", "on")


def invite_token():
    """Jeton de l'accès invité, ou None si l'accès invité est désactivé."""
    if load_settings().get("qr_mode") != "invite":
        return None
    return (read_json(INVITE_FILE, {}) or {}).get("token") or None


def app_version():
    """Version de l'appli qui tourne (fichier VERSION du paquet, sinon celle de l'image)."""
    for p in (os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION"),
              "/etc/cadre-version"):
        try:
            with open(p, encoding="utf-8") as f:
                v = f.read().strip()
            if v:
                return v
        except OSError:
            pass
    return "dev"


def local_ip():
    """Première adresse IPv4 du cadre (celle qu'on met dans les QR codes)."""
    import subprocess
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=3).stdout
        ips = [ip for ip in out.split() if ":" not in ip]
        return ips[0] if ips else None
    except Exception:
        return None


def qr_url(mode, ip, token=None):
    """Adresse encodée dans le QR code affiché dans un coin de l'écran."""
    if not ip:
        return None
    if mode == "invite" and token:
        return "http://%s/invite/%s" % (ip, token)
    if mode == "standard":
        return "http://%s/" % ip
    return None
