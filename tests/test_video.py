"""Tests des vidéos : préparation (ffmpeg), envoi web / Telegram / e-mail, lecture (mpv simulé)."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
os.environ["CADRE_DATA"] = os.path.join(TMP, "data")
os.environ["CADRE_RUN"] = os.path.join(TMP, "run")
sys.path.insert(0, os.path.join(ROOT, "rootfs/opt/cadre"))
sys.path.insert(0, os.path.join(ROOT, "rootfs/opt/cadre/web"))

from PIL import Image  # noqa: E402

import cadre_common as cc  # noqa: E402
import slideshow  # noqa: E402
import video  # noqa: E402

HAVE_FFMPEG = video.have_ffmpeg()


def make_video(path, size="1920x1080", codec="libx264", secs=3, rotate=None, extra=()):
    args = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=%s:rate=30" % size,
            "-f", "lavfi", "-i", "sine=f=440", "-t", str(secs), "-c:v", codec, "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-metadata", "creation_time=2025-07-14T10:30:00Z",
            "-metadata", "location=+48.8500+002.3500/", *extra, path]
    subprocess.run(args, check=True)
    if rotate is not None:
        tmp = path + ".rot.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-display_rotation", str(rotate), "-i", path,
                        "-c", "copy", tmp], check=True)
        os.replace(tmp, path)
    return path


def test_probe_convert():
    cc.ensure_dirs()
    d = os.path.join(TMP, "src")
    os.makedirs(d, exist_ok=True)
    ok = make_video(os.path.join(d, "ok.mp4"))
    info = video.probe(ok)
    assert info["codec"] == "h264" and video.playable(info), info
    assert info["created"] and info["created"].year == 2025
    big = make_video(os.path.join(d, "big.mp4"), size="3840x2160", secs=1)
    assert not video.playable(video.probe(big))
    hevc = make_video(os.path.join(d, "hevc.mp4"), size="640x360", codec="libx265", secs=2,
                      extra=["-x265-params", "log-level=error"])
    assert not video.playable(video.probe(hevc))
    # portrait de téléphone : 1920x1080 tourné d'un quart de tour
    portrait = video.probe(make_video(os.path.join(d, "portrait.mp4"), secs=1, rotate=90))
    assert portrait["rotation"] in (90, 270) and video.playable(portrait)
    assert video.target_size(portrait) == (720, 1280)
    assert video.target_size(video.probe(big)) == (1280, 720)

    out = os.path.join(d, "out.mp4")
    assert video.transcode(ok, out, video.probe(ok), 60) == "copie"
    o = video.probe(out)
    assert o["codec"] == "h264" and abs(o["duration"] - 3) < 0.5
    tags = json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", out],
                                     capture_output=True, text=True).stdout)["format"].get("tags", {})
    assert not any("location" in k for k in tags), tags  # position GPS retirée
    prog = []
    assert video.transcode(hevc, out, video.probe(hevc), 1, progress=prog.append) == "conversion"
    o = video.probe(out)
    assert o["codec"] == "h264" and video.playable(o) and o["duration"] <= 1.2, o  # coupée à 1 s
    assert video.poster(out, os.path.join(d, "poster.jpg"))
    assert Image.open(os.path.join(d, "poster.jpg")).format == "JPEG"
    print("ok préparation des vidéos")


def test_web_upload():
    import app as webapp
    c = webapp.app.test_client()
    c.post("/premier-demarrage", data={"name": "Nicolas", "p1": "secret1", "p2": "secret1"})
    c.get("/")
    with c.session_transaction() as sess:
        H = {"X-Csrf": sess["csrf"]}
    vid = open(make_video(os.path.join(TMP, "IMG_0042.MOV"), secs=2), "rb").read()
    r = c.post("/api/upload", data={"album": cc.DEFAULT_ALBUM, "photos": (io.BytesIO(vid), "IMG_0042.MOV")},
               headers=H, content_type="multipart/form-data")
    assert r.status_code == 200 and r.get_json()["queued"] == ["IMG_0042.MOV"], r.data
    v = c.get("/api/videos?album=" + cc.DEFAULT_ALBUM).get_json()
    assert len(v["pending"]) == 1 and v["pending"][0]["file"] == "IMG_0042.MOV"
    # vidéo sans extension, reconnue à son contenu
    r = c.post("/api/upload", data={"album": cc.DEFAULT_ALBUM, "photos": (io.BytesIO(vid), "blob")},
               headers=H, content_type="multipart/form-data")
    assert r.get_json()["queued"] == ["blob"]
    shown = []
    for job in video.jobs():
        video.process(job, lambda a, n, j: (webapp._video_ready(a, n, j), shown.append(n)))
        video._drop(job["id"])
    names = cc.list_photos(cc.DEFAULT_ALBUM)
    assert len(names) == 2 and all(n.startswith("20250714-") and n.endswith(".mp4") for n in names), names
    name = [n for n in names if "IMG_0042" in n][0]
    assert webapp.owners()[cc.DEFAULT_ALBUM + "/" + name] == "nicolas"
    r = c.get("/vignette/%s/%s" % (cc.DEFAULT_ALBUM, name))
    assert r.status_code == 200 and r.mimetype == "image/jpeg" and r.data[:2] == b"\xff\xd8"
    r = c.get("/photo/%s/%s" % (cc.DEFAULT_ALBUM, name), headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and r.mimetype == "video/mp4" and len(r.data) == 100  # lecture dans le navigateur
    page = c.get("/?album=" + cc.DEFAULT_ALBUM).get_data(as_text=True)
    assert 'class="joue"' in page and 'id="son"' in page
    # bouton son : réglage enregistré, renvoyé par /api/now
    assert not c.get("/api/now").get_json()["sound"]
    r = c.post("/api/control", json={"cmd": "sound", "on": True}, headers=H)
    assert r.get_json()["sound"] is True and cc.load_settings()["video_sound"] is True
    assert c.get("/api/now").get_json()["sound"] is True
    # réglages Affichage
    r = c.post("/reglages", data={"csrf": H["X-Csrf"], "interval": "15", "interval_unit": "1",
                                   "video_max": "120"})
    s = cc.load_settings()
    assert s["video_max"] == 120 and s["video_sound"] is False
    assert 'name="video_max"' in c.get("/reglages").get_data(as_text=True)
    assert cc.load_settings()["video_repeat"] == "1"  # par défaut : une seule fois
    c.post("/reglages", data={"csrf": H["X-Csrf"], "interval": "15", "interval_unit": "1", "video_repeat": "photo"})
    assert cc.load_settings()["video_repeat"] == "photo"
    c.post("/reglages", data={"csrf": H["X-Csrf"], "interval": "15", "interval_unit": "1", "video_repeat": "99"})
    assert cc.load_settings()["video_repeat"] == "photo"  # valeur inconnue ignorée
    # masquer puis réafficher une vidéo
    r = c.post("/api/photos", json={"action": "hide", "album": cc.DEFAULT_ALBUM, "names": [name]}, headers=H)
    assert r.get_json()["done"] == 1 and name in cc.list_hidden()[cc.DEFAULT_ALBUM]
    assert c.get("/vignette-masquee/%s/%s" % (cc.DEFAULT_ALBUM, name)).mimetype == "image/jpeg"
    # vidéo reçue (Telegram, e-mail) : affichée dès qu'elle est prête
    entry = {"name": "Mamie", "account": ""}
    n = webapp._import_received(vid, "video.mp4", cc.DEFAULT_ALBUM, entry, "Anniversaire")
    assert isinstance(n, webapp.Queued)
    webapp._notify_received(cc.DEFAULT_ALBUM, [n])  # rien à montrer tant qu'elle n'est pas prête
    job = video.jobs()[0]
    name = video.process(job, webapp._video_ready)
    video._drop(job["id"])
    assert "~Anniversaire" in name and webapp.owners()[cc.DEFAULT_ALBUM + "/" + name] == "recu:Mamie"
    assert slideshow.parse_show(open(cc.CMD_FILE).read()) == (cc.DEFAULT_ALBUM, name)
    assert cc.caption_from_name(name) == "Anniversaire · 14/07/2025"
    print("ok envoi de vidéos")


def test_recevoir_video():
    import recevoir
    got = []
    recevoir.set_importer(lambda data, fn, album, entry, cap: got.append(fn) or fn)
    sent = []
    recevoir.tg_send = lambda token, chat, text: sent.append(text)
    recevoir.update(lambda c: c["telegram"]["allowed"].__setitem__("7", {"name": "Léa"}))
    recevoir.tg_download = lambda token, fid: (b"x" * 100, "file_1.mp4")
    u = {"message": {"from": {"id": 7}, "chat": {"id": 7, "type": "private"},
                     "video": {"file_id": "abc", "file_size": 5_000_000, "mime_type": "video/mp4"}}}
    recevoir.tg_handle("T", u, None)
    assert got == ["file_1.mp4"] and "vidéo" in sent[-1], (got, sent)
    u["message"]["video"]["file_size"] = 30_000_000  # au-delà de ce que Telegram donne aux bots
    recevoir.tg_handle("T", u, None)
    assert len(got) == 1 and "trop lourde" in sent[-1]
    # e-mail avec une vidéo jointe
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"] = "lea@example.com"
    m["Subject"] = "Vacances"
    m.set_content("coucou")
    m.add_attachment(b"\0" * 50000, maintype="video", subtype="quicktime", filename="IMG_1.MOV")
    imgs = recevoir.mail_images(m)
    assert [fn for _, fn in imgs] == ["IMG_1.MOV"]
    print("ok vidéos par Telegram et e-mail")


FAKE_MPV = r'''#!/usr/bin/env python3
import json, os, signal, socket, sys, time
log = os.environ["FAKE_MPV_LOG"]
length = float(os.environ.get("FAKE_MPV_LEN") or 0)  # durée simulée (0 : pas de fin connue)
t0 = time.monotonic()
sock = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--input-ipc-server=")][0]
open(log, "a").write(json.dumps({"args": sys.argv[1:]}) + "\n")
signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
s = socket.socket(socket.AF_UNIX); s.bind(sock); s.listen(4)
while True:
    c, _ = s.accept()
    line = c.makefile().readline()
    open(log, "a").write(line)
    data = "true" if "vo-configured" in line else ("false" if os.environ.get("FAKE_MPV_NOVO") else "null")
    if os.environ.get("FAKE_MPV_NOVO") and "vo-configured" in line:
        data = "false"
    if "eof-reached" in line:
        data = "true" if length and time.monotonic() - t0 >= length else "false"
        if not length and os.environ.get("FAKE_MPV_NOIPC_EOF"):
            data = "null"
    if '"seek"' in line:
        t0 = time.monotonic()
    c.sendall(('{"event":"x"}\n{"error":"success","data":%s}\n' % data).encode()); c.close()
'''


def test_lecture():
    """Lecture avec un faux mpv : commandes, son, pause, fin de la vidéo."""
    fake = os.path.join(TMP, "mpv")
    open(fake, "w").write(FAKE_MPV)
    os.chmod(fake, 0o755)
    log = os.path.join(TMP, "mpv.log")
    os.environ["FAKE_MPV_LOG"] = log
    os.environ["CADRE_MPV"] = fake
    os.makedirs(cc.RUN_DIR, exist_ok=True)
    slideshow.read_cmd()  # commande laissée par un test précédent
    path = os.path.join(TMP, "v.mp4")
    if not os.path.exists(path):
        open(path, "wb").write(b"")
    backend = slideshow.FileBackend(os.path.join(TMP, "frames-video"), (640, 360))
    player = slideshow.VideoPlayer()
    assert player.available()

    def run(s, actions, length=0.0):
        if os.path.exists(log):
            os.unlink(log)
        st = {"paused": False, "settings_mtime": os.path.getmtime(cc.SETTINGS_FILE)
              if os.path.exists(cc.SETTINGS_FILE) else None, "s": s, "write_current": lambda: None}
        old = slideshow.video_length
        slideshow.video_length = lambda p: length

        def act():
            for delay, fn in actions:
                time.sleep(delay)
                fn()
        th = threading.Thread(target=act)
        th.start()
        try:
            r = slideshow.play_video(backend, player, path, s, 90, st)
        finally:
            slideshow.video_length = old
            th.join()
        lines = [json.loads(x) for x in open(log)]
        return r, st, lines

    s = cc.load_settings()
    s.update(video_sound=False, fit="cover", interval=5)
    cc.save_settings(s)
    s = cc.load_settings()
    # « suivante » pendant la vidéo
    r, st, lines = run(s, [(3.0, lambda: cc.atomic_write(cc.CMD_FILE, "next"))], length=30)
    assert r == ("next", None), r
    args = lines[0]["args"]
    assert "--mute=yes" in args and "--video-rotate=90" in args and "--panscan=1.0" in args and args[-1] == path
    assert player.proc is None  # mpv arrêté
    # pause puis son activé (sans quitter la vidéo), puis précédente
    s2 = dict(s, video_sound=True)
    r, st, lines = run(s, [(2.8, lambda: cc.atomic_write(cc.CMD_FILE, "pause")),
                           (0.6, lambda: cc.save_settings(s2)),
                           (0.6, lambda: cc.atomic_write(cc.CMD_FILE, "prev"))], length=30)
    assert r == ("prev", None) and st["paused"] is True, (r, st)
    cmds = [x["command"] for x in lines if "command" in x]
    assert ["set_property", "pause", True] in cmds and ["set_property", "mute", False] in cmds, cmds
    assert st["s"]["video_sound"] is True
    # une autre réglage (rotation) : on quitte la vidéo pour appliquer
    st_s = cc.load_settings()
    r, st, lines = run(st_s, [(2.8, lambda: cc.save_settings(dict(st_s, rotation=180)))], length=30)
    assert r == ("settings", None), r
    # durée de passage = durée de la vidéo, répétée selon le réglage
    assert slideshow.video_play_time(2, 15) == 2 and slideshow.video_play_time(40, 15) == 40
    assert slideshow.video_play_time(2, 15, "3") == 6
    assert slideshow.video_play_time(2, 5, "photo") == 6 and slideshow.video_play_time(40, 15, "photo") == 40
    assert slideshow.video_plays(2, 15, "bizarre") == 1
    s = cc.load_settings()
    s.update(rotation=0, interval=15)
    os.environ["FAKE_MPV_LEN"] = "1.5"
    for repeat, seeks, lo, hi in (("1", 0, 1.4, 3.5), ("3", 2, 4.4, 7), ("photo", 0, 1.4, 3.5)):
        if repeat == "photo":
            s["interval"] = 5  # 1,5 s × 4 tours = 6 s ≥ 5 s
            seeks, lo, hi = 3, 5.9, 9
        s["video_repeat"] = repeat
        t0 = time.monotonic()
        r, st, lines = run(s, [], length=1.5)
        took = time.monotonic() - t0
        n_seek = sum(1 for x in lines if x.get("command", [None])[0] == "seek")
        assert r == ("end", None) and n_seek == seeks and lo <= took < hi, (repeat, r, n_seek, took)
    os.environ.pop("FAKE_MPV_LEN")
    # mpv ne dit pas où il en est : d'après l'horloge (durée de la vidéo)
    os.environ["FAKE_MPV_NOIPC_EOF"] = "1"
    s["video_repeat"], s["interval"] = "1", 15
    t0 = time.monotonic()
    r, st, lines = run(s, [], length=1.5)
    os.environ.pop("FAKE_MPV_NOIPC_EOF")
    assert r == ("end", None) and time.monotonic() - t0 < 5, time.monotonic() - t0
    # mpv installé pendant que l'afficheur tourne (cadre mis à jour par internet) : trouvé ensuite
    del os.environ["CADRE_MPV"]
    old_which = slideshow.shutil.which
    slideshow.shutil.which = lambda n: None
    p2 = slideshow.VideoPlayer()
    assert not p2.available() and p2.start(path, s, 0) == "lecteur vidéo pas encore installé"
    slideshow.shutil.which = lambda n: fake
    assert not p2.available()  # pas recherché à chaque photo…
    p2.checked -= 30
    assert p2.available() and p2.bin == fake  # …mais de nouveau peu après
    slideshow.shutil.which = old_which
    os.environ["CADRE_MPV"] = fake
    # mpv tourne mais n'affiche rien (sortie vidéo refusée) : sortie suivante, puis erreur expliquée
    os.environ["FAKE_MPV_NOVO"] = "1"
    p3 = slideshow.VideoPlayer()
    t0 = time.monotonic()
    err = p3.start(path, s, 0)
    os.environ.pop("FAKE_MPV_NOVO")
    assert err and p3.proc is None and time.monotonic() - t0 < 25, err
    starts = [x for x in (json.loads(y) for y in open(log)) if "args" in x]
    assert [a for a in starts[-1]["args"] if a.startswith("--vo=")] == ["--vo=drm"]
    # écran sur card1 (card0 = GPU sans sortie) : mpv vise la bonne carte
    drm = os.path.join(TMP, "drm")
    for n, st_ in (("card0", None), ("card1-HDMI-A-1", "connected"), ("card1-Composite-1", "disconnected")):
        os.makedirs(os.path.join(drm, n), exist_ok=True)
        if st_:
            open(os.path.join(drm, n, "status"), "w").write(st_ + "\n")
    os.environ["CADRE_DRM_SYS"] = drm
    assert slideshow.drm_screen() == ("/dev/dri/card1", "HDMI-A-1")
    a_ = p3.args(path, s, 0, 0)
    assert "--drm-device=/dev/dri/card1" in a_ and "--drm-connector=HDMI-A-1" in a_
    del os.environ["CADRE_DRM_SYS"]
    # réglages : seul le son a changé → la photo affichée ne change pas
    a = cc.load_settings()
    assert slideshow.only_live_changes(a, dict(a, video_sound=not a["video_sound"]))
    assert not slideshow.only_live_changes(a, dict(a, interval=99))
    print("ok lecture des vidéos")


def test_playlist_video():
    """Mode deux photos : une vidéo passe toujours seule et n'est jamais prise comme voisine."""
    a = os.path.join(cc.PHOTOS_DIR, "Mix")
    os.makedirs(a, exist_ok=True)
    for i in range(3):
        Image.new("RGB", (300, 400), (i * 50, 0, 0)).save(os.path.join(a, "2026010%d-000000_p%d.jpg" % (i + 1, i)))
    open(os.path.join(a, "20260105-000000_v.mp4"), "wb").write(b"\0" * 100)
    assert slideshow.photo_orientation(("Mix", "20260105-000000_v.mp4")) is None
    s = dict(cc.DEFAULT_SETTINGS, albums=["Mix"], pair_photos=True, order="date")
    pl = slideshow.Playlist()
    assert pl.scan(s) == 4
    for _ in range(8):
        p = pl.next(s)
        q = pl.partner(p, "portrait") if slideshow.photo_orientation(p) == "portrait" else None
        assert not (q and cc.is_video(q[1]))
    print("ok vidéos et deux photos")


def test_slideshow_with_video():
    """L'afficheur complet passe d'une photo à une vidéo (faux mpv) puis à la suivante."""
    env = dict(os.environ, CADRE_MPV=os.path.join(TMP, "mpv"))
    cc.save_settings(dict(cc.load_settings(), albums=["Mix"], order="date", interval=5, pair_photos=False))
    out = os.path.join(TMP, "frames-run")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "rootfs/opt/cadre/slideshow.py"),
                        "--test-output", out, "--max-frames", "1"], env=env, timeout=60)
    assert r.returncode == 0
    for f in os.listdir(cc.PHOTOS_DIR + "/Mix"):
        if not f.endswith(".mp4"):
            os.unlink(os.path.join(cc.PHOTOS_DIR, "Mix", f))
    if os.path.exists(os.environ["FAKE_MPV_LOG"]):
        os.unlink(os.environ["FAKE_MPV_LOG"])
    r = subprocess.run([sys.executable, os.path.join(ROOT, "rootfs/opt/cadre/slideshow.py"),
                        "--test-output", out, "--max-frames", "1"], env=env, timeout=60)
    assert r.returncode == 0
    lines = open(os.environ["FAKE_MPV_LOG"]).read()
    assert "20260105-000000_v.mp4" in lines  # la vidéo a été confiée à mpv
    assert cc.read_json(cc.CURRENT_FILE)["video"] is True
    print("ok diaporama avec vidéo")


if __name__ == "__main__":
    try:
        if not HAVE_FFMPEG:
            print("ffmpeg absent : tests de préparation des vidéos sautés")
        else:
            test_probe_convert()
            test_web_upload()
        test_recevoir_video()
        test_lecture()
        test_playlist_video()
        test_slideshow_with_video()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("TOUS LES TESTS PASSENT")
