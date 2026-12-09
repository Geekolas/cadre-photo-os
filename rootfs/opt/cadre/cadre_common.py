"""Code partagé entre l'afficheur et l'interface web du cadre photo."""
import datetime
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
ALIVE_FILE = os.path.join(RUN_DIR, "slideshow-alive")        # touché par l'afficheur toutes les ~5 s
DISPLAY_ERROR_FILE = os.path.join(RUN_DIR, "display-error.json")  # aucune sortie d'affichage
CLOCK_SET_FILE = os.path.join(RUN_DIR, "clock-set")          # heure donnée par un téléphone

# mises à jour par internet (voir /usr/local/sbin/cadre-update) : l'appli seule, hors photos
APP_UPDATE_DIR = os.environ.get("CADRE_APP_DIR", os.path.join(DATA_DIR, "app"))
UPDATE_STATUS_FILE = os.path.join(APP_UPDATE_DIR, "status.json")

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
# vidéos prêtes à passer sur le cadre (toujours en .mp4 H.264 : voir video.py)
VIDEO_EXT = (".mp4",)
MEDIA_EXT = IMAGE_EXT + VIDEO_EXT
# vidéos acceptées à la réception (converties si besoin)
VIDEO_IN_EXT = (".mp4", ".mov", ".m4v", ".3gp", ".mkv", ".webm", ".avi", ".mts", ".m2ts", ".mpg", ".mpeg")
VIDEO_MAX_CHOICES = (30, 60, 120, 300)
VIDEO_REPEAT_CHOICES = ("1", "2", "3", "photo")  # durée maximale gardée d'une vidéo (secondes)
DEFAULT_ALBUM = "Général"

DEFAULT_SETTINGS = {
    "interval": 15,             # secondes par photo (5 s à 24 h)
    "order": "random",          # random | date | name
    "transition": "fade",       # fade | slide (glissement) | black (fondu au noir) | random | none
    "transition_speed": "normal",  # fast | normal | slow (voir slideshow.TRANSITION_SPEEDS)
    "motion": False,            # zoom lent (effet Ken Burns), avec le GPU
    "fit": "contain",           # contain (ajuster) | cover (remplir)
    "blur_background": True,    # fond flou pour combler les bandes
    "rotation": 0,              # 0 / 90 / 180 / 270
    "pair_photos": False,       # 2 portraits côte à côte (écran en largeur) / 2 paysages (en hauteur)
    "albums": [],               # [] = tous les albums
    "video_sound": False,       # son des vidéos (coupé par défaut)
    "video_max": 60,            # durée maximale gardée d'une vidéo reçue (secondes)
    "video_repeat": "1",        # passages d'une vidéo : 1, 2, 3 ou photo (en boucle jusqu'à la durée d'une photo)
    # heure et date de l'écran : deux éléments indépendants, chacun avec sa
    # position, sa taille, sa police, sa graisse, sa couleur et son effet
    "show_time": False,
    "time_pos": "br",           # tl tc tr c bl bc br (coins, milieux haut/bas, centre)
    "time_size": "l",           # xs s m l xl xxl (voir TEXT_SIZES)
    "time_font": "classique",   # classique | moderne | elegante | horloge
    "time_weight": "bold",      # light | regular | bold
    "time_italic": False,
    "time_color": "#ffffff",
    "time_effect": "contour",   # contour | ombre | fond | aucun
    "time_format": "hm",        # hm (14:05) | h (14 h 05) | 12 (2:05)
    "show_date": False,
    "date_pos": "br",
    "date_size": "s",
    "date_font": "classique",
    "date_weight": "regular",
    "date_italic": False,
    "date_color": "#ffffff",
    "date_effect": "contour",
    "date_format": "long",      # long | long_annee | court | chiffres
    "show_caption": False,      # date de prise de vue, sur chaque photo, mêmes réglages que l'heure
    "photo_pos": "bl",
    "photo_size": "s",
    "photo_font": "classique",
    "photo_weight": "regular",
    "photo_italic": False,
    "photo_color": "#ffffff",
    "photo_effect": "contour",
    "photo_format": "chiffres",  # chiffres | long | court | mois | annee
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


TEXT_POSITIONS = ("tl", "tc", "tr", "c", "bl", "bc", "br")
TEXT_SIZES = {"xs": 0.5, "s": 0.7, "m": 1.0, "l": 1.6, "xl": 2.4, "xxl": 3.6}  # × 1/22 de la hauteur
TEXT_FONTS = ("classique", "moderne", "elegante", "horloge")
TEXT_WEIGHTS = ("light", "regular", "bold")
TEXT_EFFECTS = ("contour", "ombre", "fond", "aucun")
TIME_FORMATS = ("hm", "h", "12")
DATE_FORMATS = ("long", "long_annee", "court", "chiffres")
PHOTO_FORMATS = ("chiffres", "long", "court", "mois", "annee")
_JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
_MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
         "septembre", "octobre", "novembre", "décembre"]
_MOIS_COURT = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août",
               "sept.", "oct.", "nov.", "déc."]


def format_time(now, fmt):
    if fmt == "h":
        return "%d h %02d" % (now.hour, now.minute)
    if fmt == "12":
        return "%d:%02d" % ((now.hour % 12) or 12, now.minute)
    return now.strftime("%H:%M")


def format_date(now, fmt):
    if fmt == "chiffres":
        return now.strftime("%d/%m/%Y")
    if fmt == "court":
        return "%s %d %s" % (_JOURS[now.weekday()][:3] + ".", now.day, _MOIS_COURT[now.month - 1])
    d = "%s %d %s" % (_JOURS[now.weekday()], now.day, _MOIS[now.month - 1])
    return d + (" %d" % now.year) if fmt == "long_annee" else d


def format_photo_date(d, fmt):
    """Date de prise de vue (datetime.date) au format choisi pour l'écran."""
    if fmt == "long":
        return "%s %d %s %d" % (_JOURS[d.weekday()], d.day, _MOIS[d.month - 1], d.year)
    if fmt == "court":
        return "%d %s %d" % (d.day, _MOIS_COURT[d.month - 1], d.year)
    if fmt == "mois":
        return "%s %d" % (_MOIS[d.month - 1], d.year)
    if fmt == "annee":
        return str(d.year)
    return "%02d/%02d/%d" % (d.day, d.month, d.year)


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    saved = read_json(SETTINGS_FILE, {}) or {}
    if "show_clock" in saved and "show_time" not in saved:
        # ancien réglage unique « heure et date » : on garde ce qui était affiché
        s["show_time"] = s["show_date"] = bool(saved["show_clock"])
    s.update(saved)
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


def is_video(name):
    return (name or "").lower().endswith(VIDEO_EXT)


def list_photos(album):
    """Photos et vidéos prêtes d'un album (les fichiers en cours d'écriture commencent par un point)."""
    d = os.path.join(PHOTOS_DIR, album)
    try:
        return sorted(f for f in os.listdir(d)
                      if f.lower().endswith(MEDIA_EXT) and not f.startswith("."))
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
                           if f.lower().endswith(MEDIA_EXT) and not f.startswith("."))
        except OSError:
            continue
        if names:
            out[a] = names
    return out


def caption_from_name(fname, fmt="chiffres"):
    """Légende lisible à partir du nom 'AAAAMMJJ-HHMMSS_nom.jpg' : la date (au format
    fmt, voir PHOTO_FORMATS), précédée du texte quand le nom est
    'AAAAMMJJ-HHMMSS_~texte.jpg' (photo reçue avec légende)."""
    base = os.path.splitext(fname)[0]
    m = re.match(r"^(\d{4})(\d{2})(\d{2})-\d{6}_(.*)$", base)
    if m:
        date = "%s/%s/%s" % (m.group(3), m.group(2), m.group(1))
        if fmt != "chiffres":
            try:
                date = format_photo_date(datetime.date(*map(int, m.group(1, 2, 3))), fmt)
            except ValueError:
                pass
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


def clock_trusted():
    """L'heure du cadre est-elle sûre ? Le Pi n'a pas d'horloge à pile : sans internet
    (point d'accès, réseau qui bloque NTP), il repart de l'heure enregistrée avant
    l'arrêt, qui peut être fausse de plusieurs heures. L'heure est sûre si elle a été
    synchronisée par internet, ou donnée par le téléphone d'un utilisateur."""
    forced = os.environ.get("CADRE_CLOCK_SYNC")
    if forced is not None:  # tests
        return forced == "1"
    if os.path.exists(CLOCK_SET_FILE) or os.path.exists("/run/systemd/timesync/synchronized"):
        return True
    import subprocess
    try:
        out = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except FileNotFoundError:
        return True  # pas de systemd (ordinateur de développement) : on fait confiance
    except Exception:
        return False
    return out == "yes"


# Fichiers système livrés avec les mises à jour par internet (dossier systeme/ du
# paquet) : chemin, droits, service à relancer quand le fichier change.
SYSTEM_FILES = [
    ("usr/local/sbin/cadre-wifi", 0o755, "cadre-network"),
    ("usr/local/sbin/cadre-boot", 0o755, None),
    ("etc/systemd/timesyncd.conf.d/cadre.conf", 0o644, "systemd-timesyncd"),
]


def sync_system_files(app_dir=None, root=None):
    """Installe les fichiers système fournis par la version de l'appli qui tourne,
    s'ils diffèrent de ceux du système. Renvoie les services à relancer."""
    import subprocess
    app_dir = app_dir or os.path.dirname(os.path.abspath(__file__))
    root = root or os.environ.get("CADRE_ROOT", "/")
    restart = []
    for rel, mode, unit in SYSTEM_FILES:
        src = os.path.join(app_dir, "systeme", rel)
        dst = os.path.join(root, rel)
        try:
            with open(src, "rb") as f:
                new = f.read()
        except OSError:
            continue  # version sans ce fichier (image d'origine) : rien à faire
        try:
            with open(dst, "rb") as f:
                if f.read() == new:
                    continue
        except OSError:
            pass
        if mode & 0o100 and new.startswith(b"#!/bin/bash"):
            # script abîmé : on garde l'ancien plutôt que de casser le Wi-Fi
            if subprocess.run(["bash", "-n", src], capture_output=True).returncode != 0:
                continue
        atomic_write(dst, new)  # nouveau fichier puis rename : un script en cours n'est pas touché
        os.chmod(dst, mode)
        if unit and unit not in restart:
            restart.append(unit)
    return restart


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
