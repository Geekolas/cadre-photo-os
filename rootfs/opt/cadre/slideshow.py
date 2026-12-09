#!/usr/bin/env python3
"""Afficheur du cadre photo : diaporama plein écran sans serveur graphique.

Sorties possibles :
  - gpu : OpenGL ES par SDL2 en KMS/DRM (voir gpu.py), par défaut : transitions
          et zoom lent fluides
  - fb  : écriture directe dans /dev/fb0 (émulation fbdev du pilote KMS), si le
          GPU n'est pas utilisable
  - file: (tests) enregistre les images composées dans un dossier

Les photos sont lues dans /data/photos/<album>/, les réglages dans
/data/config/settings.json (relus à chaud), les commandes de l'interface web
arrivent par /run/cadre/cmd.
"""
import argparse
import datetime
import json
import math
import mmap
import os
import random
import shutil
import signal
import socket
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cadre_common as cc  # noqa: E402
import gpu  # noqa: E402
from gpu import Scene  # noqa: E402

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps  # noqa: E402

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

try:
    RESAMPLE = Image.Resampling.LANCZOS
    BILINEAR = Image.Resampling.BILINEAR
except AttributeError:  # Pillow ancien
    RESAMPLE = Image.LANCZOS
    BILINEAR = Image.BILINEAR

FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def log(*a):
    print("[cadre]", *a, flush=True)


def font(size, bold=False):
    paths = FONT_PATHS[::-1] if bold else FONT_PATHS
    for p in paths:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


# --------------------------------------------------------------------------
# Sorties d'affichage
# --------------------------------------------------------------------------
# Passage d'une photo à l'autre (réglage « transition ») et durée selon la vitesse
TRANSITIONS = ("fade", "slide", "black", "none", "random")
TRANSITION_SPEEDS = {"fast": 0.8, "normal": 1.5, "slow": 3.0}
MOTION_ZOOM = 1.12      # zoom lent : jusqu'à 12 % plus grand
MOTION_MAX = 90.0       # au-delà (photo affichée longtemps), l'image s'arrête


def transition_for(s):
    """(sorte, durée en secondes) du prochain passage d'une image à l'autre."""
    kind = s.get("transition", "fade")
    if kind == "random":
        kind = random.choice(("fade", "slide", "black"))
    if kind not in ("fade", "slide", "black"):
        return "none", 0.0
    return kind, TRANSITION_SPEEDS.get(s.get("transition_speed"), TRANSITION_SPEEDS["normal"])


def make_motion(interval, trans):
    """Zoom lent (effet « Ken Burns ») : un peu de zoom avant ou arrière en glissant
    vers un endroit de la photo pris au hasard, sur toute la durée d'affichage."""
    def pt():
        a = random.uniform(0, 2 * math.pi)
        r = random.uniform(0.4, 1.0)
        return (r * math.cos(a), r * math.sin(a))
    z = (1.0, MOTION_ZOOM) if random.random() < 0.5 else (MOTION_ZOOM, 1.0)
    return {"t0": time.monotonic(), "dur": min(MOTION_MAX, interval + 2 * trans),
            "z0": z[0], "z1": z[1], "f0": pt(), "f1": pt()}


class Backend:
    """Ce que toutes les sorties savent faire. Celles sans GPU affichent l'image
    complète (Scene.flat) et font leurs transitions elles-mêmes, sans zoom lent."""
    animates = False  # zoom lent possible (GPU)

    def present(self, scene, kind="none", duration=0.0):
        new = scene.flat()
        old = getattr(self, "_last", None)
        self._scene = scene
        if kind in ("fade", "slide", "black") and duration > 0 and new.size == self.size:
            self.transition(old if old is not None and old.size == new.size
                            else Image.new("RGB", new.size), new, kind, duration)
        else:
            self.show(new)
        self._last = new

    def transition(self, old, new, kind, duration):
        self.show(new)

    def update_overlay(self, overlay):
        sc = getattr(self, "_scene", None)
        if sc is not None:
            self.present(Scene(sc.base, overlay, None, sc.rot, sc.lsize))

    def idle(self, seconds):
        time.sleep(seconds)

    def blank(self, on):
        pass

    def release(self):
        """L'écran est prêté au lecteur vidéo (mpv)."""

    def reacquire(self):
        pass

    def poll_quit(self):
        return False


class FileBackend(Backend):
    """Pour les tests : écrit chaque image affichée dans un dossier."""
    name = "file"

    def __init__(self, outdir, size=(1920, 1080)):
        self.outdir = outdir
        self.size = size
        self.n = 0
        self.transitions = []  # sortes de transitions demandées (tests)
        os.makedirs(outdir, exist_ok=True)

    def show(self, im):
        self.n += 1
        im.save(os.path.join(self.outdir, "frame-%04d.png" % self.n))

    def transition(self, old, new, kind, duration):
        self.transitions.append(kind)
        self.show(new)


class FBBackend(Backend):
    """Écriture directe dans le framebuffer Linux (/dev/fb0), par le processeur.
    Repli quand le GPU n'est pas utilisable : transitions plus lentes."""
    name = "fb"

    def __init__(self, dev="/dev/fb0"):
        sysd = "/sys/class/graphics/" + os.path.basename(dev)
        w, h = [int(x) for x in open(sysd + "/virtual_size").read().strip().split(",")]
        self.bpp = int(open(sysd + "/bits_per_pixel").read().strip())
        try:
            self.stride = int(open(sysd + "/stride").read().strip())
        except OSError:
            self.stride = w * self.bpp // 8
        if self.bpp not in (16, 24, 32):
            raise RuntimeError("profondeur framebuffer non gérée : %d" % self.bpp)
        # virtual_size peut contenir un double tampon : on n'utilise que la 1re page
        try:
            mode = open(sysd + "/modes").read().split()[0]  # ex. U:1920x1080p-60
            mw, mh = mode.split(":")[1].split("p")[0].split("i")[0].split("x")
            w, h = int(mw), int(mh)
        except Exception:
            pass
        self.size = (w, h)
        self.blank_path = sysd + "/blank"
        self.fd = os.open(dev, os.O_RDWR)
        self.mem = mmap.mmap(self.fd, self.stride * h)
        self.view = np.ndarray((h, self.stride), np.uint8, buffer=self.mem) if np is not None else None
        global_graphics_mode(self)
        log("framebuffer %dx%d %dbpp stride=%d" % (w, h, self.bpp, self.stride))

    def _pack(self, im):
        w, h = self.size
        if self.bpp == 32:
            data = im.tobytes("raw", "BGRX")
        elif self.bpp == 24:
            data = im.tobytes("raw", "BGR")
        else:  # RGB565
            if np is not None:
                a = np.asarray(im, dtype=np.uint16)
                v = ((a[..., 0] >> 3) << 11) | ((a[..., 1] >> 2) << 5) | (a[..., 2] >> 3)
                data = v.astype("<u2").tobytes()
            else:
                data = bytearray()
                for r, g, b in im.getdata():
                    v = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
                    data += bytes((v & 0xFF, v >> 8))
                data = bytes(data)
        row = w * self.bpp // 8
        if row == self.stride:
            return data
        pad = b"\0" * (self.stride - row)
        return b"".join(data[y * row:(y + 1) * row] + pad for y in range(h))

    def show(self, im):
        if im.size != self.size:
            im = im.resize(self.size)
        self.mem.seek(0)
        self.mem.write(self._pack(im.convert("RGB")))

    def transition(self, old, new, kind, duration):
        """Calculée directement sur les octets de l'écran (pas d'image intermédiaire)."""
        if np is None or self.bpp == 16:
            return self.show(new)  # RGB565 : mélange impossible sur les octets
        h = self.size[1]
        a = np.frombuffer(self._pack(old.convert("RGB")), np.uint8).reshape(h, self.stride)
        b = np.frombuffer(self._pack(new.convert("RGB")), np.uint8).reshape(h, self.stride)
        d = b.astype(np.int16) - a if kind == "fade" else None
        t0 = time.monotonic()
        while True:
            k = (time.monotonic() - t0) / duration
            if k >= 1:
                break
            self.mix(a, b, d, kind, k)
        self.view[:] = b

    def mix(self, a, b, d, kind, k):
        """Une image de la transition (avancement k de 0 à 1), écrite dans l'écran."""
        e = k * k * (3 - 2 * k)
        px = self.bpp // 8
        row = self.size[0] * px
        if kind == "slide":  # simples copies de mémoire : rapide
            x = int(self.size[0] * e) * px
            self.view[:, :row - x] = a[:, x:row]
            self.view[:, row - x:row] = b[:, :x]
        elif kind == "black":
            f = int(256 * (1 - 2 * k)) if k < 0.5 else int(256 * (2 * k - 1))
            src = a if k < 0.5 else b
            self.view[:] = (src.astype(np.uint16) * max(0, f) >> 8).astype(np.uint8)
        else:  # d = b - a en 16 bits ; × 128 au plus : pas de dépassement
            self.view[:] = (a + (d * int(e * 128) >> 7)).astype(np.uint8)

    def blank(self, on):
        try:
            with open(self.blank_path, "w") as f:
                f.write("4" if on else "0")  # FB_BLANK_POWERDOWN → DPMS off
        except OSError as e:
            log("mise en veille écran impossible :", e)

    def release(self):
        # mpv prend la main sur l'écran (DRM) ; à sa sortie, le noyau rend l'écran
        # au framebuffer, qu'on redessine aussitôt
        pass

    def reacquire(self):
        global_graphics_mode(self, again=True)


def global_graphics_mode(obj, again=False):
    """Empêche la console texte (curseur, messages) de dessiner par-dessus l'écran."""
    try:
        import fcntl
        tty = getattr(obj, "tty", None)
        if tty is None:
            if again:
                return
            tty = os.open("/dev/tty1", os.O_RDWR)
            os.write(tty, b"\033[?25l\033[2J")
            obj.tty = tty
        fcntl.ioctl(tty, 0x4B3A, 0x01)  # KDSETMODE, KD_GRAPHICS
    except OSError as e:
        if not again:
            log("tty1 en mode graphique impossible :", e)


class GPUBackend(gpu.GPUBackend):
    """Sortie par le GPU (voir gpu.py), avec la console texte cachée."""

    def __init__(self, **kw):
        super().__init__(**kw)
        global_graphics_mode(self)
        log("GPU : %s / %s %dx%d" % (self.vdriver, self.renderer, *self.size))

    def reacquire(self):
        global_graphics_mode(self, again=True)
        super().reacquire()


GLES_PACKAGES = ("libgles2", "libegl1", "libgl1-mesa-dri", "libgbm1")
_gles_install = {"state": None}  # None | "running" | "done" | "failed"


def install_gles_later():
    """Cadres mis à jour par internet depuis une image ancienne : les bibliothèques
    OpenGL ES manquent. On les installe en arrière-plan (une fois) ; l'afficheur
    redémarre alors sur le GPU (voir main)."""
    if _gles_install["state"] or not os.path.exists("/etc/cadre-version") or os.geteuid() != 0:
        return
    try:
        if "overlayroot" in open("/proc/cmdline").read():
            return  # racine en lecture seule
    except OSError:
        pass
    import threading

    def run():
        _gles_install["state"] = "running"
        log("installation de", " ".join(GLES_PACKAGES), "(affichage par le GPU)")
        ok = False
        try:
            env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
            for cmd in (["apt-get", "-o", "DPkg::Lock::Timeout=300", "update"],
                        ["apt-get", "-o", "DPkg::Lock::Timeout=300", "install", "-y",
                         "--no-install-recommends", *GLES_PACKAGES]):
                r = subprocess.run(["nice", "-n", "10"] + cmd, capture_output=True, timeout=1800, env=env)
                if r.returncode != 0:
                    log("installation impossible :", (r.stderr or b"").decode("utf-8", "replace")[-300:])
                    break
            else:
                ok = not gpu.gles_missing()
        except (OSError, subprocess.TimeoutExpired) as e:
            log("installation impossible :", e)
        _gles_install["state"] = "done" if ok else "failed"
    threading.Thread(target=run, daemon=True).start()


def open_backend(choice):
    errors = []
    order = {"fb": ["fb"], "gpu": ["gpu", "fb"], "sdl": ["gpu", "fb"]}.get(choice, ["gpu", "fb"])
    for b in order:
        try:
            if b == "fb":
                if not os.path.exists("/dev/fb0"):
                    raise RuntimeError("/dev/fb0 absent")
                return FBBackend()
            return GPUBackend()
        except Exception as e:  # on essaie la sortie suivante
            errors.append("%s: %s" % (b, e))
            log("sortie %s indisponible : %s" % (b, e))
            if b == "gpu" and gpu.gles_missing():
                install_gles_later()
    raise RuntimeError("aucune sortie d'affichage : " + " ; ".join(errors))


# --------------------------------------------------------------------------
# Composition des images
# --------------------------------------------------------------------------
def fit_size(src, box, cover):
    sw, sh = src
    bw, bh = box
    r = max(bw / sw, bh / sh) if cover else min(bw / sw, bh / sh)
    return max(1, round(sw * r)), max(1, round(sh * r))


def compose_photo(path, size, s):
    im = Image.open(path)
    im.draft("RGB", (size[0] * 2, size[1] * 2))  # décodage JPEG réduit = rapide
    im = ImageOps.exif_transpose(im).convert("RGB")
    W, H = size
    canvas = Image.new("RGB", size, (0, 0, 0))
    cover = s.get("fit") == "cover"
    if not cover and s.get("blur_background", True):
        # fond flou : photo en mode "remplir", réduite, floutée puis agrandie
        bw, bh = fit_size(im.size, (W // 8 + 1, H // 8 + 1), True)
        bg = im.resize((bw, bh), BILINEAR).filter(ImageFilter.GaussianBlur(4))
        bg = bg.resize(fit_size(bg.size, size, True), BILINEAR)
        bx, by = (bg.width - W) // 2, (bg.height - H) // 2
        bg = bg.crop((bx, by, bx + W, by + H))
        bg = Image.eval(bg, lambda v: int(v * 0.6))  # assombri
        canvas.paste(bg, (0, 0))
    fw, fh = fit_size(im.size, size, cover)
    fg = im.resize((fw, fh), RESAMPLE)
    if cover:
        x, y = (fw - W) // 2, (fh - H) // 2
        canvas.paste(fg.crop((x, y, x + W, y + H)), (0, 0))
    else:
        canvas.paste(fg, ((W - fw) // 2, (H - fh) // 2))
    return canvas


_orient_cache = {}


def photo_orientation(p):
    """"portrait", "landscape" ou "square" pour la photo p = (album, nom), d'après
    l'en-tête du fichier seulement (pas de décodage : rapide sur Pi Zero)."""
    if p in _orient_cache:
        return _orient_cache[p]
    if cc.is_video(p[1]):
        return None  # une vidéo passe toujours seule
    try:
        with Image.open(os.path.join(cc.PHOTOS_DIR, p[0], p[1])) as im:
            w, h = im.size
            try:
                if im.getexif().get(0x0112) in (5, 6, 7, 8):  # photo pivotée d'un quart de tour
                    w, h = h, w
            except Exception:
                pass
        o = "portrait" if h > w else "landscape" if w > h else "square"
    except Exception:
        o = None  # illisible : jamais appariée, l'affichage normal signalera l'erreur
    if len(_orient_cache) > 20000:
        _orient_cache.clear()
    _orient_cache[p] = o
    return o


def pair_orientation(s, size):
    """Orientation des photos à afficher par deux, ou None (option coupée).
    Écran en largeur (0° / 180°) : deux portraits côte à côte ;
    écran en hauteur (90° / 270°) : deux paysages l'un au-dessus de l'autre."""
    if not s.get("pair_photos"):
        return None
    return "portrait" if size[0] > size[1] else "landscape" if size[1] > size[0] else None


def pair_boxes(size):
    """Les deux emplacements (x0, y0, x1, y1) d'un écran partagé en deux."""
    W, H = size
    gap = max(2, min(W, H) // 120)
    if W >= H:
        w = (W - gap) // 2
        return [(0, 0, w, H), (W - w, 0, W, H)]
    h = (H - gap) // 2
    return [(0, 0, W, h), (0, H - h, W, H)]


def compose_pair(paths, size, s):
    """Deux photos dans un même écran, séparées par un mince filet noir."""
    canvas = Image.new("RGB", size, (0, 0, 0))
    for path, (x0, y0, x1, y1) in zip(paths, pair_boxes(size)):
        canvas.paste(compose_photo(path, (x1 - x0, y1 - y0), s), (x0, y0))
    return canvas


FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
_DEJAVU = "/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf"
# police → graisse → fichier (sans italique : penché à la volée)
FAMILIES = {
    "classique": {"light": _DEJAVU % "", "regular": _DEJAVU % "", "bold": _DEJAVU % "-Bold"},
    "moderne": {w: "inter-%s.otf" % w for w in ("light", "regular", "bold")},
    "elegante": {"light": "caladea-regular.ttf", "regular": "caladea-regular.ttf", "bold": "caladea-bold.ttf"},
    "horloge": {w: "mono-%s.ttf" % w for w in ("light", "regular", "bold")},
}
_font_cache = {}


def text_font(family, weight, italic, size):
    """(police, à pencher soi-même) pour un élément de texte de l'écran."""
    fam = FAMILIES.get(family) or FAMILIES["classique"]
    name = fam.get(weight) or fam["regular"]
    slant = False
    if italic:
        it = name.replace("regular", "").replace(".", "italic.")  # inter-bold → inter-bolditalic
        if not os.path.isabs(name) and os.path.exists(os.path.join(FONT_DIR, it)):
            name = it
        else:
            slant = True
    key = (name, size)
    if key not in _font_cache:
        if len(_font_cache) > 24:
            _font_cache.clear()
        try:
            _font_cache[key] = ImageFont.truetype(os.path.join(FONT_DIR, name), size)
        except OSError:  # police absente : celle d'origine
            _font_cache[key] = font(size, bold=(weight == "bold"))
    return _font_cache[key], slant


def parse_color(v, default=(255, 255, 255)):
    try:
        v = v.lstrip("#")
        return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4)) if len(v) == 6 else default
    except (AttributeError, ValueError):
        return default


def render_text(txt, s, prefix, unit):
    """Élément de texte (heure ou date) rendu à part, avec son style, en RGBA.
    Renvoie (calque, boîte utile (x0, y0, x1, y1) dans le calque)."""
    fs = max(8, int(unit * cc.TEXT_SIZES.get(s.get(prefix + "_size"), 1.0)))
    f, slant = text_font(s.get(prefix + "_font"), s.get(prefix + "_weight"), s.get(prefix + "_italic"), fs)
    color = parse_color(s.get(prefix + "_color"))
    effect = s.get(prefix + "_effect")
    asc, desc = f.getmetrics()
    w, h = int(f.getlength(txt)) + 1, asc + desc
    m = max(4, fs // 3)  # marge pour le contour, l'ombre, la pente et le fond
    shear = 0.2 if slant else 0
    lw, lh = w + 2 * m + int(h * shear), h + 2 * m
    layer = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    if effect == "contour":
        sw = max(1, round(fs / 19))
        d.text((m, m), txt, font=f, fill=color + (255,), stroke_width=sw, stroke_fill=(0, 0, 0, 255))
    else:
        d.text((m, m), txt, font=f, fill=color + (255,))
    if shear:  # faux italique : on penche le texte (le bas reste en place)
        layer = layer.transform(layer.size, Image.AFFINE, (1, shear, -shear * (m + h), 0, 1, 0), BILINEAR)
    box = (m, m, m + w + int(h * shear), m + h)
    if effect == "ombre":
        off = max(1, fs // 16)
        a = layer.getchannel("A").filter(ImageFilter.GaussianBlur(max(1, fs // 22)))
        sh = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        sh.paste((0, 0, 0, 200), (off, off), a.point(lambda v: v * 200 // 255))
        layer = Image.alpha_composite(sh, layer)
    elif effect == "fond":
        pad = max(3, fs // 5)
        bg = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        box = (box[0] - pad, box[1] - pad // 2, box[2] + pad, box[3] + pad // 2)
        ImageDraw.Draw(bg).rounded_rectangle(box, radius=pad, fill=(0, 0, 0, 140))
        layer = Image.alpha_composite(bg, layer)
    return layer, box


def put(canvas, layer, xy):
    """Colle un calque RGBA ; sur un calque transparent (zoom lent), en gardant
    sa transparence."""
    if canvas.mode != "RGBA":
        canvas.paste(layer, xy, layer)
        return
    x, y = xy
    cx, cy = max(0, -x), max(0, -y)
    if cx or cy:
        layer = layer.crop((cx, cy, layer.width, layer.height))
    canvas.alpha_composite(layer, (x + cx, y + cy))


def _hits(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def draw_overlays(canvas, s, caption=None, boxes=None, now=None):
    """Heure, date du jour et date de prise de vue : trois éléments indépendants,
    chacun à sa place et dans son style. La date de prise de vue se place dans
    chaque photo (caption = liste, boxes = leurs emplacements quand elles sont
    deux), l'heure et la date du jour dans l'écran. Au même endroit, ils
    s'empilent ; sinon ils s'évitent.
    Note dans canvas.info["cadre_occupe"] la hauteur prise dans chaque coin,
    pour que le QR code se place à côté."""
    captions = caption if isinstance(caption, list) else [caption]
    W, H = canvas.size
    screen = (0, 0, W, H)
    unit = max(14, H // 22)
    pad = unit // 2
    groups = {}  # (emplacement, position) → éléments, du bord vers l'intérieur

    def add(box, prefix, txt):
        pos = s.get(prefix + "_pos")
        pos = pos if pos in cc.TEXT_POSITIONS else cc.DEFAULT_SETTINGS[prefix + "_pos"]
        groups.setdefault((tuple(box), pos), []).append(render_text(txt, s, prefix, unit))

    if s.get("show_caption"):
        for cap, box in zip(captions, boxes or [screen]):
            if cap:
                add(box, "photo", cap)
    now = now or datetime.datetime.now()
    if s.get("show_time"):
        add(screen, "time", cc.format_time(now, s.get("time_format")))
    if s.get("show_date"):
        add(screen, "date", cc.format_date(now, s.get("date_format")))
    gap = max(1, unit // 20)
    used, drawn = {}, []
    # d'abord les dates des photos (dans leur photo), puis l'heure et la date du jour
    for (box, pos), items in sorted(groups.items(), key=lambda g: g[0][0] == screen):
        bx0, by0, bx1, by1 = box
        if pos[0] == "b":
            items = items[::-1]  # en bas : le premier élément au plus près du bord
        gw = max(b[2] - b[0] for _, b in items)
        gh = sum(b[3] - b[1] for _, b in items) + gap * (len(items) - 1)
        gx = bx0 + pad if pos[-1] == "l" else bx1 - pad - gw if pos[-1] == "r" else (bx0 + bx1 - gw) // 2
        y = by0 + pad if pos[0] == "t" else by1 - pad - gh if pos[0] == "b" else (by0 + by1 - gh) // 2
        for r in sorted(drawn, key=lambda r: -r[1] if pos[0] == "b" else r[1]):
            if pos[0] in "tb" and _hits((gx, y, gx + gw, y + gh), r):
                y = r[1] - gh - gap if pos[0] == "b" else r[3] + gap  # on s'écarte
        top = y
        for layer, b in items:
            bw = b[2] - b[0]
            x = bx0 + pad if pos[-1] == "l" else bx1 - pad - bw if pos[-1] == "r" else (bx0 + bx1 - bw) // 2
            put(canvas, layer, (x - b[0], y - b[1]))
            y += b[3] - b[1] + gap
        drawn.append((gx, top - gap, gx + gw, y))
        if pos in ("tl", "tr", "bl", "br") and (bx0 == 0 if pos[1] == "l" else bx1 == W) \
                and (by0 == 0 if pos[0] == "t" else by1 == H):
            used[pos] = max(used.get(pos, 0), y - gap if pos[0] == "t" else H - top)
    canvas.info["cadre_occupe"] = used
    return canvas


def needs_clock(s):
    return bool(s.get("show_time") or s.get("show_date"))


_qr_cache = {}


def qr_image(data, px):
    key = (data, px)
    if key not in _qr_cache:
        if len(_qr_cache) >= 4:
            _qr_cache.clear()  # quelques QR seulement : pas d'accumulation en mémoire
        _qr_cache[key] = _make_qr(data, px)
    return _qr_cache[key]


def _make_qr(data, px):
    """QR code d'au plus px pixels de côté, avec des modules de taille entière :
    un agrandissement non entier donne des carrés irréguliers, que les
    téléphones lisent mal. Le côté réel peut donc être un peu plus petit que px."""
    try:
        import qrcode
    except ImportError:
        return None
    q = qrcode.QRCode(border=2, box_size=1)
    q.add_data(data)
    q.make(fit=True)
    img = q.make_image(fill_color="black", back_color="white")
    img = img.get_image() if hasattr(img, "get_image") else getattr(img, "_img", img)
    img = img.convert("RGB")
    n = img.size[0]
    box = max(2, px // n)
    return img.resize((n * box, n * box), Image.NEAREST)


def ap_ssid():
    """Nom du Wi-Fi de configuration si le point d'accès est ouvert, sinon None."""
    if not os.path.exists(cc.AP_FILE):
        return None
    return (cc.read_json(cc.AP_FILE, {}) or {}).get("ssid") or "Cadre-Photo-Setup"


def draw_ap_banner(canvas, ssid):
    """Encart affiché sur les photos quand le cadre a perdu son Wi-Fi :
    QR code du Wi-Fi de configuration + marche à suivre."""
    W, H = canvas.size
    unit = max(12, H // 30)
    pad = unit // 2
    qsize = max(80, int(min(W, H) * 0.22))
    small = font(int(unit * 0.8))
    bold = font(int(unit * 0.95), bold=True)
    lines = [(bold, "Wi-Fi perdu"),
             (small, "1. Scannez ou connectez-vous"),
             (small, "   au Wi-Fi « %s »" % ssid),
             (small, "2. Ouvrez http://10.42.0.1")]
    d = ImageDraw.Draw(canvas)
    tw = max(d.textlength(t, font=f) for f, t in lines)
    lh = int(unit * 1.25)
    qr = qr_image("WIFI:T:nopass;S:%s;;" % ssid.replace(";", "\\;"), qsize)
    qsize = qr.size[0] if qr is not None else qsize
    bw = int(tw) + 2 * pad + ((qsize + pad) if qr is not None else 0)
    bh = max(qsize if qr is not None else 0, lh * len(lines)) + 2 * pad
    panel = Image.new("RGB", (bw, bh), (20, 24, 32))
    canvas.paste(panel, (pad, pad))
    x = pad * 2
    if qr is not None:
        canvas.paste(qr, (x, pad * 2))
        x += qsize + pad
    y = pad * 2 + max(0, (bh - 2 * pad - lh * len(lines)) // 2)
    for f, t in lines:
        d.text((x, y), t, font=f, fill=(255, 255, 255))
        y += lh
    return canvas


_ip_cache = [0, None]


def cached_ip():
    """Adresse IP du cadre, relue au plus une fois par minute (Pi Zero : rester léger)."""
    if time.time() - _ip_cache[0] > 60:
        _ip_cache[:] = [time.time(), cc.local_ip()]
    return _ip_cache[1]


def corner_qr_url(s):
    mode = s.get("qr_mode")
    if mode not in ("standard", "invite"):
        return None
    return cc.qr_url(mode, cached_ip(), cc.invite_token() if mode == "invite" else None)


QR_SIZES = {"s": 0.14, "m": 0.2, "l": 0.28}  # part du petit côté de l'écran


def draw_corner_qr(canvas, s, url):
    """QR code dans un coin de la photo : connexion (standard) ou accès invité.
    Sa taille suit le petit côté de l'écran, donc reste la même quelle que soit
    la rotation, et se règle dans Affichage (petit, moyen, grand)."""
    W, H = canvas.size
    short = min(W, H)
    unit = max(12, short // 30)
    pad = unit // 2
    qsize = max(72, int(short * QR_SIZES.get(s.get("qr_size"), QR_SIZES["m"])))
    qr = qr_image(url, qsize)
    if qr is None:
        return canvas
    qsize = qr.size[0]
    label = "Ajoutez vos photos" if s.get("qr_mode") == "invite" else "Ajouter des photos"
    d = ImageDraw.Draw(canvas)
    fs = int(unit * 0.7)
    f = font(fs)
    while fs > max(9, int(unit * 0.55)) and d.textlength(label, font=f) > qsize:
        fs -= 1  # le texte tient sous le QR, sans devenir illisible
        f = font(fs)
    lh = int(fs * 1.6)
    bw = max(qsize, int(d.textlength(label, font=f))) + 2 * pad
    bh = qsize + lh + 2 * pad
    corner = s.get("qr_corner") or "tr"
    x = pad if corner[1] == "l" else W - pad - bw
    y = pad if corner[0] == "t" else H - pad - bh
    used = canvas.info.get("cadre_occupe", {}).get(corner, 0)  # heure, date, date de la photo
    if used:
        y = used + pad // 2 if corner[0] == "t" else H - used - pad // 2 - bh
    y = max(pad, min(y, H - pad - bh))
    canvas.paste(Image.new("RGB", (bw, bh), (20, 24, 32)), (x, y))
    canvas.paste(qr, (x + (bw - qsize) // 2, y + pad))
    d.text((x + bw // 2, y + pad + qsize + lh // 2), label, font=f, fill=(255, 255, 255), anchor="mm")
    return canvas


def overlay_layer(size, s, caption, boxes, rot):
    """Heure, date, dates des photos et QR code seuls, sur fond transparent, tournés
    pour l'écran physique et rognés : (image RGBA, (x, y)), ou None s'il n'y a rien."""
    layer = to_physical(decorate(Image.new("RGBA", size, (0, 0, 0, 0)), s, caption, boxes), rot)
    bb = layer.getchannel("A").getbbox()
    return (layer.crop(bb), bb[:2]) if bb else None


def decorate(base, s, caption, boxes, keep=False):
    """Photo(s) composée(s) + heure, date, dates des photos, puis QR code ou encart
    Wi-Fi. keep : on dessine sur une copie, pour redessiner l'heure plus tard."""
    frame = draw_overlays(base.copy() if keep else base, s, caption, boxes)
    ssid = ap_ssid()
    if ssid:  # Wi-Fi perdu : on garde les photos mais on indique comment reconnecter
        return draw_ap_banner(frame, ssid)
    url = corner_qr_url(s)
    return draw_corner_qr(frame, s, url) if url else frame


def minute_now():
    return time.strftime("%Y%m%d%H%M")


def network_info():
    host = socket.gethostname()
    ips = []
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=3).stdout
        ips = [ip for ip in out.split() if ":" not in ip]
    except Exception:
        pass
    return host, ips


def compose_welcome(size, s, n_photos=0):
    W, H = size
    im = Image.new("RGB", size, (24, 28, 36))
    d = ImageDraw.Draw(im)
    unit = max(12, H // 24)
    host, ips = network_info()
    ap = os.path.exists(cc.AP_FILE)
    title = font(int(unit * 1.8), bold=True)
    body = font(int(unit * 0.95))
    small = font(int(unit * 0.75))
    d.text((W // 2, int(H * 0.09)), "Cadre photo", font=title, fill=(255, 255, 255), anchor="mm")
    qsize = min(int(H * 0.42), int(W * 0.3))
    lines = []
    qrs = []
    if ap:
        ssid = (cc.read_json(cc.AP_FILE, {}) or {}).get("ssid", "Cadre-Photo-Setup")
        lines = ["Aucun Wi-Fi connu n'a été trouvé.",
                 "1. Connectez votre téléphone au Wi-Fi « %s »" % ssid,
                 "2. Ouvrez http://10.42.0.1 pour choisir le Wi-Fi du cadre"]
        qrs = [(qr_image("WIFI:T:nopass;S:%s;;" % ssid, qsize), "1. Wi-Fi"),
               (qr_image("http://10.42.0.1", qsize), "2. Configuration")]
    elif ips:
        url = "http://%s.local" % host
        lines = ["Pour ajouter des photos, ouvrez depuis le même réseau :",
                 url, "ou http://%s" % ips[0]]
        qrs = [(qr_image("http://%s" % ips[0], qsize), "Scanner pour ouvrir")]
        tok = cc.invite_token()
        if tok:  # accès invité actif : un second QR pour ajouter des photos sans compte
            qrs.append((qr_image(cc.qr_url("invite", ips[0], tok), qsize), "Invité, sans compte"))
    else:
        lines = ["Recherche du réseau…",
                 "Branchez un câble Ethernet ou renseignez le Wi-Fi",
                 "dans le fichier cadre.txt de la carte SD."]
    if n_photos == 0 and not ap:
        lines.insert(0, "La galerie est vide.")
    y = int(H * 0.2)
    for i, l in enumerate(lines):
        f = title if (l.startswith("http://") and i == len(lines) - 2 and ips) else body
        if l.startswith("http://") and f is title:
            f = font(int(unit * 1.3), bold=True)
        d.text((W // 2, y), l, font=f, fill=(230, 230, 230), anchor="mm")
        y += int(unit * 1.6)
    qrs = [q for q in qrs if q[0] is not None]
    if qrs:
        gap = int(W * 0.06)
        total = len(qrs) * qsize + (len(qrs) - 1) * gap
        x = (W - total) // 2
        qy = min(y + unit, H - qsize - int(unit * 3.2))
        for q, label in qrs:
            im.paste(q, (x + (qsize - q.size[0]) // 2, qy + (qsize - q.size[1]) // 2))
            d.text((x + qsize // 2, qy + qsize + int(unit * 0.8)), label, font=small,
                   fill=(200, 200, 200), anchor="mm")
            x += qsize + gap
    d.text((W // 2, H - int(unit * 0.8)), host, font=small, fill=(120, 130, 140), anchor="mm")
    return im


# --------------------------------------------------------------------------
# Liste de lecture
# --------------------------------------------------------------------------
class Playlist:
    def __init__(self):
        self.known = set()
        self.deck = []
        self.history = []
        self.pos = -1  # position dans l'historique (pour "précédente")
        self.sig = None
        self.pairs = {}  # photo de l'historique → photo affichée à côté d'elle

    def scan(self, s):
        albums = cc.list_albums()
        wanted = [a for a in (s.get("albums") or []) if a in albums] or albums
        photos = []
        for a in wanted:
            photos += [(a, f) for f in cc.list_photos(a)]
        current = set(photos)
        sig = (s.get("order"), tuple(wanted))
        if sig != self.sig:  # changement d'ordre ou d'albums : on repart à zéro
            self.sig = sig
            self.known = set()
            self.deck = []
        new = [p for p in photos if p not in self.known]
        self.known = current
        self.deck = [p for p in self.deck if p in current]
        self.history = [p for p in self.history if p in current]
        self.pos = min(self.pos, len(self.history) - 1)
        self.pairs = {k: v for k, v in self.pairs.items() if k in self.history and v in current}
        if new and self.deck is not None:
            if s.get("event_mode") and self.history:
                self.deck = sorted(new, key=self._key(s)) + self.deck
            elif s.get("order", "random") == "random":
                for p in new:
                    self.deck.insert(random.randint(0, len(self.deck)), p)
            else:
                self.deck = sorted(set(self.deck) | set(new), key=self._key(s))
        return len(current)

    @staticmethod
    def _key(s):
        if s.get("order") == "name":
            return lambda p: (p[1].split("_", 1)[-1].lower(), p[0])
        return lambda p: (p[1], p[0])  # nom = AAAAMMJJ-HHMMSS_… → chronologique

    def next(self, s):
        if self.pos < len(self.history) - 1:
            self.pos += 1
            return self.history[self.pos]
        if not self.deck:
            allp = sorted(self.known, key=self._key(s))
            if not allp:
                return None
            if s.get("order", "random") == "random":
                random.shuffle(allp)
                # évite de remontrer tout de suite la dernière photo
                if self.history and len(allp) > 1 and allp[0] == self.history[-1]:
                    allp.append(allp.pop(0))
            self.deck = allp
        p = self.deck.pop(0)
        self.history.append(p)
        self.history = self.history[-200:]
        self.pos = len(self.history) - 1
        return p

    def jump(self, p, s):
        """Affiche tout de suite la photo p (choisie dans l'interface web) ; le diaporama
        reprend ensuite à partir d'elle. "Précédente" ramène à la photo d'avant."""
        self.history = (self.history[:self.pos + 1] + [p])[-200:]
        self.pos = len(self.history) - 1
        if p in self.deck:
            self.deck.remove(p)  # pas de répétition juste après
        if s.get("order", "random") != "random" and p in self.known:
            allp = sorted(self.known, key=self._key(s))
            self.deck = allp[allp.index(p) + 1:]  # ordre chronologique / par nom : on continue après elle
        return p

    def partner(self, p, want, orient=None, window=40):
        """Photo à afficher à côté de p (même orientation `want`), ou None.
        On la prend parmi les prochaines photos prévues (elle ne reviendra donc pas
        seule juste après) ; en revenant en arrière on retrouve la même paire."""
        orient = orient or photo_orientation
        q = self.pairs.get(p)
        if q in self.known and q != p:
            return q
        q = None
        for c in self.deck[:window]:
            if c != p and orient(c) == want:
                q = c
                self.deck.remove(c)
                break
        if q is None:  # fin de cycle : une photo déjà vue, prise au hasard
            recent = set(self.history[-3:])
            pool = [c for c in self.known if c != p and c not in recent]
            for c in random.sample(pool, min(window, len(pool))):
                if orient(c) == want:
                    q = c
                    break
        if q is not None:
            self.pairs[p] = q
        return q

    def prev(self):
        if self.pos > 0:
            self.pos -= 1
            return self.history[self.pos]
        return self.history[self.pos] if self.history else None


# --------------------------------------------------------------------------
# Vidéos (mpv, décodage matériel H.264 ; les vidéos sont préparées à la réception)
# --------------------------------------------------------------------------
# Façons d'afficher la vidéo, essayées dans l'ordre (la première qui marche est gardée) :
# OpenGL ES sur l'écran (mise à l'échelle par le GPU), sinon sortie DRM directe.
MPV_OUTPUTS = [
    ["--vo=gpu", "--gpu-context=drm", "--hwdec=v4l2m2m-copy"],
    ["--vo=drm", "--hwdec=v4l2m2m-copy"],
]
# réglages qui ne demandent pas de quitter la vidéo en cours
LIVE_KEYS = ("video_sound", "video_max", "video_repeat", "transition", "transition_speed")


def hdmi_audio_device():
    """Sortie son HDMI de l'écran (sinon le Pi 3 choisit la prise casque)."""
    forced = os.environ.get("CADRE_AUDIO_DEVICE")
    if forced:
        return forced
    try:
        cards = open("/proc/asound/cards").read()
    except OSError:
        return "auto"
    for line in cards.splitlines():
        m = line.split("[", 1)
        if len(m) == 2 and "hdmi" in line.lower():
            card = m[1].split("]", 1)[0].strip()
            return "alsa/hdmi:CARD=%s,DEV=0" % card
    return "auto"


def drm_screen():
    """(carte DRM, connecteur) de l'écran branché, ex. ("/dev/dri/card1", "HDMI-A-1"), ou
    (None, None). Sur certains Pi, card0 est le GPU sans sortie (v3d) et mpv s'y tromperait."""
    base = os.environ.get("CADRE_DRM_SYS", "/sys/class/drm")
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return None, None
    for n in names:
        if "-" not in n or not n.startswith("card"):
            continue
        try:
            st = open(os.path.join(base, n, "status")).read().strip()
        except OSError:
            continue
        if st == "connected":
            card, conn = n.split("-", 1)
            return "/dev/dri/" + card, conn
    return None, None


MPV_LOG = os.path.join(cc.RUN_DIR, "mpv.log")


class VideoPlayer:
    """Lance mpv en plein écran et le pilote (pause, son) par sa socket de commandes."""

    def __init__(self):
        self.bin = None
        self.checked = None
        self.sock = os.path.join(cc.RUN_DIR, "mpv.sock")
        self.output = None  # indice dans MPV_OUTPUTS qui a marché
        self.proc = None

    def available(self):
        """mpv est-il installé ? Recherché de nouveau tant qu'il manque : sur un cadre mis à
        jour par internet, l'interface web l'installe pendant que l'afficheur tourne."""
        if not self.bin and (self.checked is None or time.monotonic() - self.checked > 20):
            self.checked = time.monotonic()
            self.bin = os.environ.get("CADRE_MPV") or shutil.which("mpv")
        return bool(self.bin)

    def log_tail(self, n=300):
        try:
            with open(MPV_LOG, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 4000))
                lines = [x for x in f.read().decode("utf-8", "replace").splitlines() if x.strip()]
        except OSError:
            return ""
        # les erreurs d'abord : la dernière ligne n'est pas toujours la cause
        bad = [x for x in lines if any(w in x.lower() for w in ("error", "fail", "cannot", "could not", "unable"))]
        return (" / ".join((bad or lines)[-2:]))[-n:]

    def args(self, path, s, rot, out):
        a = [self.bin, "--really-quiet", "--no-terminal", "--fullscreen", "--no-osc", "--osd-level=0",
             "--no-input-default-bindings", "--input-vo-keyboard=no", "--cursor-autohide=always",
             "--loop-file=no", "--keep-open=yes",  # à la fin : arrêt sur la dernière image
             "--input-ipc-server=" + self.sock,
             "--mute=" + ("no" if s.get("video_sound") else "yes"),
             "--audio-device=" + hdmi_audio_device(), "--video-rotate=%d" % (rot % 360),
             "--panscan=" + ("1.0" if s.get("fit") == "cover" else "0.0"),
             "--msg-level=all=warn", "--log-file=" + MPV_LOG]
        card, conn = drm_screen()
        if card:
            a += ["--drm-device=" + card, "--drm-connector=" + conn]
        a += MPV_OUTPUTS[out] + os.environ.get("CADRE_MPV_OPTS", "").split()
        return a + ["--", path]

    def start(self, path, s, rot):
        """Lance la vidéo. Renvoie None si c'est bon, sinon un message d'erreur."""
        try:
            os.unlink(self.sock)
        except OSError:
            pass
        if not self.available():
            return "lecteur vidéo pas encore installé"
        outs = [self.output] if self.output is not None else range(len(MPV_OUTPUTS))
        err = "mpv absent"
        for out in outs:
            for f in (MPV_LOG, self.sock):
                try:
                    os.unlink(f)
                except OSError:
                    pass
            try:
                # sortie d'erreur dans un fichier : un tube jamais lu bloquerait mpv
                self.proc = subprocess.Popen(self.args(path, s, rot, out), stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError as e:
                self.bin = None  # désinstallé ? on le cherchera de nouveau
                return "lecteur vidéo introuvable (%s)" % e
            shown = self.wait_picture()
            if shown:
                if self.output is None:
                    log("vidéo : sortie mpv %s" % " ".join(MPV_OUTPUTS[out]))
                self.output = out
                return None
            err = self.log_tail() or ("mpv s'est arrêté (code %s)" % self.proc.returncode
                                      if self.proc.poll() is not None else "pas d'image à l'écran")
            log("vidéo : sortie %s impossible : %s" % (" ".join(MPV_OUTPUTS[out]), err))
            self.stop()
            if self.output is not None:  # la sortie qui marchait ne marche plus : on réessaiera tout
                self.output = None
        return err

    def wait_picture(self, timeout=8.0):
        """mpv affiche-t-il l'image ? (sans sortie vidéo, il continuerait avec le son seul)"""
        t0 = time.monotonic()
        answered = False
        while time.monotonic() - t0 < timeout:
            if self.proc.poll() is not None:
                return False
            r = self.command("get_property", "vo-configured")
            if r is not None:
                answered = True
                if r.get("data"):
                    return True
            time.sleep(0.2)
        # mpv ne répond pas par sa socket : on se contente de savoir qu'il tourne
        return not answered and self.proc.poll() is None

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def command(self, *cmd):
        """Commande mpv (JSON IPC) ; renvoie la réponse, ou None."""
        try:
            with socket.socket(socket.AF_UNIX) as c:
                c.settimeout(1)
                c.connect(self.sock)
                c.sendall((json.dumps({"command": list(cmd)}) + "\n").encode())
                buf = b""
                while True:
                    chunk = c.recv(4096)
                    if not chunk:
                        return None
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        try:
                            r = json.loads(line)
                        except ValueError:
                            continue
                        if "error" in r:  # (les autres lignes sont des événements)
                            return r
        except (OSError, socket.timeout):
            return None

    def set(self, prop, value):
        return self.command("set_property", prop, value)

    def stop(self):
        p, self.proc = self.proc, None
        if p is None:
            return
        if p.poll() is None:
            p.send_signal(signal.SIGTERM)
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


def video_length(path):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", path], capture_output=True, text=True, timeout=20)
        return float(r.stdout.strip() or 0)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0.0


def video_plays(length, interval, repeat):
    """Nombre de passages d'une vidéo (réglage « Répétition » d'Affichage) : 1, 2 ou 3
    fois, ou « photo » : en boucle jusqu'à la durée d'une photo (en finissant son tour)."""
    if repeat == "photo":
        return max(1, math.ceil(interval / length)) if length > 0 else 1
    try:
        return max(1, min(10, int(repeat)))
    except (TypeError, ValueError):
        return 1


def video_play_time(length, interval, repeat="1"):
    """Temps passé sur une vidéo : sa propre durée, autant de fois que réglé."""
    if length <= 0:
        return float(interval)  # durée inconnue : comme une photo
    return length * video_plays(length, interval, repeat)


def only_live_changes(old, new):
    """Seuls des réglages applicables pendant la vidéo (le son…) ont changé ?"""
    keys = set(old) | set(new)
    return all(old.get(k) == new.get(k) for k in keys if k not in LIVE_KEYS)


def play_video(backend, player, path, s, rot, st):
    """Joue une vidéo jusqu'à sa fin (ou une commande). st : état partagé avec main()
    (paused, settings_mtime, s, write_current). Renvoie (raison, donnée) :
    "end", "next", "prev", ("show", photo), "settings", "sleep", "reload", "quit", ("error", msg)."""
    interval = max(5, min(86400, int(s.get("interval", 15) or 15)))
    length = video_length(path)
    plays = video_plays(length, interval, s.get("video_repeat"))
    target = video_play_time(length, interval, s.get("video_repeat"))
    kind, dur = transition_for(s)  # écran noir avant et après la vidéo
    backend.present(Scene(Image.new("RGB", backend.size), rot=rot), kind, dur)
    backend.release()
    try:
        err = player.start(path, s, rot)
        if err:
            return "error", err
        if st["paused"]:
            player.set("pause", False)
        played, last, done = 0.0, time.monotonic(), 0
        while True:
            heartbeat()
            now = time.monotonic()
            if not st["paused"]:
                played += now - last
            last = now
            if not player.running():
                rc = player.proc.returncode if player.proc else None
                if rc == 0 and played > 1:
                    return "end", None
                return "error", player.log_tail() or "la vidéo s'est arrêtée (code %s)" % rc
            # fin de la vidéo (mpv arrêté sur la dernière image) : encore un tour, ou la suite
            eof = player.command("get_property", "eof-reached")
            if eof is not None and eof.get("data") is True and not st["paused"]:
                done += 1
                if done >= plays:
                    return "end", None
                player.command("seek", 0, "absolute")
                player.set("pause", False)
            # sans réponse de mpv : d'après l'horloge (avec une marge pour son démarrage)
            if not st["paused"] and played >= target + (2 if eof is not None else 0):
                return "end", None
            if backend.poll_quit():
                return "quit", None
            cmd = read_cmd()
            if cmd in ("next", "prev"):
                return cmd, None
            if cmd and cmd.startswith("show:"):
                req = parse_show(cmd)
                if req:
                    return "show", req
            if cmd in ("pause", "resume", "toggle"):
                st["paused"] = (cmd == "pause") or (cmd == "toggle" and not st["paused"])
                player.set("pause", st["paused"])
                st["write_current"]()
            if cmd == "reload" and not os.path.exists(path):
                return "reload", None  # vidéo supprimée ou masquée
            try:
                m = os.path.getmtime(cc.SETTINGS_FILE)
            except OSError:
                m = None
            if m != st["settings_mtime"]:
                new = cc.load_settings()
                if not only_live_changes(st["s"], new):
                    return "settings", None
                st["settings_mtime"], st["s"] = m, new
                player.set("mute", not new.get("video_sound"))
            if should_sleep(st["s"], st.get("wake_until", 0)):
                return "sleep", None
            time.sleep(0.2)
    finally:
        player.stop()
        backend.reacquire()


# --------------------------------------------------------------------------
def in_schedule(s, now=None):
    if not s.get("schedule_enabled"):
        return True
    now = now or datetime.datetime.now()
    try:
        on = datetime.time(*map(int, s["schedule_on"].split(":")))
        off = datetime.time(*map(int, s["schedule_off"].split(":")))
    except Exception:
        return True
    t = now.time()
    if on <= off:
        return on <= t < off
    return t >= on or t < off  # plage qui passe minuit


_clock_cache = [0, False]


def clock_ok():
    """cc.clock_trusted(), revérifié au plus toutes les 30 s."""
    if time.time() - _clock_cache[0] > 30 or _clock_cache[0] > time.time():
        _clock_cache[:] = [time.time(), cc.clock_trusted()]
    return _clock_cache[1]


def should_sleep(s, wake_until=0):
    """Écran éteint par le planning ? Jamais si l'heure n'est pas sûre (sans internet,
    le cadre peut se croire en pleine nuit et rester noir), ni pendant un réveil manuel."""
    if in_schedule(s) or time.monotonic() < wake_until:
        return False
    return clock_ok()


_alive = [0]


def heartbeat():
    """Signe de vie pour l'interface web (l'afficheur tourne et lit les commandes)."""
    if time.time() - _alive[0] >= 5 or _alive[0] > time.time():
        _alive[0] = time.time()
        try:
            with open(cc.ALIVE_FILE, "w") as f:
                f.write("%d\n" % os.getpid())
        except OSError:
            pass


WAKE_CMDS = ("next", "prev", "toggle", "resume")
MANUAL_WAKE = 30 * 60  # un bouton touché pendant la veille rallume l'écran 30 min


def parse_show(cmd):
    """"show:["album", "photo"]" → (album, photo) si la photo existe, sinon None."""
    try:
        album, name = json.loads(cmd[5:])
        album, name = cc.safe_name(album), cc.safe_name(name, 200)
    except (ValueError, TypeError):
        return None
    if album and name and os.path.isfile(os.path.join(cc.PHOTOS_DIR, album, name)):
        return (album, name)
    return None


def read_cmd():
    try:
        with open(cc.CMD_FILE) as f:
            cmd = f.read().strip()
        os.unlink(cc.CMD_FILE)
        return cmd
    except OSError:
        return None


def logical_size(phys, rot):
    return (phys[1], phys[0]) if rot in (90, 270) else phys


def to_physical(im, rot):
    if rot == 90:
        return im.transpose(Image.ROTATE_270)  # cadre tourné d'un quart de tour à droite
    if rot == 180:
        return im.transpose(Image.ROTATE_180)
    if rot == 270:
        return im.transpose(Image.ROTATE_90)
    return im


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default=os.environ.get("CADRE_AFFICHAGE", "auto"))
    ap.add_argument("--test-output", help="dossier de sortie (tests)")
    ap.add_argument("--test-size", default="1920x1080")
    ap.add_argument("--max-frames", type=int, default=0)
    args = ap.parse_args()

    cc.ensure_dirs()
    if args.test_output:
        backend = FileBackend(args.test_output, tuple(map(int, args.test_size.split("x"))))
    else:
        try:
            backend = open_backend(args.backend)
        except Exception as e:
            # écran débranché ou éteint au démarrage… : l'interface web l'indique,
            # et systemd relance l'afficheur (on attend un peu pour ne pas boucler vite)
            log(str(e))
            try:
                cc.write_json(cc.DISPLAY_ERROR_FILE, {"error": str(e)[:300], "at": time.time()})
            except OSError:
                pass
            time.sleep(10)
            raise
    try:
        os.unlink(cc.DISPLAY_ERROR_FILE)
    except OSError:
        pass
    phys = backend.size
    try:
        cc.write_json(cc.SCREEN_FILE, {"width": phys[0], "height": phys[1], "backend": backend.name})
    except OSError:
        pass

    pl = Playlist()
    prev_frame = None
    paused = False
    blanked = False
    frames = 0
    last_scan = 0
    n = 0
    settings_mtime = None
    s = cc.load_settings()
    current = current2 = None  # photo(s) affichée(s)
    show_next = "next"
    requested = None  # photo demandée depuis l'interface web
    wake_until = 0  # réveil manuel pendant la veille du planning
    player = VideoPlayer()
    bad_videos = {}  # vidéo → heure de l'échec (pas de nouvel essai avant 10 min)

    while True:
        heartbeat()
        # réglages relus à chaud
        try:
            m = os.path.getmtime(cc.SETTINGS_FILE)
        except OSError:
            m = None
        if m != settings_mtime:
            settings_mtime = m
            s = cc.load_settings()
            last_scan = 0
        if time.time() - last_scan > 5:
            n = pl.scan(s)
            last_scan = time.time()

        if should_sleep(s, wake_until):
            if not blanked:
                backend.present(Scene(Image.new("RGB", phys)))
                backend.blank(True)
                blanked = True
                prev_frame = None
                log("mise en veille (planning, il est %s)" % time.strftime("%H:%M"))
                try:
                    cc.write_json(cc.CURRENT_FILE, {
                        "sleeping": True, "wake_at": s.get("schedule_on"),
                        "clock": time.strftime("%H:%M"), "since": time.time(), "count": n})
                except OSError:
                    pass
            # les boutons de l'interface restent actifs : ils rallument l'écran
            cmd = read_cmd()
            if cmd in WAKE_CMDS or (cmd and cmd.startswith("show:")):
                wake_until = time.monotonic() + MANUAL_WAKE
                if cmd.startswith("show:"):
                    requested = parse_show(cmd)
                elif cmd == "prev":
                    show_next = "prev"
                log("réveil manuel pendant la veille (%s)" % cmd)
                continue
            if cmd == "reload":
                last_scan = 0
            time.sleep(1)
            continue
        if blanked:
            backend.blank(False)
            blanked = False
            log("réveil (planning)")

        if _gles_install["state"] == "done":
            log("bibliothèques du GPU installées : l'afficheur redémarre sur le GPU")
            os.execv(sys.executable, [sys.executable] + sys.argv)
        rot = int(s.get("rotation", 0) or 0)
        size = logical_size(phys, rot)
        want = pair_orientation(s, size)  # photos affichées par deux (option)
        frame = live = vid = overlay = None
        motion = bool(backend.animates and s.get("motion"))
        if n == 0 and not requested:
            current = current2 = None
            frame = compose_welcome(size, s, 0)
        else:
            for _ in range(min(max(n, 1), 20)):  # on saute les photos illisibles
                if requested:
                    p, requested = pl.jump(requested, s), None
                else:
                    p = pl.prev() if show_next == "prev" else pl.next(s)
                if p is None:
                    break
                path = os.path.join(cc.PHOTOS_DIR, p[0], p[1])
                try:
                    if cc.is_video(p[1]):
                        if not player.available():
                            raise RuntimeError("lecteur vidéo pas encore installé")
                        if time.time() - bad_videos.get(path, -1e9) < 600:
                            raise RuntimeError("vidéo illisible")
                        current, current2, vid = p, None, path
                        break
                    q = pl.partner(p, want) if want and photo_orientation(p) == want else None
                    if q:
                        try:
                            base = compose_pair([path, os.path.join(cc.PHOTOS_DIR, *q)], size, s)
                            deco = ([cc.caption_from_name(p[1], s.get("photo_format")),
                                     cc.caption_from_name(q[1], s.get("photo_format"))],
                                    pair_boxes(size))
                        except Exception as e:  # la 2e photo est illisible : la 1re seule
                            log("paire impossible avec %s : %s" % (q[1], e))
                            pl.pairs.pop(p, None)
                            q = None
                    if not q:
                        base = compose_photo(path, size, s)
                        deco = (cc.caption_from_name(p[1], s.get("photo_format")), None)
                    live = (base, deco) if needs_clock(s) else None  # heure/date tenues à jour
                    if motion:  # zoom lent : la photo bouge, l'heure et le QR code non
                        frame, overlay = base, overlay_layer(size, s, *deco, rot)
                    else:
                        frame = decorate(base, s, *deco, keep=bool(live))
                    current, current2 = p, q
                    break
                except Exception as e:
                    log("photo ignorée %s : %s" % (path, e))
                    bad = cc.read_json(os.path.join(cc.RUN_DIR, "errors.json"), {}) or {}
                    bad["%s/%s" % p] = str(e)[:200]
                    try:
                        cc.write_json(os.path.join(cc.RUN_DIR, "errors.json"), bad)
                    except OSError:
                        pass
                    show_next = "next"
            if frame is None and vid is None:
                frame = compose_welcome(size, s, 0)
        show_next = "next"
        if vid:
            st = {"paused": paused, "settings_mtime": settings_mtime, "s": s, "wake_until": wake_until}

            def write_current():
                try:
                    cc.write_json(cc.CURRENT_FILE, {
                        "album": current[0], "photo": current[1], "album2": None, "photo2": None,
                        "video": True, "paused": st["paused"], "since": time.time(), "count": n,
                        "interval": s.get("interval")})
                except OSError:
                    pass
            st["write_current"] = write_current
            write_current()
            why, data = play_video(backend, player, vid, s, rot, st)
            paused, settings_mtime, s = st["paused"], st["settings_mtime"], st["s"]
            prev_frame = True  # l'écran est noir après la vidéo : la photo suivante arrive en transition
            if why == "quit":
                return
            if why == "error":
                log("vidéo ignorée %s : %s" % (vid, data))
                bad_videos[vid] = time.time()
                bad = cc.read_json(os.path.join(cc.RUN_DIR, "errors.json"), {}) or {}
                bad["%s/%s" % current] = ("vidéo : %s" % data)[:200]
                try:
                    cc.write_json(os.path.join(cc.RUN_DIR, "errors.json"), bad)
                except OSError:
                    pass
                time.sleep(1)
            elif why == "prev":
                show_next = "prev"
            elif why == "show":
                requested = data
            frames += 1
            if args.max_frames and frames >= args.max_frames:
                return
            continue
        frame = to_physical(frame, rot)
        interval = max(5, min(86400, int(s.get("interval", 15) or 15)))
        if n == 0:
            interval = 10  # écran d'accueil : on revérifie souvent (nouvelles photos, IP)
        kind, dur = transition_for(s) if prev_frame else ("none", 0.0)
        backend.present(Scene(frame, overlay, make_motion(interval, dur) if motion and current else None, rot),
                        kind, dur)
        prev_frame = True  # une image est à l'écran
        shown_at = minute_now()
        try:
            cc.write_json(cc.CURRENT_FILE, {
                "album": current[0] if current else None,
                "photo": current[1] if current else None,
                "album2": current2[0] if current2 else None,
                "photo2": current2[1] if current2 else None,
                "paused": paused, "since": time.time(), "count": n,
                "interval": s.get("interval"),
            })
        except OSError:
            pass
        frames += 1
        if args.max_frames and frames >= args.max_frames:
            return

        # attente, en surveillant les commandes et les nouveautés
        t_end = time.monotonic() + interval
        ap_was = os.path.exists(cc.AP_FILE)
        while True:
            heartbeat()
            if backend.poll_quit():
                return
            cmd = read_cmd()
            if cmd == "next":
                break
            if cmd == "prev":
                show_next = "prev"
                break
            if cmd and cmd.startswith("show:"):
                requested = parse_show(cmd)
                if requested:
                    break
            if cmd in ("pause", "resume", "toggle"):
                was = paused
                paused = (cmd == "pause") or (cmd == "toggle" and not paused)
                if was and not paused:
                    # reprise : la photo reste affichée une durée complète (le temps passé
                    # en pause, ou depuis un changement forcé pendant la pause, ne compte pas)
                    t_end = time.monotonic() + interval
                if current:
                    cc.write_json(cc.CURRENT_FILE, {
                        "album": current[0], "photo": current[1],
                        "album2": current2[0] if current2 else None,
                        "photo2": current2[1] if current2 else None, "paused": paused,
                        "since": time.time(), "count": n, "interval": s.get("interval")})
            if cmd == "reload":
                last_scan = 0
                if any(c and not os.path.exists(os.path.join(cc.PHOTOS_DIR, *c))
                       for c in (current, current2)):
                    break  # une photo affichée a été supprimée / masquée
                if n == 0:
                    break
            if os.path.exists(cc.SETTINGS_FILE) and os.path.getmtime(cc.SETTINGS_FILE) != settings_mtime:
                new = cc.load_settings()
                if not only_live_changes(s, new):
                    break  # réglage modifié : effet immédiat
                settings_mtime, s = os.path.getmtime(cc.SETTINGS_FILE), new  # son des vidéos : rien à redessiner
            if n == 0 and time.time() - last_scan > 5:
                last_scan = time.time()
                n = pl.scan(s)
                if n > 0:
                    break
            if not paused and time.monotonic() >= t_end:
                break
            if should_sleep(s, wake_until):
                break
            if os.path.exists(cc.AP_FILE) != ap_was:
                break  # Wi-Fi perdu ou retrouvé : on met l'écran à jour tout de suite
            if live and minute_now() != shown_at:
                # nouvelle minute : on redessine seulement l'heure et la date sur la même photo
                shown_at = minute_now()
                if motion:
                    backend.update_overlay(overlay_layer(size, s, *live[1], rot))
                else:
                    backend.present(Scene(to_physical(decorate(live[0], s, *live[1], keep=True), rot), rot=rot))
            backend.idle(0.25)  # (le zoom lent continue pendant l'attente)


if __name__ == "__main__":
    main()
