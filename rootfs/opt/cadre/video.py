"""Vidéos du cadre : préparation à la réception, en tâche de fond.

Le Pi 3 et le Pi Zero 2 W ne décodent en matériel que le H.264 jusqu'en 1080p.
Chaque vidéo reçue (page web, Telegram, e-mail) est donc préparée une fois pour
toutes avant d'arriver dans l'album :
  - déjà en H.264 1080p au plus : simple recopie dans un .mp4 (quelques secondes) ;
  - sinon (HEVC des iPhone, 4K, VP9…) : conversion en H.264 720p, lente sur un
    Pi Zero 2 W (souvent plusieurs minutes), faite en priorité basse pour que le
    diaporama reste fluide.
Dans les deux cas la vidéo est coupée à la durée maximale choisie dans Affichage,
et les métadonnées (position GPS comprise) sont retirées, comme pour les photos.

Les vidéos en attente sont gardées dans /data/.videos (elles survivent à un
redémarrage). ffmpeg et mpv sont installés à la première vidéo s'ils manquent
(cadre mis à jour par internet depuis une version sans vidéo).
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid

import cadre_common as cc

QUEUE_DIR = os.path.join(cc.DATA_DIR, ".videos")
STATUS_FILE = os.path.join(cc.RUN_DIR, "videos.json")
ON_DEVICE = os.environ.get("CADRE_ON_DEVICE", "0") == "1"
PACKAGES = ("ffmpeg", "mpv")

COPY_BOX = (1920, 1080)      # au-delà, le décodeur matériel ne suit plus
COPY_RATE = 1920 * 1080 * 31  # pixels par seconde (1080p30, 720p60)
CONV_BOX = (1280, 720)       # taille des vidéos converties : rapide à convertir sur Pi Zero 2 W
CONV_FPS = 30
CONV_TIMEOUT = 3600          # une heure au plus pour une vidéo
TOOLS_RETRY = 1800           # nouvel essai d'installation de ffmpeg / mpv (pas d'internet…)


class VideoError(Exception):
    pass


def log(*a):
    print("[cadre-video]", *a, flush=True)


def have_ffmpeg():
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def have_player():
    return bool(os.environ.get("CADRE_MPV") or shutil.which("mpv"))


def is_video_upload(filename, mimetype=None):
    """Fichier reçu : est-ce une vidéo ? (par son nom ou son type)"""
    if (mimetype or "").startswith("video/"):
        return True
    return (filename or "").lower().endswith(cc.VIDEO_IN_EXT)


# --------------------------------------------------------------------------
# Analyse et conversion
# --------------------------------------------------------------------------
def _rate(r):
    try:
        a, b = (r or "0/1").split("/")
        return float(a) / float(b) if float(b) else 0.0
    except ValueError:
        return 0.0


def _created(tags):
    """Date de tournage (heure locale) d'après les métadonnées, ou None."""
    for k in ("com.apple.quicktime.creationdate", "creation_time", "date"):
        v = (tags or {}).get(k)
        if not v:
            continue
        v = v.strip().replace("Z", "+00:00")
        v = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", v)  # +0200 → +02:00
        try:
            d = datetime.datetime.fromisoformat(v[:32])
        except ValueError:
            continue
        if d.tzinfo is not None:
            d = d.astimezone().replace(tzinfo=None)
        if d.year >= 2000:
            return d
    return None


def probe(path):
    """Ce qu'il faut savoir d'une vidéo pour la préparer. Lève VideoError si illisible."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format",
                            "-show_streams", path], capture_output=True, text=True, timeout=60)
        d = json.loads(r.stdout or "{}")
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        raise VideoError("vidéo illisible (%s)" % e)
    streams = d.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    if not v:
        raise VideoError("ce fichier ne contient pas de vidéo")
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    rot = 0
    for sd in v.get("side_data_list") or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    if not rot and (v.get("tags") or {}).get("rotate"):
        rot = int(float(v["tags"]["rotate"]))
    fmt = d.get("format") or {}
    try:
        dur = float(fmt.get("duration") or v.get("duration") or 0)
    except ValueError:
        dur = 0.0
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    return {
        "codec": v.get("codec_name"), "profile": (v.get("profile") or ""),
        "pix_fmt": v.get("pix_fmt") or "", "width": w, "height": h,
        "rotation": rot % 360, "fps": _rate(v.get("avg_frame_rate")) or _rate(v.get("r_frame_rate")),
        "audio": a.get("codec_name") if a else None, "duration": dur,
        "created": _created(fmt.get("tags")) or _created(v.get("tags")),
    }


def playable(info):
    """Le décodeur matériel du Pi lit-il cette vidéo telle quelle ?"""
    w, h = info["width"], info["height"]
    if info["codec"] != "h264" or info["pix_fmt"] not in ("yuv420p", "yuvj420p"):
        return False
    if any(x in info["profile"] for x in ("10", "4:2:2", "4:4:4")):
        return False
    if not w or not h or max(w, h) > COPY_BOX[0] or min(w, h) > COPY_BOX[1]:
        return False
    return w * h * (info["fps"] or 30) <= COPY_RATE


def target_size(info, box=CONV_BOX):
    """Taille de la vidéo convertie (une fois tournée dans le bon sens), en nombres pairs."""
    w, h = info["width"], info["height"]
    if info["rotation"] in (90, 270):
        w, h = h, w
    big, small = (box[0], box[1])
    r = min(1.0, (big / w if w >= h else small / w), (small / h if w >= h else big / h))
    return max(2, int(w * r) // 2 * 2), max(2, int(h * r) // 2 * 2)


def ffmpeg_args(src, dst, info, max_s, convert):
    args = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y"]
    if convert:
        args += ["-threads", "2"]  # décodage : mémoire limitée sur Pi Zero 2 W (512 Mo)
    args += ["-i", src, "-t", str(int(max_s)), "-map", "0:v:0", "-map", "0:a:0?",
             "-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn"]
    if convert:
        w, h = target_size(info)
        vf = "scale=%d:%d:flags=fast_bilinear" % (w, h)
        if info["fps"] and info["fps"] > CONV_FPS + 1:
            vf += ",fps=%d" % CONV_FPS
        args += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                 "-profile:v", "high", "-level", "4.0", "-pix_fmt", "yuv420p"]
    else:
        args += ["-c:v", "copy"]
    if info["audio"] == "aac" or (info["audio"] == "mp3" and not convert):
        args += ["-c:a", "copy"]
    else:
        args += ["-c:a", "aac", "-b:a", "128k", "-ac", "2"]
    return args + ["-movflags", "+faststart", "-progress", "pipe:1", "-nostats", "-f", "mp4", dst]


def _low_priority(args):
    """Sur le cadre : en priorité basse, et dans son propre groupe de mémoire (une
    vidéo 4K trop lourde fait échouer la conversion, pas l'interface web)."""
    if not ON_DEVICE:
        return args
    pre = ["nice", "-n", "19"]
    if shutil.which("ionice"):
        pre += ["ionice", "-c", "3"]
    if shutil.which("systemd-run"):
        pre = ["systemd-run", "--scope", "--quiet", "--collect", "-p", "MemoryMax=320M",
               "-p", "MemorySwapMax=0"] + pre
    return pre + args


def transcode(src, dst, info, max_s, progress=None):
    """Prépare src dans dst (.mp4). Renvoie "copie" ou "conversion"."""
    convert = not playable(info)
    total = max(0.1, min(info["duration"] or max_s, max_s))
    p = subprocess.Popen(_low_priority(ffmpeg_args(src, dst, info, max_s, convert)),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    t0 = time.monotonic()
    try:
        for line in p.stdout:
            if line.startswith("out_time_us=") and progress:
                try:
                    progress(min(99, int(int(line.split("=")[1]) / 1e6 / total * 100)))
                except ValueError:
                    pass
            if time.monotonic() - t0 > CONV_TIMEOUT:
                p.kill()
                raise VideoError("conversion trop longue")
        err = p.stderr.read()
        rc = p.wait()
    finally:
        if p.poll() is None:
            p.kill()
    if rc != 0:
        if rc in (-9, 137):
            raise VideoError("vidéo trop lourde pour ce cadre")
        raise VideoError("conversion impossible (%s)" % (err.strip().splitlines() or ["erreur %d" % rc])[-1][:160])
    return "conversion" if convert else "copie"


def poster(video, dst, size=360):
    """Vignette JPEG d'une vidéo (une image prise vers le début)."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = os.path.join(os.path.dirname(dst), ".tmp-%s.jpg" % uuid.uuid4().hex[:8])
    vf = "scale=%d:%d:force_original_aspect_ratio=decrease" % (size, size)
    try:
        for ss in ("1", "0"):  # vidéo très courte : la première image
            r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", ss, "-i", video,
                                "-frames:v", "1", "-vf", vf, "-q:v", "4", "-f", "image2", tmp],
                               capture_output=True, timeout=60)
            if r.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp):
                os.replace(tmp, dst)
                return True
    except (OSError, subprocess.TimeoutExpired):
        pass
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return False


def duration(path):
    """Durée en secondes (0 si inconnue)."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", path], capture_output=True, text=True, timeout=20)
        return float(r.stdout.strip() or 0)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0.0


# --------------------------------------------------------------------------
# File d'attente
# --------------------------------------------------------------------------
def enqueue(src, filename, album, owner, stem=None, show=False):
    """Met une vidéo reçue en attente de préparation. src = chemin d'un fichier
    (déplacé) ou données (bytes). Renvoie l'identifiant de la tâche."""
    os.makedirs(QUEUE_DIR, exist_ok=True)
    jid = "%d-%s" % (time.time() * 1000, uuid.uuid4().hex[:6])
    path = os.path.join(QUEUE_DIR, jid + ".src")
    if isinstance(src, (bytes, bytearray)):
        cc.atomic_write(path, bytes(src))
    else:
        shutil.move(src, path)
    cc.write_json(os.path.join(QUEUE_DIR, jid + ".json"), {
        "album": album, "file": os.path.basename(filename or "video")[:120], "owner": owner,
        "stem": stem, "show": bool(show), "at": time.time()})
    _wake.set()
    return jid


def jobs():
    try:
        names = sorted(f[:-5] for f in os.listdir(QUEUE_DIR) if f.endswith(".json") and not f.startswith("."))
    except OSError:
        return []
    out = []
    for jid in names:
        j = cc.read_json(os.path.join(QUEUE_DIR, jid + ".json"))
        if j and os.path.exists(os.path.join(QUEUE_DIR, jid + ".src")):
            j["id"] = jid
            out.append(j)
    return out


def _drop(jid):
    for ext in (".src", ".json"):
        try:
            os.unlink(os.path.join(QUEUE_DIR, jid + ext))
        except OSError:
            pass


_state = {"current": None, "progress": 0, "message": "", "errors": []}
_wake = threading.Event()
_lock = threading.Lock()
_started = False


def view(album=None):
    """État de la préparation pour l'interface : vidéos en attente (de l'album), progression."""
    js = [j for j in jobs() if album is None or j.get("album") == album]
    cur = _state["current"]
    return {
        "pending": [{"file": j["file"], "album": j["album"],
                     "active": j["id"] == cur, "progress": _state["progress"] if j["id"] == cur else 0}
                    for j in js],
        "message": _state["message"],
        "errors": [e for e in _state["errors"] if album is None or e.get("album") == album][-5:],
    }


def _new_name(album, stem, date):
    stem = cc.safe_name(stem or "video", 60) or "video"
    base = "%s_%s" % (date.strftime("%Y%m%d-%H%M%S"), stem)
    adir = os.path.join(cc.PHOTOS_DIR, album)
    name, i = base + ".mp4", 1
    while os.path.exists(os.path.join(adir, name)) or os.path.exists(os.path.join(cc.HIDDEN_DIR, album, name)):
        i += 1
        name = "%s-%d.mp4" % (base, i)
    return name


def process(job, on_done=None):
    """Prépare une vidéo de la file et la range dans son album. Renvoie son nom."""
    jid = job["id"]
    src = os.path.join(QUEUE_DIR, jid + ".src")
    album = cc.safe_name(job.get("album")) or cc.DEFAULT_ALBUM
    info = probe(src)
    max_s = int(cc.load_settings().get("video_max") or 60)
    if max_s not in cc.VIDEO_MAX_CHOICES:
        max_s = 60
    stem = job.get("stem") or os.path.splitext(job.get("file") or "video")[0]
    name = _new_name(album, stem, info["created"] or datetime.datetime.fromtimestamp(job.get("at") or time.time()))
    adir = os.path.join(cc.PHOTOS_DIR, album)
    os.makedirs(adir, exist_ok=True)
    part = os.path.join(adir, "." + name + ".part")
    try:
        _state["progress"] = 0
        how = transcode(src, part, info, max_s, progress=lambda p: _state.__setitem__("progress", p))
        with open(part, "rb") as f:
            os.fsync(f.fileno())
        os.replace(part, os.path.join(adir, name))  # visible par l'afficheur une fois complète
    finally:
        if os.path.exists(part):
            os.unlink(part)
    poster(os.path.join(adir, name), os.path.join(cc.THUMBS_DIR, album, name))
    log("%s → %s/%s (%s)" % (job.get("file"), album, name, how))
    if on_done:
        on_done(album, name, job)
    return name


def ensure_tools():
    """Installe ffmpeg et mpv s'ils manquent. True s'ils sont là."""
    if have_ffmpeg() and have_player():
        return True
    if not ON_DEVICE:
        return have_ffmpeg()
    try:
        if "overlayroot" in open("/proc/cmdline").read():
            _state["message"] = ("Les vidéos ont besoin d'un logiciel à installer : enlevez "
                                 "LECTURE_SEULE=oui de cadre.txt, ou installez la dernière image.")
            return False
    except OSError:
        pass
    _state["message"] = "Installation du lecteur vidéo (une seule fois, quelques minutes)…"
    log("installation de", " ".join(PACKAGES))
    pre = ["systemd-run", "--wait", "--quiet", "--collect", "-p", "Nice=10",
           "--setenv=DEBIAN_FRONTEND=noninteractive"] if shutil.which("systemd-run") else []
    ok = False
    try:
        r = subprocess.run(pre + ["apt-get", "-o", "DPkg::Lock::Timeout=300", "update"],
                           capture_output=True, timeout=1200)
        if r.returncode == 0:
            r = subprocess.run(pre + ["apt-get", "-o", "DPkg::Lock::Timeout=300", "install", "-y",
                                      "--no-install-recommends", *PACKAGES],
                               capture_output=True, timeout=3600, env=dict(os.environ, DEBIAN_FRONTEND="noninteractive"))
            ok = r.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as e:
        log("installation impossible :", e)
    ok = ok and have_ffmpeg() and have_player()
    _state["message"] = "" if ok else ("Le lecteur vidéo n'a pas pu être installé (pas d'internet ?). "
                                       "Nouvel essai dans 30 minutes.")
    return ok


def videos_in_albums():
    """Y a-t-il des vidéos dans les albums ? (pour installer le lecteur s'il manque)"""
    for a in cc.list_albums():
        if any(cc.is_video(n) for n in cc.list_photos(a)):
            return True
    return False


_want_tools = threading.Event()


def _loop(on_done, on_error):
    tools_at = 0
    while True:
        _wake.wait(30)
        _wake.clear()
        # vidéos dans les albums mais pas de lecteur (cadre mis à jour par internet) : on l'installe
        if ON_DEVICE and not have_player() and (_want_tools.is_set() or videos_in_albums()) \
                and time.time() - tools_at >= (60 if _want_tools.is_set() else TOOLS_RETRY):
            _want_tools.clear()
            tools_at = time.time()
            ensure_tools()
        while True:
            js = jobs()
            if not js:
                break
            if not (have_ffmpeg() and have_player()) and time.time() - tools_at >= TOOLS_RETRY:
                tools_at = time.time()
                ensure_tools()
            if not have_ffmpeg():
                break  # on réessaiera plus tard ; les vidéos restent en attente
            job = js[0]
            _state["current"] = job["id"]
            try:
                process(job, on_done)
            except Exception as e:
                msg = str(e) if isinstance(e, VideoError) else "erreur : %s" % e
                log("vidéo %s abandonnée : %s" % (job.get("file"), msg))
                _state["errors"] = (_state["errors"] + [{"file": job.get("file"), "album": job.get("album"),
                                                         "error": msg[:200], "at": time.time()}])[-20:]
                if on_error:
                    try:
                        on_error(job, msg)
                    except Exception:
                        pass
            finally:
                _drop(job["id"])
                _state["current"] = None
                _state["progress"] = 0


def start(on_done=None, on_error=None):
    """Lance la préparation des vidéos en arrière-plan (dans le processus de l'interface)."""
    global _started
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, args=(on_done, on_error), daemon=True, name="videos").start()
    _wake.set()  # vidéos laissées en attente avant un redémarrage


def wake(tools=False):
    if tools:
        _want_tools.set()
    _wake.set()
