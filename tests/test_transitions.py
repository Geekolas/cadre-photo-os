"""Tests des transitions et du zoom lent : calculs, rendu GPU (SDL2 en rendu
logiciel, sans écran), sortie framebuffer (mémoire simulée), diaporama complet."""
import mmap
import os
import random
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
os.environ["CADRE_DATA"] = os.path.join(TMP, "data")
os.environ["CADRE_RUN"] = os.path.join(TMP, "run")
os.environ["SDL_VIDEODRIVER"] = "dummy"  # pas d'écran : SDL dessine en mémoire
os.environ["CADRE_GPU_RENDU"] = "software"
sys.path.insert(0, os.path.join(ROOT, "rootfs/opt/cadre"))
sys.path.insert(0, os.path.join(ROOT, "rootfs/opt/cadre/web"))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

import cadre_common as cc  # noqa: E402
import gpu  # noqa: E402
import slideshow  # noqa: E402

RED, BLUE, GREEN = (255, 0, 0), (0, 0, 255), (0, 255, 0)


def close(c1, c2, tol=12):
    return all(abs(a - b) <= tol for a, b in zip(c1, c2))


def test_calculs():
    W, H = 1920, 1080
    # zoom lent : la photo couvre toujours tout l'écran
    random.seed(1)
    for _ in range(300):
        m = slideshow.make_motion(15, 1.5)
        for k in (0, 0.1, 0.5, 0.9, 1, 1.5):
            x, y, w, h = gpu.motion_rect(m, m["t0"] + k * m["dur"], (W, H))
            assert x <= 1e-6 and y <= 1e-6 and x + w >= W - 1e-6 and y + h >= H - 1e-6, (m, k)
            assert w / W <= slideshow.MOTION_ZOOM + 1e-6
    m = slideshow.make_motion(86400, 3)
    assert m["dur"] == slideshow.MOTION_MAX  # photo affichée longtemps : l'image s'arrête
    # glissement : la nouvelle arrive de la droite et pousse l'ancienne
    a, b = gpu.transition_rects("slide", 0.5, (W, H))
    assert abs(a[1][0] + W / 2) < 1 and abs(b[1][0] - W / 2) < 1
    a, b = gpu.transition_rects("black", 0.25, (W, H))
    assert b is None and 0 < a[2] < 255
    a, b = gpu.transition_rects("black", 0.75, (W, H))
    assert a is None and 0 < b[2] < 255
    a, b = gpu.transition_rects("fade", 0.5, (W, H))
    assert a[2] == 255 and 100 < b[2] < 155
    # rectangles logiques → physiques : même résultat que slideshow.to_physical
    for rot in (0, 90, 180, 270):
        lsize = (W, H) if rot in (0, 180) else (H, W)
        im = Image.new("L", lsize, 0)
        ImageDraw.Draw(im).rectangle((100, 50, 100 + 300 - 1, 50 + 200 - 1), fill=255)
        bb = slideshow.to_physical(im, rot).getbbox()
        x, y, w, h = gpu.to_phys_rect((100, 50, 300, 200), lsize, rot)
        assert (x, y, x + w, y + h) == bb, (rot, bb, (x, y, w, h))
    # réglages → transition
    s = dict(cc.DEFAULT_SETTINGS)
    assert slideshow.transition_for(s) == ("fade", 1.5)
    assert slideshow.transition_for(dict(s, transition="slide", transition_speed="slow")) == ("slide", 3.0)
    assert slideshow.transition_for(dict(s, transition="none")) == ("none", 0.0)
    assert slideshow.transition_for(dict(s, transition="random"))[0] in ("fade", "slide", "black")
    print("ok calculs")


def sdl_ok():
    try:
        gpu.sdl()
        return True
    except OSError:
        print("SDL2 absente : rendu GPU non testé")
        return False


def gpu_backend(size):
    return gpu.GPUBackend(windowed=True, allow_software=True, size=size)


def test_rendu_gpu():
    if not sdl_ok():
        return
    PW, PH = 320, 180
    b = gpu_backend((PW, PH))
    assert b.size == (PW, PH)
    b.present(gpu.Scene(Image.new("RGB", (PW, PH), RED)))
    assert close(b.read_pixels().getpixel((5, 5)), RED)
    b.present(gpu.Scene(Image.new("RGB", (PW, PH), BLUE)), "fade", 0.2)
    assert close(b.read_pixels().getpixel((5, 5)), BLUE)
    # images intermédiaires, écran tourné de 90° : glissement « vers la gauche » du
    # point de vue de la personne = vers le haut de l'écran physique
    for rot in (0, 90, 180, 270):
        lsize = (PW, PH) if rot in (0, 180) else (PH, PW)
        old = b.run(b._make, b._prep(gpu.Scene(slideshow.to_physical(Image.new("RGB", lsize, RED), rot), rot=rot)))
        new = b.run(b._make, b._prep(gpu.Scene(slideshow.to_physical(Image.new("RGB", lsize, BLUE), rot), rot=rot)))
        ra, rb = gpu.transition_rects("slide", 0.5, lsize)
        b.run(b._frame, [(old, ra), (new, rb)], 0)
        got = b.read_pixels()
        want = Image.new("RGB", lsize, RED)
        want.paste(BLUE, (lsize[0] // 2, 0, lsize[0], lsize[1]))
        want = slideshow.to_physical(want, rot)
        diff = np.abs(np.asarray(got, np.int16) - np.asarray(want, np.int16)).max(axis=2)
        assert (diff > 40).mean() < 0.02, (rot, (diff > 40).mean())
        # fondu au noir : noir au milieu
        ra, rb = gpu.transition_rects("black", 0.5, lsize)
        b.run(b._frame, [(old, ra), (new, rb)], 0)
        assert close(b.read_pixels().getpixel((PW // 2, PH // 2)), (0, 0, 0))
        # fondu : mélange
        ra, rb = gpu.transition_rects("fade", 0.5, lsize)
        b.run(b._frame, [(old, ra), (new, rb)], 0)
        r, g, bl = b.read_pixels().getpixel((PW // 2, PH // 2))
        assert 90 < r < 165 and 90 < bl < 165, (r, bl)
        b.run(b._free, old)
        b.run(b._free, new)
    # zoom lent : la photo grossit, le calque (heure, QR…) reste à sa place
    photo = Image.new("RGB", (PW, PH), BLUE)
    ImageDraw.Draw(photo).rectangle((0, 0, PW // 2 - 1, PH - 1), fill=RED)
    over = Image.new("RGBA", (20, 10), GREEN + (255,))
    m = {"t0": 0.0, "dur": 10.0, "z0": 1.0, "z1": 1.5, "f0": (0, 0), "f1": (0, 0)}
    b.present(gpu.Scene(photo, (over, (PW - 30, PH - 20)), m))
    b.run(b._frame, [(b.cur, (1.0, None, 255))], 0.0)
    im0 = b.read_pixels()
    b.run(b._frame, [(b.cur, (1.0, None, 255))], 10.0)
    im1 = b.read_pixels()
    # bord rouge/bleu au centre ; à gauche du centre : rouge, puis le zoom l'élargit
    assert close(im0.getpixel((PW // 4, 5)), RED) and close(im1.getpixel((PW // 4, 5)), RED)
    # pixel juste à gauche du quart : bleu après zoom ×1.5 (centre fixe) ? non : rouge élargi
    x_edge0 = next(x for x in range(PW) if im0.getpixel((x, PH // 2))[2] > 128)
    x_edge1 = next(x for x in range(PW) if im1.getpixel((x, PH // 2))[2] > 128)
    assert abs(x_edge0 - PW // 2) <= 1 and abs(x_edge1 - PW // 2) <= 1  # zoom centré
    assert close(im0.getpixel((10, 10)), RED) and close(im1.getpixel((10, 10)), RED)
    assert close(im1.getpixel((PW - 20, PH - 15)), GREEN)  # calque fixe
    # zoom vers un coin : le bord se déplace
    m2 = dict(m, f0=(1, 0), f1=(1, 0))
    b.present(gpu.Scene(photo, None, m2))
    b.run(b._frame, [(b.cur, (1.0, None, 255))], 10.0)
    x_edge2 = next(x for x in range(PW) if b.read_pixels().getpixel((x, PH // 2))[2] > 128)
    assert x_edge2 < PW // 2 - 20, x_edge2
    # le zoom avance tout seul (fil de dessin) pendant que le diaporama fait autre chose
    import time
    b.present(gpu.Scene(photo, None, dict(m2, t0=time.monotonic(), dur=1.5)))
    e0 = next(x for x in range(PW) if b.read_pixels().getpixel((x, PH // 2))[2] > 128)
    time.sleep(1.8)
    e1 = next(x for x in range(PW) if b.read_pixels().getpixel((x, PH // 2))[2] > 128)
    # (temps réel : la 1re lecture peut arriver un peu après le début)
    assert e0 > e1 + 10 and abs(e1 - x_edge2) <= 1, (e0, e1, x_edge2)
    # nouvelle minute : seul le calque change
    b.update_overlay((Image.new("RGBA", (20, 10), RED + (255,)), (5, 5)))
    assert close(b.read_pixels().getpixel((10, 8)), RED)
    # vidéo : l'écran est lâché puis repris ; veille
    b.release()
    assert b.ren is None and b.cur is None
    b.reacquire()
    assert b.ren is not None
    b.present(gpu.Scene(Image.new("RGB", (PW, PH), GREEN)), "slide", 0.1)  # depuis le noir
    assert close(b.read_pixels().getpixel((5, 5)), GREEN)
    b.idle(0.05)
    b.release()
    print("ok rendu GPU")


def test_framebuffer():
    """Sortie sans GPU : transitions calculées sur les octets de l'écran."""
    W, H = 64, 36
    fb = slideshow.FBBackend.__new__(slideshow.FBBackend)
    fb.size, fb.bpp, fb.stride = (W, H), 32, W * 4 + 16  # avec une marge en bout de ligne
    fb.mem = mmap.mmap(-1, fb.stride * H)
    fb.view = np.ndarray((H, fb.stride), np.uint8, buffer=fb.mem)
    old, new = Image.new("RGB", (W, H), (250, 0, 10)), Image.new("RGB", (W, H), (10, 0, 250))
    a = np.frombuffer(fb._pack(old), np.uint8).reshape(H, fb.stride)
    bb = np.frombuffer(fb._pack(new), np.uint8).reshape(H, fb.stride)
    fb.mix(a, bb, bb.astype(np.int16) - a, "fade", 0.5)
    px = fb.view[5, 40:44]  # B G R X
    assert 120 < px[0] < 140 and 120 < px[2] < 140, px  # pas de dépassement en 16 bits
    fb.mix(a, bb, None, "slide", 0.5)
    assert fb.view[3, 4 * 10 + 2] == 250 and fb.view[3, 4 * 50] == 250  # rouge à gauche, bleu à droite
    fb.mix(a, bb, None, "black", 0.5)
    assert fb.view[:, :W * 4].max() <= 2
    fb.transition(old, new, "slide", 0.05)
    assert (fb.view[:, :W * 4] == bb[:, :W * 4]).all()
    print("ok framebuffer")


def test_calque():
    """Zoom lent : l'heure, la date et le QR code sont dessinés à part, sur fond
    transparent, au même endroit que sur la photo."""
    s = dict(cc.DEFAULT_SETTINGS, show_time=True, show_date=True, show_caption=True, qr_mode="none")
    size = (640, 360)
    base = Image.new("RGB", size, (90, 120, 150))
    flat = slideshow.decorate(base, s, "14/07/2025", None, keep=True)
    for rot in (0, 90):
        lsize = size if rot == 0 else size[::-1]
        b2 = base if rot == 0 else Image.new("RGB", lsize, (90, 120, 150))
        flat = slideshow.decorate(b2, s, "14/07/2025", None, keep=True)
        lay, (x, y) = slideshow.overlay_layer(lsize, s, "14/07/2025", None, rot)
        assert lay.mode == "RGBA" and min(lay.size) < 100  # rogné autour du texte
        sc = gpu.Scene(slideshow.to_physical(b2, rot), (lay, (x, y)), None, rot)
        got = np.asarray(sc.flat(), np.int16)
        want = np.asarray(slideshow.to_physical(flat, rot), np.int16)
        assert np.abs(got - want).max() <= 3, np.abs(got - want).max()
    assert slideshow.overlay_layer(size, dict(s, show_time=False, show_date=False, show_caption=False),
                                   None, None, 0) is None
    print("ok calque")


def photo(path, size, color):
    im = Image.new("RGB", size, color)
    ImageDraw.Draw(im).ellipse((10, 10, size[0] - 10, size[1] - 10), fill=(240, 240, 240))
    im.save(path, quality=85)


def test_diaporama():
    """Le diaporama complet avec la sortie GPU (rendu logiciel) : zoom lent, heure,
    deux photos, rotation, puis avec la sortie de test et chaque transition."""
    cc.ensure_dirs()
    d = os.path.join(cc.PHOTOS_DIR, "Tests")
    os.makedirs(d, exist_ok=True)
    for i, c in enumerate([(200, 60, 60), (60, 200, 60), (60, 60, 200)]):
        photo(os.path.join(d, "20250101_12000%d.jpg" % i), (400, 600), c)
    photo(os.path.join(d, "20250101_130000.jpg"), (600, 400), (200, 200, 60))
    s = dict(cc.load_settings(), albums=["Tests"], interval=5, transition="slide",
             transition_speed="fast", motion=True, show_time=True, pair_photos=True, rotation=90)
    cc.save_settings(s)
    if sdl_ok():
        seen = []
        old_open, old_idle = slideshow.open_backend, slideshow.GPUBackend.idle

        def opener(choice):
            b = slideshow.GPUBackend(windowed=True, allow_software=True, size=(320, 180))
            orig = b.present

            def present(scene, kind="none", duration=0.0):
                seen.append((kind, scene.motion is not None, scene.overlay is not None, scene.rot))
                orig(scene, kind, duration)
            b.present = present
            return b
        slideshow.open_backend = opener
        slideshow.GPUBackend.idle = lambda self, sec: (old_idle(self, 0.01), slideshow.cc.atomic_write(cc.CMD_FILE, "next"))
        argv = sys.argv
        sys.argv = ["slideshow.py", "--backend", "gpu", "--max-frames", "3"]
        try:
            slideshow.main()
        finally:
            sys.argv = argv
            slideshow.open_backend = old_open
            slideshow.GPUBackend.idle = old_idle
        assert len(seen) == 3, seen
        assert seen[0][0] == "none" and all(k == "slide" for k, *_ in seen[1:]), seen
        assert all(mo and ov and rot == 90 for _, mo, ov, rot in seen), seen
        assert cc.read_json(cc.SCREEN_FILE, {})["backend"] == "gpu"
    # sortie de test (sans GPU) : pas de zoom lent, transitions demandées
    for kind in ("fade", "black", "none"):
        cc.save_settings(dict(s, transition=kind, rotation=0))
        out = os.path.join(TMP, "frames-" + kind)
        argv = sys.argv
        sys.argv = ["slideshow.py", "--test-output", out, "--test-size", "320x180", "--max-frames", "1"]
        try:
            slideshow.main()
        finally:
            sys.argv = argv
        assert os.listdir(out)
    print("ok diaporama")


def test_reglages():
    import app
    app.app.config["TESTING"] = True
    c = app.app.test_client()
    r = c.post("/premier-demarrage", data={"name": "Nicolas", "p1": "motdepasse123", "p2": "motdepasse123"})
    assert r.status_code == 302, r.status_code
    r = c.get("/reglages")
    assert r.status_code == 200, r.status_code
    html = r.get_data(as_text=True)
    assert "Glissement" in html and "Zoom lent" in html and "Vitesse du passage" in html
    tok = html.split('name="csrf" value="')[1].split('"')[0]
    r = c.post("/reglages", data={"csrf": tok, "interval": "15", "interval_unit": "1", "order": "random",
                                  "transition": "black", "transition_speed": "slow", "motion": "on"})
    s = cc.load_settings()
    assert s["transition"] == "black" and s["transition_speed"] == "slow" and s["motion"] is True, s
    r = c.post("/reglages", data={"csrf": tok, "interval": "15", "interval_unit": "1", "order": "random",
                                  "transition": "n'importe", "transition_speed": "x"})
    s = cc.load_settings()
    assert s["transition"] == "none" and s["transition_speed"] == "normal" and s["motion"] is False
    # écran sans GPU : le zoom lent est signalé indisponible
    cc.write_json(cc.SCREEN_FILE, {"width": 1920, "height": 1080, "backend": "fb"})
    assert "Indisponible sur cet écran" in c.get("/reglages").get_data(as_text=True)
    print("ok réglages")


if __name__ == "__main__":
    test_calculs()
    test_rendu_gpu()
    test_framebuffer()
    test_calque()
    test_diaporama()
    test_reglages()
    print("TOUS LES TESTS PASSENT")
