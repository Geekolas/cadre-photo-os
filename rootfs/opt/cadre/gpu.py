"""Affichage par le GPU du Raspberry Pi (OpenGL ES), sans serveur graphique.

SDL2 est appelée directement (ctypes) : sa sortie KMS/DRM ouvre l'écran, son
moteur de rendu « opengles2 » dessine avec le GPU (VideoCore IV des Pi 3 et
Zero 2 W, V3D des Pi 4 et 5). Le processeur n'envoie chaque photo qu'une fois au
GPU ; fondus, glissements et zoom lent sont ensuite calculés par le GPU,
image par image, calés sur le rafraîchissement de l'écran (pas de déchirure).

Avant, le fondu était calculé par le processeur, image par image, en 1920×1080 :
3 à 6 images par seconde sur un Pi 3, d'où les saccades.

Coordonnées : les rectangles sont donnés dans l'écran « logique » (tel que
le voit la personne, après la rotation choisie dans Affichage) et convertis ici
dans l'écran physique, car les images envoyées sont déjà tournées.
"""
import ctypes
import ctypes.util
import os
import queue
import threading
import time

SDL_INIT_VIDEO = 0x20
SDL_WINDOW_FULLSCREEN_DESKTOP = 0x1001
SDL_WINDOW_SHOWN = 0x4
SDL_WINDOWPOS_UNDEFINED = 0x1FFF0000
SDL_RENDERER_ACCELERATED = 0x2
SDL_RENDERER_PRESENTVSYNC = 0x4
SDL_TEXTUREACCESS_STATIC = 0
SDL_BLENDMODE_NONE = 0
SDL_BLENDMODE_BLEND = 1
SDL_QUIT = 0x100
# octets R, G, B, X en mémoire (petit-boutiste) : format natif du rendu GLES2
SDL_PIXELFORMAT_XBGR8888 = 0x16561804
# octets R, G, B, A
SDL_PIXELFORMAT_ABGR8888 = 0x16762004


class SDL_Rect(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("w", ctypes.c_int), ("h", ctypes.c_int)]


class SDL_FRect(ctypes.Structure):
    _fields_ = [("x", ctypes.c_float), ("y", ctypes.c_float), ("w", ctypes.c_float), ("h", ctypes.c_float)]


class SDL_DisplayMode(ctypes.Structure):
    _fields_ = [("format", ctypes.c_uint32), ("w", ctypes.c_int), ("h", ctypes.c_int),
                ("refresh_rate", ctypes.c_int), ("driverdata", ctypes.c_void_p)]


class SDL_RendererInfo(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("flags", ctypes.c_uint32),
                ("num_texture_formats", ctypes.c_uint32), ("texture_formats", ctypes.c_uint32 * 16),
                ("max_texture_width", ctypes.c_int), ("max_texture_height", ctypes.c_int)]


_P = ctypes.c_void_p
_SIGS = {
    "SDL_SetHint": (ctypes.c_int, [ctypes.c_char_p, ctypes.c_char_p]),
    "SDL_InitSubSystem": (ctypes.c_int, [ctypes.c_uint32]),
    "SDL_QuitSubSystem": (None, [ctypes.c_uint32]),
    "SDL_GetError": (ctypes.c_char_p, []),
    "SDL_GetCurrentVideoDriver": (ctypes.c_char_p, []),
    "SDL_GetDesktopDisplayMode": (ctypes.c_int, [ctypes.c_int, ctypes.POINTER(SDL_DisplayMode)]),
    "SDL_CreateWindow": (_P, [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                              ctypes.c_uint32]),
    "SDL_DestroyWindow": (None, [_P]),
    "SDL_ShowCursor": (ctypes.c_int, [ctypes.c_int]),
    "SDL_CreateRenderer": (_P, [_P, ctypes.c_int, ctypes.c_uint32]),
    "SDL_DestroyRenderer": (None, [_P]),
    "SDL_GetRendererInfo": (ctypes.c_int, [_P, ctypes.POINTER(SDL_RendererInfo)]),
    "SDL_GetRendererOutputSize": (ctypes.c_int, [_P, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]),
    "SDL_CreateTexture": (_P, [_P, ctypes.c_uint32, ctypes.c_int, ctypes.c_int, ctypes.c_int]),
    "SDL_DestroyTexture": (None, [_P]),
    "SDL_UpdateTexture": (ctypes.c_int, [_P, _P, ctypes.c_char_p, ctypes.c_int]),
    "SDL_SetTextureBlendMode": (ctypes.c_int, [_P, ctypes.c_int]),
    "SDL_SetTextureAlphaMod": (ctypes.c_int, [_P, ctypes.c_uint8]),
    "SDL_SetRenderDrawColor": (ctypes.c_int, [_P, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8]),
    "SDL_RenderClear": (ctypes.c_int, [_P]),
    "SDL_RenderCopyF": (ctypes.c_int, [_P, _P, _P, ctypes.POINTER(SDL_FRect)]),
    "SDL_RenderPresent": (None, [_P]),
    "SDL_RenderReadPixels": (ctypes.c_int, [_P, _P, ctypes.c_uint32, _P, ctypes.c_int]),
    "SDL_PollEvent": (ctypes.c_int, [_P]),
}
_OPTIONAL = {"SDL_SetTextureScaleMode": (ctypes.c_int, [_P, ctypes.c_int])}

_lib = None


def sdl():
    """La bibliothèque SDL2 (chargée une fois)."""
    global _lib
    if _lib is None:
        name = ctypes.util.find_library("SDL2-2.0") or "libSDL2-2.0.so.0"
        lib = ctypes.CDLL(name)
        for fn, (res, args) in list(_SIGS.items()) + list(_OPTIONAL.items()):
            try:
                f = getattr(lib, fn)
            except AttributeError:
                if fn in _OPTIONAL:
                    continue
                raise RuntimeError("SDL2 trop ancienne (%s manquant)" % fn)
            f.restype, f.argtypes = res, args
        _lib = lib
    return _lib


def _err():
    e = sdl().SDL_GetError()
    return e.decode("utf-8", "replace") if e else "erreur SDL"


def gles_missing():
    """Bibliothèques OpenGL ES/EGL absentes (images d'avant cette version) ?"""
    return [n for n in ("EGL", "GLESv2") if not ctypes.util.find_library(n)]


# --------------------------------------------------------------------------
# Courbes et rectangles (calculs sans SDL, testés à part)
# --------------------------------------------------------------------------
def ease(t):
    """Accélère puis ralentit (0 → 1)."""
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def to_phys_rect(r, lsize, rot):
    """Rectangle (x, y, l, h) de l'écran logique → écran physique (voir
    slideshow.to_physical : 90 = image tournée d'un quart de tour à droite)."""
    x, y, w, h = r
    LW, LH = lsize
    if rot == 90:
        return (LH - y - h, x, h, w)
    if rot == 180:
        return (LW - x - w, LH - y - h, w, h)
    if rot == 270:
        return (y, LW - x - w, h, w)
    return (x, y, w, h)


def motion_rect(m, t, lsize):
    """Zoom lent : rectangle logique où dessiner la photo à l'instant t.
    m = {"t0", "dur", "z0", "z1", "f0", "f1"} : le zoom va de z0 à z1 (≥ 1) et le
    centre glisse de f0 à f1, chaque point (fx, fy) allant de -1 à 1 = jusqu'au
    bord que le zoom permet d'atteindre. La photo couvre donc toujours l'écran."""
    W, H = lsize
    k = (t - m["t0"]) / m["dur"] if m["dur"] > 0 else 1.0
    k = min(1.0, max(0.0, k))
    z = max(1.0, m["z0"] + (m["z1"] - m["z0"]) * k)
    fx = m["f0"][0] + (m["f1"][0] - m["f0"][0]) * k
    fy = m["f0"][1] + (m["f1"][1] - m["f0"][1]) * k
    w, h = W * z, H * z
    return ((W - w) / 2 * (1 + fx), (H - h) / 2 * (1 + fy), w, h)


def transition_rects(kind, k, lsize):
    """Où dessiner l'ancienne et la nouvelle image (rectangles logiques, opacités
    0-255) à l'avancement k (0 → 1) d'une transition. Ordre : ancienne, nouvelle."""
    W, H = lsize
    full = (0.0, 0.0, float(W), float(H))
    e = ease(k)
    if kind == "slide":  # la nouvelle pousse l'ancienne vers la gauche
        x = -W * e
        return [(1.0, (x, 0.0, float(W), float(H)), 255), (1.0, (x + W, 0.0, float(W), float(H)), 255)]
    if kind == "black":  # fondu au noir puis retour
        if k < 0.5:
            return [(1.0, full, int(255 * (1 - ease(k * 2)))), None]
        return [None, (1.0, full, int(255 * ease(k * 2 - 1)))]
    # fondu enchaîné
    return [(1.0, full, 255), (1.0, full, int(255 * e))]


# --------------------------------------------------------------------------
class Scene:
    """Ce qui est à l'écran : l'image (déjà tournée pour l'écran physique) et,
    pour le zoom lent, le calque de l'heure, de la date et du QR code à part
    (il ne bouge pas, lui). overlay = (image RGBA, (x, y) physiques)."""

    def __init__(self, base, overlay=None, motion=None, rot=0, lsize=None):
        self.base, self.overlay, self.motion, self.rot = base, overlay, motion, rot
        self.lsize = lsize or ((base.size[1], base.size[0]) if rot in (90, 270) else base.size)

    def flat(self):
        """L'image complète (sorties sans GPU)."""
        if self.overlay is None:
            return self.base
        im = self.base.convert("RGBA")
        im.alpha_composite(self.overlay[0], self.overlay[1])
        return im.convert("RGB")


def pixels(im, alpha=False):
    """Octets d'une image prêts pour le GPU (préparés hors du fil de dessin)."""
    im = im.convert("RGBA") if alpha else im.convert("RGB")
    return im.tobytes("raw", "RGBA" if alpha else "RGBX"), im.size, alpha


class Layer:
    """Une image envoyée au GPU (texture), avec sa taille. px = pixels(image)."""

    def __init__(self, ren, px):
        L = sdl()
        data, self.size, alpha = px
        fmt = SDL_PIXELFORMAT_ABGR8888 if alpha else SDL_PIXELFORMAT_XBGR8888
        self.tex = L.SDL_CreateTexture(ren, fmt, SDL_TEXTUREACCESS_STATIC, self.size[0], self.size[1])
        if not self.tex:
            raise RuntimeError("texture impossible : " + _err())
        if L.SDL_UpdateTexture(self.tex, None, data, self.size[0] * 4) != 0:
            self.free()
            raise RuntimeError("envoi au GPU impossible : " + _err())
        if hasattr(L, "SDL_SetTextureScaleMode"):
            L.SDL_SetTextureScaleMode(self.tex, 1)  # lissage (bilinéaire)
        L.SDL_SetTextureBlendMode(self.tex, SDL_BLENDMODE_BLEND)

    def free(self):
        if self.tex:
            sdl().SDL_DestroyTexture(self.tex)
            self.tex = None


class GPUBackend:
    """Sortie d'affichage par le GPU (SDL2 + OpenGL ES, en KMS/DRM).

    Tout le dessin se fait dans un fil (thread) à part, qui garde l'écran : le
    zoom lent continue pendant que le diaporama prépare la photo suivante
    (décodage, mise à l'échelle). Les méthodes publiques lui passent la main et
    attendent qu'il ait fini."""
    name = "gpu"
    animates = True  # transitions et zoom lent calculés par le GPU

    def __init__(self, windowed=False, allow_software=False, size=(1280, 720)):
        self.windowed = windowed
        self.wsize = size
        self.allow_software = allow_software
        self.win = self.ren = None
        self.cur = None  # scène affichée : {"base", "over", "motion", "rot", "lsize"}
        self._quit = False
        self._jobs = queue.Queue()
        threading.Thread(target=self._loop, name="cadre-gpu", daemon=True).start()
        self.run(self._open)

    # ---- fil de dessin
    def run(self, fn, *args):
        """Exécute fn dans le fil de dessin et renvoie son résultat."""
        done = threading.Event()
        box = {}
        self._jobs.put((fn, args, done, box))
        done.wait()
        if "err" in box:
            raise box["err"]
        return box.get("res")

    def _moving(self):
        m = self.ren and self.cur and self.cur.get("motion")
        return bool(m) and time.monotonic() < m["t0"] + m["dur"] + 0.1

    def _loop(self):
        while True:
            try:
                job = self._jobs.get(timeout=0 if self._moving() else 0.25)
            except queue.Empty:
                job = None
            if job:
                fn, args, done, box = job
                try:
                    box["res"] = fn(*args)
                except BaseException as e:  # rendu à l'appelant
                    box["err"] = e
                done.set()
            elif self._moving():
                try:
                    self._frame([(self.cur, (1.0, None, 255))], time.monotonic())  # attend le balayage
                except Exception:
                    time.sleep(0.1)
            if self.ren:
                self._events()

    # ---- ouverture / fermeture de l'écran
    def _open(self):
        L = sdl()
        if not self.windowed:
            os.environ.setdefault("SDL_VIDEODRIVER", "kmsdrm")
        L.SDL_SetHint(b"SDL_RENDER_DRIVER", os.environ.get("CADRE_GPU_RENDU", "opengles2").encode())
        L.SDL_SetHint(b"SDL_RENDER_SCALE_QUALITY", b"1")
        L.SDL_SetHint(b"SDL_RENDER_VSYNC", b"1")
        L.SDL_SetHint(b"SDL_VIDEO_DOUBLE_BUFFER", b"1")
        L.SDL_SetHint(b"SDL_NO_SIGNAL_HANDLERS", b"1")
        if L.SDL_InitSubSystem(SDL_INIT_VIDEO) != 0:
            raise RuntimeError("SDL : " + _err())
        try:
            mode = SDL_DisplayMode()
            if self.windowed:
                (w, h), flags = self.wsize, SDL_WINDOW_SHOWN
            else:
                if L.SDL_GetDesktopDisplayMode(0, ctypes.byref(mode)) != 0:
                    raise RuntimeError("pas d'écran : " + _err())
                w, h, flags = mode.w, mode.h, SDL_WINDOW_FULLSCREEN_DESKTOP | SDL_WINDOW_SHOWN
            self.win = L.SDL_CreateWindow(b"Cadre", SDL_WINDOWPOS_UNDEFINED, SDL_WINDOWPOS_UNDEFINED, w, h, flags)
            if not self.win:
                raise RuntimeError("écran : " + _err())
            L.SDL_ShowCursor(0)
            self.ren = L.SDL_CreateRenderer(self.win, -1, SDL_RENDERER_ACCELERATED | SDL_RENDERER_PRESENTVSYNC) \
                or (self.allow_software and L.SDL_CreateRenderer(self.win, -1, 0))
            if not self.ren:
                raise RuntimeError("rendu GPU : " + _err())
            info = SDL_RendererInfo()
            L.SDL_GetRendererInfo(self.ren, ctypes.byref(info))
            self.renderer = (info.name or b"?").decode()
            if self.renderer == "software" and not self.allow_software:
                raise RuntimeError("pas de GPU (rendu logiciel)")
            ow, oh = ctypes.c_int(), ctypes.c_int()
            L.SDL_GetRendererOutputSize(self.ren, ctypes.byref(ow), ctypes.byref(oh))
            self.size = (ow.value, oh.value)
            mx = (info.max_texture_width, info.max_texture_height)
            if mx[0] and (self.size[0] > mx[0] or self.size[1] > mx[1]):
                raise RuntimeError("écran %dx%d trop grand pour le GPU (max %dx%d)" % (self.size + mx))
            self.vdriver = (L.SDL_GetCurrentVideoDriver() or b"?").decode()
        except Exception:
            self._close()
            raise
        self._clear()
        L.SDL_RenderPresent(self.ren)

    def _close(self):
        L = sdl()
        self._free(self.cur)
        self.cur = None
        if self.ren:
            L.SDL_DestroyRenderer(self.ren)
            self.ren = None
        if self.win:
            L.SDL_DestroyWindow(self.win)
            self.win = None
        L.SDL_QuitSubSystem(SDL_INIT_VIDEO)

    @staticmethod
    def _free(sc):
        if sc:
            sc["base"].free()
            if sc.get("over"):
                sc["over"][0].free()

    # ---- dessin
    def _clear(self):
        L = sdl()
        L.SDL_SetRenderDrawColor(self.ren, 0, 0, 0, 255)
        L.SDL_RenderClear(self.ren)

    def _draw(self, sc, now, rect=None, alpha=255):
        """Dessine une scène : photo (zoom lent éventuel) puis heure, date, QR…"""
        if sc is None or alpha <= 0:
            return
        L = sdl()
        lsize = sc["lsize"]
        r = rect or (0.0, 0.0, float(lsize[0]), float(lsize[1]))
        if sc.get("motion"):
            mx, my, mw, mh = motion_rect(sc["motion"], now, lsize)
            sx, sy = r[2] / lsize[0], r[3] / lsize[1]
            r = (r[0] + mx * sx, r[1] + my * sy, mw * sx, mh * sy)
        self._blit(sc["base"], r, sc["rot"], lsize, alpha)
        if sc.get("over"):
            lay, (ox, oy) = sc["over"]
            # le calque est déjà tourné : sa position est physique, on la ramène
            # dans le rectangle logique de la scène (glissement)
            px, py, pw, ph = to_phys_rect(rect or (0.0, 0.0, float(lsize[0]), float(lsize[1])), lsize, sc["rot"])
            d = SDL_FRect(px + ox, py + oy, lay.size[0], lay.size[1])
            L.SDL_SetTextureAlphaMod(lay.tex, alpha)
            L.SDL_RenderCopyF(self.ren, lay.tex, None, ctypes.byref(d))

    def _blit(self, lay, r, rot, lsize, alpha):
        L = sdl()
        x, y, w, h = to_phys_rect(r, lsize, rot)
        L.SDL_SetTextureAlphaMod(lay.tex, alpha)
        L.SDL_RenderCopyF(self.ren, lay.tex, None, ctypes.byref(SDL_FRect(x, y, w, h)))

    def _frame(self, items, now):
        self._clear()
        for sc, it in items:
            if it is not None:
                self._draw(sc, now, it[1], it[2])
        sdl().SDL_RenderPresent(self.ren)

    @staticmethod
    def _prep(scene):
        """Scène → octets à envoyer (dans le fil de l'appelant : le zoom continue)."""
        over = scene.overlay
        return {"base": pixels(scene.base), "over": (pixels(over[0], True), over[1]) if over else None,
                "motion": scene.motion, "rot": scene.rot, "lsize": scene.lsize}

    def _make(self, p):
        """Octets préparés → textures (dans le fil de dessin)."""
        base = Layer(self.ren, p["base"])
        over = None
        if p["over"] is not None:
            try:
                over = (Layer(self.ren, p["over"][0]), p["over"][1])
            except Exception:
                base.free()
                raise
        return dict(p, base=base, over=over)

    def _present(self, new, kind, duration):
        old = self.cur
        if kind in ("fade", "slide", "black") and duration > 0:  # (sans ancienne image : depuis le noir)
            t0 = time.monotonic()
            while True:
                now = time.monotonic()
                k = (now - t0) / duration
                if k >= 1:
                    break
                a, b = transition_rects(kind, k, new["lsize"])
                self._frame([(old, a), (new, b)], now)
                self._events()
        self.cur = new
        self._frame([(new, (1.0, None, 255))], time.monotonic())
        self._free(old)

    def _set_overlay(self, overlay):
        if self.cur is None:
            return
        old = self.cur.get("over")
        self.cur["over"] = (Layer(self.ren, overlay[0]), overlay[1]) if overlay else None
        if old:
            old[0].free()
        self._frame([(self.cur, (1.0, None, 255))], time.monotonic())

    def _events(self):
        ev = ctypes.create_string_buffer(64)
        while sdl().SDL_PollEvent(ev):
            if ctypes.c_uint32.from_buffer(ev).value == SDL_QUIT:
                self._quit = True

    def _release(self):
        if self.ren:
            self._close()

    def _reacquire(self):
        if self.ren:
            return
        err = None
        for _ in range(5):
            try:
                self._open()
                return
            except Exception as e:  # mpv n'a pas encore rendu l'écran
                err = e
                time.sleep(0.5)
        raise RuntimeError("écran non repris après la vidéo : %s" % err)

    def _read_pixels(self):
        from PIL import Image
        w, h = self.size
        buf = ctypes.create_string_buffer(w * h * 4)
        if sdl().SDL_RenderReadPixels(self.ren, None, SDL_PIXELFORMAT_XBGR8888, buf, w * 4) != 0:
            raise RuntimeError(_err())
        return Image.frombytes("RGB", (w, h), buf.raw, "raw", "RGBX")

    # ---- interface commune des sorties (voir slideshow.py)
    def present(self, scene, kind="none", duration=0.0):
        """Affiche une scène, avec une transition depuis la précédente (bloquant)."""
        p = self._prep(scene)
        self.run(lambda: self._present(self._make(p), kind, duration))

    def show(self, im):
        self.present(Scene(im))

    def update_overlay(self, overlay):
        """Nouvelle heure ou date sur la même photo : seul le calque change."""
        self.run(self._set_overlay, (pixels(overlay[0], True), overlay[1]) if overlay else None)

    def idle(self, seconds):
        time.sleep(seconds)  # le fil de dessin anime le zoom lent pendant ce temps

    def blank(self, on):
        """Veille : l'écran est rendu au noyau, qui peut alors le couper (DPMS)."""
        if on:
            self.release()
            _fb_blank(True)
        else:
            _fb_blank(False)
            self.reacquire()

    def release(self):
        """L'écran est prêté au lecteur vidéo (mpv) : SDL le lâche complètement."""
        self.run(self._release)

    def reacquire(self):
        self.run(self._reacquire)

    def poll_quit(self):
        return self._quit

    def read_pixels(self):
        """(tests) Image actuellement dessinée, en RGB."""
        return self.run(self._read_pixels)


def _fb_blank(on):
    try:
        with open("/sys/class/graphics/fb0/blank", "w") as f:
            f.write("4" if on else "0")
    except OSError:
        pass
