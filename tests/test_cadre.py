"""Tests hors matériel : composition des images, liste de lecture, interface web."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
os.environ["CADRE_DATA"] = os.path.join(TMP, "data")
os.environ["CADRE_RUN"] = os.path.join(TMP, "run")
sys.path.insert(0, os.path.join(ROOT, "rootfs/opt/cadre"))
sys.path.insert(0, os.path.join(ROOT, "rootfs/opt/cadre/web"))

from PIL import Image  # noqa: E402

import cadre_common as cc  # noqa: E402
import slideshow  # noqa: E402


def jpeg(w, h, color, orientation=None, date=None):
    im = Image.new("RGB", (w, h), color)
    for x in range(0, w, 40):  # un motif pour vérifier l'orientation
        im.paste((255, 255, 255), (x, 0, x + 10, h // 4))
    ex = Image.Exif()
    if orientation:
        ex[0x0112] = orientation
    if date:
        ex.get_ifd(0x8769)[36867] = date
    b = io.BytesIO()
    im.save(b, "JPEG", exif=ex.tobytes())
    b.seek(0)
    return b


def test_compose():
    p = os.path.join(TMP, "p.jpg")
    open(p, "wb").write(jpeg(400, 300, (200, 0, 0), orientation=6).read())
    s = dict(cc.DEFAULT_SETTINGS)
    for fit in ("contain", "cover"):
        s["fit"] = fit
        im = slideshow.compose_photo(p, (1920, 1080), s)
        assert im.size == (1920, 1080)
    s["show_time"] = s["show_date"] = True
    s["show_caption"] = True
    slideshow.draw_overlays(im, s, "01/02/2026")
    w = slideshow.compose_welcome((800, 480), s, 0)
    assert w.size == (800, 480)
    assert slideshow.to_physical(Image.new("RGB", (1080, 1920)), 90).size == (1920, 1080)
    print("ok compose")


def test_ap_banner():
    # photos présentes + Wi-Fi perdu : la photo reste affichée avec l'encart de reconnexion
    os.makedirs(cc.RUN_DIR, exist_ok=True)
    assert slideshow.ap_ssid() is None
    open(cc.AP_FILE, "w").write('{"ssid": "Cadre-Photo-Setup"}')
    try:
        assert slideshow.ap_ssid() == "Cadre-Photo-Setup"
        for size in ((800, 480), (480, 800), (1920, 1080)):
            im = Image.new("RGB", size, (200, 0, 0))
            out = slideshow.draw_ap_banner(im, "Cadre-Photo-Setup")
            assert out.size == size
            assert out.getpixel((size[0] - 2, size[1] - 2)) == (200, 0, 0)  # photo visible
            assert out.getpixel((size[1] // 60 + 3, size[1] // 60 + 3)) != (200, 0, 0)  # encart
    finally:
        os.unlink(cc.AP_FILE)
    print("ok encart wifi")


def test_playlist():
    cc.ensure_dirs()
    a = os.path.join(cc.PHOTOS_DIR, "A")
    os.makedirs(a, exist_ok=True)
    for i in range(5):
        open(os.path.join(a, "2026010%d-000000_x%d.jpg" % (i + 1, i)), "wb").write(jpeg(64, 48, (0, 0, 200)).read())
    s = dict(cc.DEFAULT_SETTINGS, albums=["A"])
    pl = slideshow.Playlist()
    assert pl.scan(s) == 5
    seen = [pl.next(s) for _ in range(5)]
    assert len(set(seen)) == 5, "pas de répétition avant d'avoir tout montré"
    s["order"] = "date"
    pl = slideshow.Playlist()
    pl.scan(s)
    names = [pl.next(s)[1] for _ in range(5)]
    assert names == sorted(names)
    assert pl.prev()[1] == names[3]
    # photo choisie dans l'interface : affichée tout de suite, puis on continue après elle
    assert pl.jump(("A", names[1]), s)[1] == names[1]
    assert pl.next(s)[1] == names[2]
    assert pl.prev()[1] == names[1] and pl.prev()[1] == names[3]
    s["order"] = "random"
    pl = slideshow.Playlist()
    pl.scan(s)
    pl.next(s)
    pl.jump(("A", names[4]), s)
    after = [pl.next(s) for _ in range(len(pl.deck))]
    assert ("A", names[4]) not in after, "pas de répétition juste après"
    assert slideshow.parse_show('show:["A", "%s"]' % names[0]) == ("A", names[0])
    assert slideshow.parse_show('show:["A", "absente.jpg"]') is None
    assert slideshow.parse_show('show:["..", "etc/passwd"]') is None
    assert slideshow.parse_show("show:{") is None
    assert slideshow.in_schedule({"schedule_enabled": True, "schedule_on": "22:00", "schedule_off": "06:00"},
                                 __import__("datetime").datetime(2026, 1, 1, 23, 0))
    assert not slideshow.in_schedule({"schedule_enabled": True, "schedule_on": "07:00", "schedule_off": "23:00"},
                                     __import__("datetime").datetime(2026, 1, 1, 3, 0))
    print("ok playlist")


def test_pair():
    # deux portraits côte à côte (écran en largeur), deux paysages l'un sur l'autre (en hauteur)
    b = os.path.join(cc.PHOTOS_DIR, "B")
    os.makedirs(b, exist_ok=True)
    names = ["20260201-000000_p1.jpg", "20260202-000000_l1.jpg", "20260203-000000_p2.jpg",
             "20260204-000000_r1.jpg", "20260205-000000_l2.jpg"]
    open(os.path.join(b, names[0]), "wb").write(jpeg(300, 400, (200, 0, 0)).read())
    open(os.path.join(b, names[1]), "wb").write(jpeg(400, 300, (0, 200, 0)).read())
    open(os.path.join(b, names[2]), "wb").write(jpeg(300, 400, (0, 0, 200)).read())
    open(os.path.join(b, names[3]), "wb").write(jpeg(400, 300, (0, 0, 200), orientation=6).read())  # pivotée
    open(os.path.join(b, names[4]), "wb").write(jpeg(400, 300, (200, 200, 0)).read())
    o = [slideshow.photo_orientation(("B", n)) for n in names]
    assert o == ["portrait", "landscape", "portrait", "portrait", "landscape"], o
    s = dict(cc.DEFAULT_SETTINGS, albums=["B"], order="date")
    assert slideshow.pair_orientation(s, (1920, 1080)) is None  # option coupée par défaut
    s["pair_photos"] = True
    assert slideshow.pair_orientation(s, (1920, 1080)) == "portrait"
    assert slideshow.pair_orientation(s, (1080, 1920)) == "landscape"
    pl = slideshow.Playlist()
    pl.scan(s)
    p = pl.next(s)
    assert p[1] == names[0] and pl.partner(p, "portrait")[1] == names[2]
    assert pl.next(s)[1] == names[1], "le partenaire ne revient pas seul juste après"
    assert pl.next(s)[1] == names[3]
    assert pl.prev()[1] == names[1] and pl.prev()[1] == names[0]
    assert pl.partner(("B", names[0]), "portrait")[1] == names[2], "même paire en revenant en arrière"
    paths = [os.path.join(b, names[0]), os.path.join(b, names[2])]
    im = slideshow.compose_pair(paths, (1920, 1080), dict(s, blur_background=False))
    assert im.size == (1920, 1080)
    assert im.getpixel((480, 900))[0] > 150 and im.getpixel((1440, 900))[2] > 150  # rouge | bleu
    assert im.getpixel((960, 540)) == (0, 0, 0)  # filet de séparation
    paths = [os.path.join(b, names[1]), os.path.join(b, names[4])]
    im = slideshow.compose_pair(paths, (1080, 1920), dict(s, blur_background=False))
    assert im.getpixel((540, 800))[1] > 150 and im.getpixel((540, 1500))[0] > 150  # vert / jaune
    s.update(show_caption=True, show_time=True, show_date=True)
    slideshow.draw_overlays(im, s, ["1", "2"], slideshow.pair_boxes((1080, 1920)))
    # dans le diaporama réel
    cc.save_settings(s)
    out = os.path.join(TMP, "frames-pair")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "rootfs/opt/cadre/slideshow.py"),
                        "--test-output", out, "--max-frames", "3"], env=dict(os.environ), timeout=60)
    assert r.returncode == 0
    cur = cc.read_json(cc.CURRENT_FILE)
    assert "photo2" in cur
    seen = [cur["photo"], cur["photo2"]]
    os.unlink(cc.SETTINGS_FILE)
    shutil.rmtree(b)
    print("ok deux photos", seen)


def test_slideshow_run():
    out = os.path.join(TMP, "frames")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "rootfs/opt/cadre/slideshow.py"),
                        "--test-output", out, "--max-frames", "2"], env=dict(os.environ), timeout=60)
    assert r.returncode == 0
    assert len(os.listdir(out)) == 2
    print("ok slideshow")


def test_veille_heure_incertaine():
    """Sans internet, l'heure du cadre peut être fausse : pas de veille du planning
    (écran noir et boutons sans effet) tant qu'elle n'est pas sûre ; pendant la veille,
    les boutons rallument l'écran et l'interface sait que l'écran dort."""
    import datetime
    import time
    saved = cc.read_json(cc.SETTINGS_FILE)
    h = datetime.datetime.now()
    on, off = (h + datetime.timedelta(hours=2)).strftime("%H:00"), (h + datetime.timedelta(hours=3)).strftime("%H:00")
    s = dict(cc.load_settings(), schedule_enabled=True, schedule_on=on, schedule_off=off)
    cc.save_settings(s)
    assert not slideshow.in_schedule(s)
    script = os.path.join(ROOT, "rootfs/opt/cadre/slideshow.py")
    for f in (cc.CURRENT_FILE, cc.CMD_FILE):
        if os.path.exists(f):
            os.unlink(f)
    # heure pas sûre : le diaporama tourne malgré le planning
    out = os.path.join(TMP, "frames-heure")
    r = subprocess.run([sys.executable, script, "--test-output", out, "--max-frames", "1"],
                       env=dict(os.environ, CADRE_CLOCK_SYNC="0"), timeout=60)
    assert r.returncode == 0 and len(os.listdir(out)) == 1
    assert not cc.read_json(cc.CURRENT_FILE).get("sleeping")
    assert os.path.exists(cc.ALIVE_FILE)
    # heure sûre : veille, signalée à l'interface, puis réveil par un bouton
    os.unlink(cc.CURRENT_FILE)
    out = os.path.join(TMP, "frames-veille")
    p = subprocess.Popen([sys.executable, script, "--test-output", out, "--max-frames", "1"],
                         env=dict(os.environ, CADRE_CLOCK_SYNC="1"))
    try:
        for _ in range(100):
            if (cc.read_json(cc.CURRENT_FILE, {}) or {}).get("sleeping"):
                break
            time.sleep(0.1)
        cur = cc.read_json(cc.CURRENT_FILE)
        assert cur["sleeping"] and cur["wake_at"] == on, cur
        assert len(os.listdir(out)) == 1  # image noire seulement
        cc.atomic_write(cc.CMD_FILE, "next")
        assert p.wait(timeout=30) == 0
    finally:
        p.kill()
    assert len(os.listdir(out)) == 2
    assert not cc.read_json(cc.CURRENT_FILE).get("sleeping")
    if saved is None:
        os.unlink(cc.SETTINGS_FILE)
    else:
        cc.write_json(cc.SETTINGS_FILE, saved)
    print("ok veille et heure incertaine")


def test_web():
    import app as webapp
    c = webapp.app.test_client()
    r = c.get("/")
    assert r.status_code == 302 and "premier-demarrage" in r.location
    r = c.post("/premier-demarrage", data={"name": "Nicolas", "p1": "secret1", "p2": "secret1"})
    assert r.status_code == 302
    c.get("/")
    with c.session_transaction() as sess:
        tok = sess["csrf"]
    H = {"X-Csrf": tok}
    assert c.post("/api/albums", json={"action": "create", "name": "Vacances 2026"}).status_code == 403
    r = c.post("/api/albums", json={"action": "create", "name": "Vacances 2026"}, headers=H)
    assert r.status_code == 200, r.data
    big = jpeg(4000, 3000, (10, 120, 10), orientation=6, date="2025:07:14 12:30:00")
    r = c.post("/api/upload", data={"album": "Vacances 2026", "photos": (big, "IMG_0001.JPG")},
               headers=H, content_type="multipart/form-data")
    assert r.status_code == 200, r.data
    name = r.get_json()["ok"][0]
    assert name.startswith("20250714-123000_IMG_0001"), name
    im = Image.open(os.path.join(cc.PHOTOS_DIR, "Vacances 2026", name))
    assert im.size == (1920, 2560), im.size  # tournée selon l'EXIF, réduite pour l'écran
    assert not im.getexif().get(0x0112)
    r = c.post("/api/upload", data={"album": "Vacances 2026", "photos": (io.BytesIO(b"pas une image"), "x.jpg")},
               headers=H, content_type="multipart/form-data")
    assert r.status_code == 400
    assert c.get("/?album=Vacances%202026").status_code == 200
    assert c.get("/vignette/Vacances%202026/" + name).status_code == 200
    assert c.get("/reglages").status_code == 200
    r = c.post("/reglages", data={"csrf": tok, "interval": "2", "interval_unit": "60", "order": "date",
                                   "transition": "fade", "fit": "cover", "rotation": "90",
                                   "albums": ["Vacances 2026"], "schedule_enabled": "on",
                                   "schedule_on": "08:00", "schedule_off": "22:30"})
    assert r.status_code == 302
    s = cc.load_settings()
    assert s["interval"] == 120 and s["rotation"] == 90 and s["albums"] == ["Vacances 2026"]
    assert c.get("/systeme").status_code == 200
    # journal réseau gardé sur la carte : l'ancien fichier puis le courant
    assert "Aucun message" in c.get("/systeme/journal-reseau").get_data(as_text=True)
    os.makedirs(os.path.dirname(webapp.NETLOG), exist_ok=True)
    open(webapp.NETLOG + ".1", "w").write("ancien\n")
    open(webapp.NETLOG, "w").write("wlan0: associé\n")
    r = c.get("/systeme/journal-reseau")
    assert r.status_code == 200 and r.get_data(as_text=True) == "ancien\nwlan0: associé\n"
    assert "attachment" in r.headers["Content-Disposition"]
    assert c.post("/api/control", json={"cmd": "next"}, headers=H).status_code == 200
    # sur le cadre : afficheur arrêté (pas de signe de vie) ou sans écran → l'accueil le dit
    webapp.ON_DEVICE = True
    try:
        if os.path.exists(cc.ALIVE_FILE):
            os.unlink(cc.ALIVE_FILE)
        assert webapp._display_state({"photo": "x"})["stalled"]
        open(cc.ALIVE_FILE, "w").write("1")
        assert webapp._display_state({"photo": "x"}) == {"photo": "x"}
        cc.write_json(cc.DISPLAY_ERROR_FILE, {"error": "aucune sortie d'affichage"})
        assert webapp._display_state({})["display_error"]
        os.unlink(cc.DISPLAY_ERROR_FILE)
    finally:
        webapp.ON_DEVICE = False
    assert open(cc.CMD_FILE).read() == "next"
    r = c.post("/api/control", json={"cmd": "show", "album": "Vacances 2026", "photo": name}, headers=H)
    assert r.status_code == 200, r.data
    assert slideshow.parse_show(open(cc.CMD_FILE).read()) == ("Vacances 2026", name)
    assert c.post("/api/control", json={"cmd": "show", "album": "Vacances 2026", "photo": "x.jpg"},
                  headers=H).status_code == 404
    assert c.post("/api/control", json={"cmd": "show", "album": "Inconnu", "photo": name},
                  headers=H).status_code == 404
    assert c.get("/photo/Vacances%202026/" + name).status_code == 200
    r = c.post("/api/albums", json={"action": "rename", "name": "Vacances 2026", "new": "Été"}, headers=H)
    assert r.status_code == 200 and cc.load_settings()["albums"] == ["Été"]
    r = c.post("/api/photos", json={"action": "delete", "album": "Été", "names": [name]}, headers=H)
    assert r.get_json()["done"] == 1
    assert c.get("/photo/..%2f..%2fetc/passwd").status_code == 404
    # portail captif
    os.makedirs(cc.RUN_DIR, exist_ok=True)
    open(cc.AP_FILE, "w").write('{"ssid": "Cadre-Photo-Setup"}')
    r = c.get("/generate_204", headers={"Host": "connectivitycheck.gstatic.com"})
    assert r.status_code == 302 and r.location.startswith("http://10.42.0.1")
    # Wi-Fi perdu avec un mot de passe déjà défini : après connexion, page du choix du réseau
    c.get("/deconnexion")
    r = c.post("/connexion", data={"p": "secret1"}, headers={"Host": "10.42.0.1"})
    assert r.status_code == 302 and r.location.endswith("/systeme"), r.location
    os.unlink(cc.AP_FILE)
    c.get("/deconnexion")
    assert c.get("/").status_code == 302
    r = c.post("/connexion", data={"p": "secret1"})  # un seul compte : nom facultatif
    assert r.status_code == 302 and not r.location.endswith("/systeme")
    print("ok web")


def test_users():
    import app as webapp
    shutil.rmtree(cc.CONFIG_DIR, ignore_errors=True)
    os.makedirs(cc.CONFIG_DIR)
    # ancien format (un seul mot de passe) : devient le compte « admin »
    cc.write_json(webapp.AUTH_FILE, {"admin": webapp.generate_password_hash("ancien1")})
    a = webapp.app.test_client()
    assert a.post("/connexion", data={"name": "admin", "p": "ancien1"}).status_code == 302
    a.get("/")
    with a.session_transaction() as sess:
        HA = {"X-Csrf": sess["csrf"]}
    r = a.post("/api/users", json={"action": "add", "name": "Mamie", "password": "court"}, headers=HA)
    assert r.status_code == 400
    r = a.post("/api/users", json={"action": "add", "name": " Mamie ", "password": "mamie123"}, headers=HA)
    assert r.status_code == 200, r.data
    assert a.post("/api/users", json={"action": "add", "name": "mamie", "password": "xxxxxx"},
                  headers=HA).status_code == 400
    assert a.get("/comptes").status_code == 200
    a.post("/api/albums", json={"action": "create", "name": "Famille"}, headers=HA)
    r = a.post("/api/upload", data={"album": "Famille", "photos": (jpeg(80, 60, (9, 9, 9)), "admin.jpg")},
               headers=HA, content_type="multipart/form-data")
    pa = r.get_json()["ok"][0]

    # membre : nom insensible à la casse, plusieurs comptes => nom obligatoire
    m = webapp.app.test_client()
    assert m.post("/connexion", data={"p": "mamie123"}).status_code == 200
    assert m.post("/connexion", data={"name": "MAMIE", "p": "mamie123"}).status_code == 302
    m.get("/")
    with m.session_transaction() as sess:
        HM = {"X-Csrf": sess["csrf"]}
    for page in ("/reglages", "/systeme", "/systeme/journal-reseau"):
        assert m.get(page).status_code == 302
    assert m.get("/comptes").status_code == 200
    assert m.post("/api/system", json={"action": "reboot"}, headers=HM).status_code == 403
    assert m.post("/api/control", json={"cmd": "hide"}, headers=HM).status_code == 403
    assert m.post("/api/control", json={"cmd": "next"}, headers=HM).status_code == 200
    assert m.post("/api/albums", json={"action": "delete", "name": "Famille"}, headers=HM).status_code == 403
    assert m.post("/api/users", json={"action": "add", "name": "X", "password": "xxxxxx"}, headers=HM).status_code == 403
    assert m.post("/api/users", json={"action": "password", "name": "admin", "password": "pirate"},
                  headers=HM).status_code == 403
    r = m.post("/api/upload", data={"album": "Famille", "photos": (jpeg(80, 60, (1, 2, 3)), "mamie.jpg")},
               headers=HM, content_type="multipart/form-data")
    pm = r.get_json()["ok"][0]
    assert webapp.owners()["Famille/" + pm] == "mamie"
    html = m.get("/?album=Famille").get_data(as_text=True)
    assert "· Mamie" in html and "· admin" in html
    # un membre ne touche pas aux photos des autres
    r = m.post("/api/photos", json={"action": "delete", "album": "Famille", "names": [pa, pm]}, headers=HM)
    assert r.get_json()["done"] == 1
    assert os.path.exists(os.path.join(cc.PHOTOS_DIR, "Famille", pa))
    # mais peut afficher n'importe quelle photo sur le cadre, comme suivante / précédente
    assert m.post("/api/control", json={"cmd": "show", "album": "Famille", "photo": pa}, headers=HM).status_code == 200
    assert "Famille/" + pm not in webapp.owners()
    # masquer puis réafficher : le membre ne voit et ne réaffiche que ses photos
    r = m.post("/api/upload", data={"album": "Famille", "photos": (jpeg(80, 60, (7, 7, 7)), "cache.jpg")},
               headers=HM, content_type="multipart/form-data")
    ph = r.get_json()["ok"][0]
    r = m.post("/api/photos", json={"action": "hide", "album": "Famille", "names": [ph, pa]}, headers=HM)
    assert r.get_json()["done"] == 1
    a.post("/api/photos", json={"action": "hide", "album": "Famille", "names": [pa]}, headers=HA)
    assert ph not in cc.list_photos("Famille") and cc.list_hidden() == {"Famille": sorted([pa, ph])}
    assert "href=\"/masquees\"" in m.get("/?album=Famille").get_data(as_text=True)
    html = m.get("/masquees").get_data(as_text=True)
    assert ph in html and pa not in html
    assert pa in a.get("/masquees").get_data(as_text=True)
    assert m.get("/vignette-masquee/Famille/" + ph).status_code == 200
    assert m.get("/vignette-masquee/Famille/" + pa).status_code == 404
    r = m.post("/api/masquees", json={"action": "show", "photos": [{"album": "Famille", "name": n} for n in (ph, pa)]},
               headers=HM)
    assert r.get_json()["done"] == 1 and ph in cc.list_photos("Famille")
    assert webapp.owners()["Famille/" + ph] == "mamie"
    assert open(cc.CMD_FILE).read() == "reload"
    # l'album est renommé : la photo masquée suit et revient dans le nouvel album
    a.post("/api/albums", json={"action": "rename", "name": "Famille", "new": "La famille"}, headers=HA)
    assert cc.list_hidden() == {"La famille": [pa]}
    r = a.post("/api/masquees", json={"action": "show", "photos": [{"album": "La famille", "name": pa}]}, headers=HA)
    assert r.get_json()["done"] == 1 and pa in cc.list_photos("La famille") and cc.list_hidden() == {}
    a.post("/api/albums", json={"action": "rename", "name": "La famille", "new": "Famille"}, headers=HA)
    # suppression définitive d'une photo masquée
    m.post("/api/photos", json={"action": "hide", "album": "Famille", "names": [ph]}, headers=HM)
    r = m.post("/api/masquees", json={"action": "delete", "photos": [{"album": "Famille", "name": ph}]}, headers=HM)
    assert r.get_json()["done"] == 1 and cc.list_hidden() == {} and "Famille/" + ph not in webapp.owners()
    assert "href=\"/masquees\"" not in m.get("/?album=Famille").get_data(as_text=True)
    assert a.post("/api/masquees", json={"action": "x", "photos": []}, headers=HA).status_code == 400
    # déplacement : le propriétaire suit la photo
    r = m.post("/api/upload", data={"album": "Famille", "photos": (jpeg(80, 60, (4, 5, 6)), "deux.jpg")},
               headers=HM, content_type="multipart/form-data")
    p2 = r.get_json()["ok"][0]
    assert m.post("/api/albums", json={"action": "create", "name": "Noël"}, headers=HM).status_code == 200
    m.post("/api/photos", json={"action": "move", "album": "Famille", "names": [p2], "target": "Noël"}, headers=HM)
    assert webapp.owners()["Noël/" + p2] == "mamie"
    a.post("/api/albums", json={"action": "rename", "name": "Noël", "new": "Noël 2026"}, headers=HA)
    assert webapp.owners()["Noël 2026/" + p2] == "mamie"
    # changer son mot de passe garde sa session ; la réinitialisation par l'admin la ferme
    assert m.post("/api/users", json={"action": "password", "password": "neuf123"}, headers=HM).status_code == 200
    assert m.get("/comptes").status_code == 200
    assert a.post("/api/users", json={"action": "password", "name": "Mamie", "password": "autre12"},
                  headers=HA).status_code == 200
    assert m.get("/comptes").status_code == 302
    # au moins un administrateur ; suppression d'un compte
    assert a.post("/api/users", json={"action": "role", "name": "admin", "role": "membre"},
                  headers=HA).status_code == 400
    assert a.post("/api/users", json={"action": "role", "name": "Mamie", "role": "admin"},
                  headers=HA).status_code == 200
    assert a.post("/api/users", json={"action": "delete", "name": "Mamie"}, headers=HA).status_code == 200
    assert list(webapp.load_users()) == ["admin"]
    print("ok comptes")


def test_invite():
    import app as webapp
    # suite de test_users : le compte « admin » existe
    a = webapp.app.test_client()
    assert a.post("/connexion", data={"name": "admin", "p": "ancien1"}).status_code == 302
    a.get("/")
    with a.session_transaction() as sess:
        tok = sess["csrf"]
    HA = {"X-Csrf": tok}
    base = {"csrf": tok, "interval": "15", "interval_unit": "1", "order": "random"}
    assert cc.invite_token() is None
    # QR standard : pas de jeton
    a.post("/reglages", data=dict(base, qr_mode="standard", qr_corner="bl"))
    s = cc.load_settings()
    assert s["qr_mode"] == "standard" and s["qr_corner"] == "bl" and cc.invite_token() is None
    assert cc.qr_url("standard", "192.168.1.20") == "http://192.168.1.20/"
    assert a.get("/qr.png").status_code == 200
    # QR invité : jeton créé, stable tant qu'on ne change rien
    a.post("/reglages", data=dict(base, qr_mode="invite", qr_corner="tr"))
    t1 = cc.invite_token()
    assert t1 and len(t1) >= 12
    a.post("/reglages", data=dict(base, qr_mode="invite", qr_corner="br"))
    assert cc.invite_token() == t1
    assert "/invite/" + t1 in a.get("/reglages").get_data(as_text=True)
    assert a.get("/qr.png").content_type == "image/png"

    v = webapp.app.test_client()
    assert v.get("/invite/mauvais").status_code == 302 and v.get("/").status_code == 302
    r = v.get("/invite/" + t1)
    assert r.status_code == 302
    html = v.get("/").get_data(as_text=True)
    assert "Bienvenue" in html and "+ Album" not in html
    with v.session_transaction() as sess:
        HV = {"X-Csrf": sess["csrf"]}
    for page in ("/reglages", "/systeme", "/comptes"):
        assert v.get(page).status_code == 302, page
    assert v.post("/api/users", json={"action": "add", "name": "X", "password": "xxxxxx"}, headers=HV).status_code == 403
    assert v.post("/api/albums", json={"action": "create", "name": "Pirate"}, headers=HV).status_code == 403
    assert v.post("/api/invite", json={}, headers=HV).status_code == 403
    r = v.post("/api/upload", data={"album": "Famille", "photos": (jpeg(80, 60, (7, 7, 7)), "fete.jpg")},
               headers=HV, content_type="multipart/form-data")
    assert r.status_code == 200, r.data
    pg = r.get_json()["ok"][0]
    assert webapp.owners()["Famille/" + pg].startswith("invite:")
    assert "· Invité" in a.get("/?album=Famille").get_data(as_text=True)
    assert v.post("/api/control", json={"cmd": "show", "album": "Famille", "photo": pg}, headers=HV).status_code == 200
    # un autre invité ne peut pas supprimer la photo du premier
    v2 = webapp.app.test_client()
    v2.get("/invite/" + t1)
    v2.get("/")
    with v2.session_transaction() as sess:
        HV2 = {"X-Csrf": sess["csrf"]}
    assert v2.post("/api/photos", json={"action": "delete", "album": "Famille", "names": [pg]},
                   headers=HV2).get_json()["done"] == 0
    # nouveau QR code : les invités connectés sont déconnectés
    assert a.post("/api/invite", json={}, headers=HA).status_code == 200
    t2 = cc.invite_token()
    assert t2 != t1 and v.get("/").status_code == 302
    v.get("/invite/" + t2)
    assert v.get("/").status_code == 200
    assert v.post("/api/photos", json={"action": "delete", "album": "Famille", "names": [pg]},
                  headers=HV).status_code == 403  # nouvelle session invité = nouveau jeton CSRF
    # désactivation : accès coupé, jeton supprimé ; réactivation : nouveau jeton
    a.post("/reglages", data=dict(base, qr_mode="off"))
    assert cc.invite_token() is None and not os.path.exists(cc.INVITE_FILE)
    assert v.get("/").status_code == 302 and v.get("/invite/" + t2).status_code == 302
    a.post("/reglages", data=dict(base, qr_mode="invite"))
    assert cc.invite_token() not in (None, t1, t2)
    # un compte connecté qui scanne le QR invité garde son compte
    a.get("/invite/" + cc.invite_token())
    assert a.get("/reglages").status_code == 200
    # écran : QR dans le coin, et second QR sur l'accueil
    s = cc.load_settings()
    for corner in ("tr", "tl", "br", "bl"):
        s.update(qr_corner=corner, show_time=True, show_date=True, show_caption=True)
        im = slideshow.draw_corner_qr(Image.new("RGB", (1920, 1080), (200, 0, 0)), s, "http://192.168.1.20/invite/abc")
        assert im.getpixel((960, 540)) == (200, 0, 0)
        x = 30 if corner[1] == "l" else 1890
        y = 30 if corner[0] == "t" else 1080 - 30 - 1080 // 22 * 3
        assert im.getpixel((x, y)) != (200, 0, 0) or corner[0] == "b", corner
    # taille : même QR en paysage et en portrait, réglable, modules de taille entière
    def qr_box(size, qs):
        im = slideshow.draw_corner_qr(Image.new("RGB", size, (200, 0, 0)), dict(s, qr_corner="tl", qr_size=qs),
                                      "http://192.168.1.20/invite/" + "x" * 22)
        row = [im.getpixel((x, 40)) != (200, 0, 0) for x in range(size[0])]
        start = row.index(True)
        return row.index(False, start) - start
    assert qr_box((1920, 1080), "m") == qr_box((1080, 1920), "m")
    assert qr_box((1920, 1080), "s") < qr_box((1920, 1080), "m") < qr_box((1920, 1080), "l") < 1080 * 0.35
    q = slideshow.qr_image("http://192.168.1.20/invite/abc", 217)
    assert q.size[0] <= 217 and q.size[0] % 33 == 0 and q.size[0] > 217 - 33
    a.post("/reglages", data=dict(base, qr_mode="invite", qr_size="l"))
    assert cc.load_settings()["qr_size"] == "l"
    a.post("/reglages", data=dict(base, qr_mode="invite", qr_size="xx"))
    assert cc.load_settings()["qr_size"] == "m"
    slideshow._ip_cache[:] = [9e18, "192.168.1.20"]
    assert slideshow.corner_qr_url(s) == "http://192.168.1.20/invite/" + cc.invite_token()
    assert slideshow.corner_qr_url(dict(s, qr_mode="off")) is None
    a.post("/reglages", data=dict(base, qr_mode="off"))
    print("ok invité")


def test_guest_albums():
    import app as webapp
    # suite de test_invite : le compte « admin » existe, l'album « Famille » aussi
    a = webapp.app.test_client()
    assert a.post("/connexion", data={"name": "admin", "p": "ancien1"}).status_code == 302
    a.get("/")
    with a.session_transaction() as sess:
        tok = sess["csrf"]
    HA = {"X-Csrf": tok}
    base = {"csrf": tok, "interval": "15", "interval_unit": "1", "order": "random", "qr_mode": "invite"}
    assert a.post("/api/albums", json={"action": "create", "name": "Privé"}, headers=HA).status_code == 200
    r = a.post("/api/upload", data={"album": "Privé", "photos": (jpeg(80, 60, (1, 2, 3)), "secret.jpg")},
               headers=HA, content_type="multipart/form-data")
    secret = r.get_json()["ok"][0]
    # par défaut (et pour les cadres déjà installés) : tous les albums sont ouverts
    a.post("/reglages", data=base)
    assert cc.load_settings()["guest_all"] is True
    html = a.get("/reglages").get_data(as_text=True)
    assert "Albums ouverts aux invités" in html and 'name="guest_albums" value="Privé"' in html
    v = webapp.app.test_client()
    v.get("/invite/" + cc.invite_token())
    assert "Privé" in v.get("/").get_data(as_text=True)
    assert v.get("/vignette/Privé/" + secret).status_code == 200
    # l'administrateur n'ouvre que « Famille »
    a.post("/reglages", data=dict(base, guest_all="0", guest_albums=["Famille", "Inconnu"]))
    s = cc.load_settings()
    assert s["guest_all"] is False and s["guest_albums"] == ["Famille"]
    assert webapp.guest_albums() == ["Famille"]
    v.get("/")
    with v.session_transaction() as sess:
        HV = {"X-Csrf": sess["csrf"]}
    html = v.get("/").get_data(as_text=True)
    assert "Famille" in html and "Privé" not in html
    assert "Privé" not in v.get("/?album=Privé").get_data(as_text=True)
    for url in ("/vignette/Privé/" + secret, "/photo/Privé/" + secret):
        assert v.get(url).status_code == 404, url
        assert a.get(url).status_code == 200, url  # les comptes voient tout
    r = v.post("/api/upload", data={"album": "Privé", "photos": (jpeg(80, 60, (7, 7, 7)), "x.jpg")},
               headers=HV, content_type="multipart/form-data")
    assert r.status_code == 403
    r = v.post("/api/upload", data={"album": "Nouveau", "photos": (jpeg(80, 60, (7, 7, 7)), "x.jpg")},
               headers=HV, content_type="multipart/form-data")
    assert r.status_code == 403 and not os.path.isdir(os.path.join(cc.PHOTOS_DIR, "Nouveau"))
    r = v.post("/api/upload", data={"album": "Famille", "photos": (jpeg(80, 60, (7, 7, 7)), "y.jpg")},
               headers=HV, content_type="multipart/form-data")
    assert r.status_code == 200
    mine = r.get_json()["ok"][0]
    assert v.post("/api/photos", json={"action": "move", "album": "Famille", "names": [mine], "target": "Privé"},
                  headers=HV).status_code == 403
    assert v.post("/api/control", json={"cmd": "show", "album": "Privé", "photo": secret},
                  headers=HV).status_code == 404
    # « En ce moment » : la photo d'un album fermé n'est pas révélée à l'invité
    cc.write_json(cc.CURRENT_FILE, {"album": "Privé", "photo": secret, "album2": "Famille",
                                    "photo2": mine, "paused": False, "count": 3})
    j = v.get("/api/now").get_json()
    assert j["private"] and j["album"] == "Famille" and j["photo"] == mine and j["photo2"] is None
    assert a.get("/api/now").get_json()["photo"] == secret
    cc.write_json(cc.CURRENT_FILE, {"album": "Privé", "photo": secret, "paused": True, "count": 3})
    j = v.get("/api/now").get_json()
    assert j["private"] and not j["photo"] and j["paused"]
    # photo masquée par l'invité puis album fermé : il ne la retrouve plus
    assert v.post("/api/photos", json={"action": "hide", "album": "Famille", "names": [mine]},
                  headers=HV).get_json()["done"] == 1
    assert v.get("/vignette-masquee/Famille/" + mine).status_code == 200
    a.post("/reglages", data=dict(base, guest_all="0", guest_albums=["Privé"]))
    assert "Famille" not in v.get("/masquees").get_data(as_text=True)
    assert v.get("/vignette-masquee/Famille/" + mine).status_code == 404
    assert v.post("/api/masquees", json={"action": "show", "photos": [{"album": "Famille", "name": mine}]},
                  headers=HV).get_json()["done"] == 0
    # renommer un album ouvert garde l'accès ; aucun album coché = aucun album ouvert
    assert a.post("/api/albums", json={"action": "rename", "name": "Privé", "new": "Amis"}, headers=HA).status_code == 200
    assert cc.load_settings()["guest_albums"] == ["Amis"] and webapp.guest_albums() == ["Amis"]
    a.post("/reglages", data=dict(base, guest_all="0"))
    assert webapp.guest_albums() == []
    html = v.get("/").get_data(as_text=True)
    assert "Aucun album n'est ouvert aux invités" in html and 'id="drop"' not in html
    a.post("/reglages", data=dict(base, qr_mode="off"))
    print("ok albums invités")


def test_heure_date():
    import datetime
    import app as webapp
    # ancien réglage unique « heure et date » : les deux restent affichées
    cc.write_json(cc.SETTINGS_FILE, {"show_clock": True})
    s = cc.load_settings()
    assert s["show_time"] and s["show_date"]
    cc.write_json(cc.SETTINGS_FILE, {"show_clock": False})
    assert not cc.load_settings()["show_time"]
    now = datetime.datetime(2026, 12, 3, 14, 5)
    assert cc.format_time(now, "hm") == "14:05" and cc.format_time(now, "h") == "14 h 05"
    assert cc.format_time(now, "12") == "2:05"
    assert cc.format_date(now, "long") == "jeudi 3 décembre"
    assert cc.format_date(now, "long_annee") == "jeudi 3 décembre 2026"
    assert cc.format_date(now, "court") == "jeu. 3 déc." and cc.format_date(now, "chiffres") == "03/12/2026"
    # chaque élément seul, à sa place, avec toutes les polices / effets
    red = (200, 0, 0)

    def drawn(**kw):
        im = slideshow.draw_overlays(Image.new("RGB", (1920, 1080), red), dict(cc.DEFAULT_SETTINGS, **kw), None, now=now)
        return im, [im.crop(b).getcolors(1) is None for b in
                                              ((0, 0, 960, 540), (960, 0, 1920, 540), (0, 540, 960, 1080), (960, 540, 1920, 1080))]
    assert drawn()[1] == [False] * 4
    assert drawn(show_time=True, time_pos="tl")[1] == [True, False, False, False]
    assert drawn(show_date=True, date_pos="bl")[1] == [False, False, True, False]
    im, q = drawn(show_time=True, show_date=True)  # par défaut : en bas à droite, la date au-dessus
    assert q == [False, False, False, True] and im.info["cadre_occupe"]["br"] > 1080 // 22 * 2
    for f in cc.TEXT_FONTS:
        for w in cc.TEXT_WEIGHTS:
            for it in (False, True):
                for fx in cc.TEXT_EFFECTS:
                    im, q = drawn(show_time=True, time_pos="c", time_font=f, time_weight=w, time_italic=it,
                                  time_effect=fx, time_size="xxl", time_color="#00ff00")
                    assert any(px[1] > 200 and px[0] < 100 for px in [im.getpixel((x, 540)) for x in range(700, 1220, 4)]), (f, w, it, fx)
    small = slideshow.render_text("14:05", dict(cc.DEFAULT_SETTINGS, time_size="xs"), "time", 49)[1]
    big = slideshow.render_text("14:05", dict(cc.DEFAULT_SETTINGS, time_size="xxl"), "time", 49)[1]
    assert big[3] - big[1] > 5 * (small[3] - small[1])
    # date de la photo en bas à gauche : la date du jour se place au-dessus
    s = dict(cc.DEFAULT_SETTINGS, show_date=True, date_pos="bl", show_caption=True)
    im = slideshow.draw_overlays(Image.new("RGB", (1920, 1080), red), s, "12/07/2025", now=now)
    assert im.info["cadre_occupe"]["bl"] > 1080 // 22 * 2
    # le QR code se place à côté de l'heure
    s = dict(cc.DEFAULT_SETTINGS, show_time=True, time_pos="tr", time_size="xl", qr_mode="standard", qr_corner="tr")
    im = slideshow.decorate(Image.new("RGB", (1920, 1080), red), s, None, None, keep=True)
    occ = im.info["cadre_occupe"]["tr"]
    assert occ > 1080 // 22 * 2 and im.getpixel((1890, occ + 20)) == (20, 24, 32)  # QR sous l'heure
    # page Affichage : réglages séparés, valeurs inconnues ignorées
    a = webapp.app.test_client()
    assert a.post("/connexion", data={"name": "admin", "p": "ancien1"}).status_code == 302
    a.get("/")
    with a.session_transaction() as sess:
        tok = sess["csrf"]
    r = a.get("/reglages")
    assert r.status_code == 200 and b'name="time_font"' in r.data and b'name="date_color"' in r.data
    assert a.get("/police/inter-light.otf").status_code == 200
    assert a.get("/police/..%2Fslideshow.py").status_code == 404
    base = {"csrf": tok, "interval": "15", "interval_unit": "1", "order": "random"}
    a.post("/reglages", data=dict(base, show_time="on", time_pos="c", time_size="xxl", time_font="moderne",
                                  time_weight="light", time_effect="ombre", time_color="#FFE9B0",
                                  date_pos="nulle-part", date_color="rouge", date_font="comic"))
    s = cc.load_settings()
    assert s["show_time"] and not s["show_date"] and "show_clock" not in cc.read_json(cc.SETTINGS_FILE)
    assert (s["time_pos"], s["time_size"], s["time_font"], s["time_weight"], s["time_effect"], s["time_color"]) == \
        ("c", "xxl", "moderne", "light", "ombre", "#ffe9b0")
    assert (s["date_pos"], s["date_color"], s["date_font"]) == ("br", "#ffffff", "classique")
    # date de la photo : mêmes réglages, dans chaque photo
    assert cc.caption_from_name("20250712-101010_a.jpg") == "12/07/2025"
    assert cc.caption_from_name("20250712-101010_a.jpg", "long") == "samedi 12 juillet 2025"
    assert cc.caption_from_name("20250712-101010_a.jpg", "court") == "12 juil. 2025"
    assert cc.caption_from_name("20250712-101010_~Mer.jpg", "mois") == "Mer · juillet 2025"
    assert cc.caption_from_name("20250712-101010_a.jpg", "annee") == "2025"
    s = dict(cc.DEFAULT_SETTINGS, show_caption=True, photo_pos="tr", photo_size="l", photo_effect="fond")
    im = slideshow.draw_overlays(Image.new("RGB", (1920, 1080), red), s, ["2025", "2024"],
                                 slideshow.pair_boxes((1920, 1080)), now=now)
    q = [im.crop(b).getcolors(1) is None for b in ((0, 0, 480, 300), (480, 0, 960, 300), (960, 0, 1440, 300), (1440, 0, 1920, 300))]
    assert q == [False, True, False, True], q  # en haut à droite de chaque photo
    assert im.info["cadre_occupe"] == {"tr": im.info["cadre_occupe"]["tr"]}
    a.post("/reglages", data=dict(base, show_caption="on", photo_pos="tc", photo_font="elegante", photo_format="long",
                                  photo_size="xl", photo_italic="on", photo_color="#00ff00"))
    s = cc.load_settings()
    assert s["show_caption"] and not s["show_time"]
    assert (s["photo_pos"], s["photo_font"], s["photo_format"], s["photo_size"], s["photo_italic"], s["photo_color"]) == \
        ("tc", "elegante", "long", "xl", True, "#00ff00")
    r = a.get("/reglages")
    assert b'name="photo_format"' in r.data and "samedi 12 juillet 2025".encode() in r.data
    os.unlink(cc.SETTINGS_FILE)
    print("ok heure et date")


def test_boot_conf():
    p = os.path.join(TMP, "cadre.txt")
    open(p, "wb").write(b'\xef\xbb\xbf# x\r\nwifi_nom = "Ma Box"\r\nWIFI_MOT_DE_PASSE=a=b\r\n')
    c = cc.read_boot_conf(p)
    assert c == {"WIFI_NOM": "Ma Box", "WIFI_MOT_DE_PASSE": "a=b"}, c
    print("ok cadre.txt")


def test_wifi_multi():
    # plusieurs Wi-Fi dans cadre.txt : un profil NetworkManager par réseau (nmcli simulé)
    d = os.path.join(TMP, "wifi")
    bindir = os.path.join(d, "bin")
    os.makedirs(bindir)
    os.makedirs(os.path.join(d, "data", "config"))
    log = os.path.join(d, "nmcli.log")
    fake = os.path.join(bindir, "nmcli")
    with open(fake, "w") as f:
        f.write('#!/bin/sh\nprintf "%%s\\n" "$*" >> "%s"\n' % log)
    os.chmod(fake, 0o755)
    conf = os.path.join(d, "cadre.txt")
    with open(conf, "w", encoding="utf-8") as f:
        f.write("WIFI_NOM=Maison\r\nWIFI_MOT_DE_PASSE=secret1\r\n"
                "#WIFI_NOM_2=Ignoré\r\nWIFI_NOM_3=Chez Mamie\r\nWIFI_MOT_DE_PASSE_3=\"m d p\"\r\n")
    env = dict(os.environ, PATH=bindir + os.pathsep + os.environ["PATH"], CADRE_BOOT_CONF=conf,
               CADRE_RUN=os.path.join(d, "run"), CADRE_DATA=os.path.join(d, "data"))
    script = os.path.join(ROOT, "rootfs/usr/local/sbin/cadre-wifi")
    subprocess.run(["bash", script, "apply"], env=env, check=True)
    adds = [line for line in open(log, encoding="utf-8").read().splitlines() if line.startswith("con add")]
    assert len(adds) == 2, adds
    assert "con-name cadre-wifi ssid Maison" in adds[0] and "wifi-sec.psk secret1" in adds[0], adds[0]
    assert "autoconnect-priority 10" in adds[0]
    assert "con-name cadre-wifi-3 ssid Chez Mamie" in adds[1] and "wifi-sec.psk m d p" in adds[1], adds[1]
    assert "autoconnect-priority 8" in adds[1]
    assert "autoconnect-retries 0" in adds[0]  # NetworkManager n'abandonne jamais un réseau connu
    # réseaux choisis dans l'interface : mot de passe gardé sur /data, profil recréé s'il disparaît
    os.makedirs(os.path.join(d, "run"), exist_ok=True)
    json.dump([{"ssid": "Box WPA3", "signal": 70, "security": "WPA3"},
               {"ssid": "Box mixte", "signal": 60, "security": "WPA2 WPA3"}],
              open(os.path.join(d, "run", "wifi-scan.json"), "w"))
    sh = ('source <(sed "/^case /,\\$d" %s); web_save "Box WPA3" "mot de passe"; web_save "Box mixte" "p2"; '
          'web_save --forget Absente; restore_web' % script)
    open(log, "w").close()
    subprocess.run(["bash", "-c", sh], env=env, check=True)
    saved = json.load(open(os.path.join(d, "data", "config", "wifi-reseaux.json")))
    assert saved == {"Box WPA3": "mot de passe", "Box mixte": "p2"}, saved
    assert oct(os.stat(os.path.join(d, "data", "config", "wifi-reseaux.json")).st_mode & 0o777) == "0o600"
    adds = [line for line in open(log, encoding="utf-8").read().splitlines() if line.startswith("con add")]
    assert len(adds) == 2, adds
    assert "ssid Box WPA3" in adds[0] and "key-mgmt sae wifi-sec.psk mot de passe" in adds[0], adds[0]
    assert "ssid Box mixte" in adds[1] and "key-mgmt wpa-psk" in adds[1], adds[1]
    # puce Wi-Fi des Pi : PMF coupé en WPA2 (box en mode mixte), jamais en WPA3 seul
    assert "pmf disable" in adds[1] and "pmf" not in adds[0], adds
    for a in adds:  # économie d'énergie coupée, IPv4 obligatoire
        assert "802-11-wireless.powersave 2" in a and "ipv4.may-fail no" in a, a
    # profils d'une version précédente : réglages appliqués au démarrage
    with open(fake, "w") as f:
        f.write('#!/bin/sh\nprintf "%%s\\n" "$*" >> "%s"\n'
                'case "$*" in *"NAME con show"*) echo cadre-wifi; echo cadre-setup;; '
                '*key-mgmt*) echo wpa-psk;; esac\n' % log)
    open(log, "w").close()
    subprocess.run(["bash", "-c", 'source <(sed "/^case /,\\$d" %s); tune_profiles' % script],
                   env=env, check=True)
    mods = [line for line in open(log, encoding="utf-8").read().splitlines() if line.startswith("con modify")]
    assert len(mods) == 1 and mods[0].startswith("con modify cadre-wifi ") and "pmf disable" in mods[0], mods
    # journal réseau : messages recopiés sur la carte, fichier tourné au-delà de la taille max
    with open(os.path.join(bindir, "journalctl"), "w") as f:
        f.write('#!/bin/sh\necho "$*" > "%s"\nfor i in $(seq 120); do echo "NetworkManager: ligne $i"; done\n'
                % os.path.join(d, "journalctl.args"))
    os.chmod(os.path.join(bindir, "journalctl"), 0o755)
    netlog = os.path.join(d, "data", "journaux", "reseau.log")
    sh = 'source <(sed "/^case /,\\$d" %s); NETLOG_MAX=100; netlog_start; wait' % script
    subprocess.run(["bash", "-c", sh], env=env, check=True)
    args = open(os.path.join(d, "journalctl.args")).read()
    assert "-f" in args and "-b" in args and "-u NetworkManager" in args, args
    assert os.path.exists(netlog + ".1") and "ligne 120" in open(netlog).read()
    assert "ligne 100" in open(netlog + ".1").read()  # 2e rotation : lignes 51 à 100
    subprocess.run(["bash", "-c", sh], env=env, check=True)  # relance du service : sans -b
    assert "-n 0" in open(os.path.join(d, "journalctl.args")).read()
    print("ok plusieurs wifi")


def test_fichiers_systeme():
    # les scripts Wi-Fi / heure suivent les mises à jour par internet (dossier systeme/ du paquet)
    app_dir, root = os.path.join(TMP, "sys-app"), os.path.join(TMP, "sys-root")
    for rel, mode, unit in cc.SYSTEM_FILES:
        os.makedirs(os.path.dirname(os.path.join(app_dir, "systeme", rel)), exist_ok=True)
        shutil.copy(os.path.join(ROOT, "rootfs", rel), os.path.join(app_dir, "systeme", rel))
    os.makedirs(os.path.join(root, "usr/local/sbin"))
    open(os.path.join(root, "usr/local/sbin/cadre-boot"), "wb").write(
        open(os.path.join(ROOT, "rootfs/usr/local/sbin/cadre-boot"), "rb").read())
    units = cc.sync_system_files(app_dir, root)
    assert units == ["cadre-network", "systemd-timesyncd"], units  # cadre-boot identique : rien
    assert os.stat(os.path.join(root, "usr/local/sbin/cadre-wifi")).st_mode & 0o777 == 0o755
    assert cc.sync_system_files(app_dir, root) == []
    # script abîmé dans le paquet : l'ancien est gardé
    open(os.path.join(app_dir, "systeme/usr/local/sbin/cadre-wifi"), "w").write("#!/bin/bash\nif then\n")
    assert cc.sync_system_files(app_dir, root) == []
    assert "cadre-wifi daemon" in open(os.path.join(root, "usr/local/sbin/cadre-wifi")).read()
    assert cc.sync_system_files(os.path.join(TMP, "sans-systeme"), root) == []
    print("ok fichiers système")


def _load_updater():
    import importlib.machinery
    import importlib.util
    path = os.path.join(ROOT, "rootfs/usr/local/sbin/cadre-update")
    loader = importlib.machinery.SourceFileLoader("cadre_update", path)
    spec = importlib.util.spec_from_loader("cadre_update", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_update():
    # mise à jour par internet : paquet construit par la CI, release GitHub simulée (file://)
    d = os.path.join(TMP, "maj")
    factory = os.path.join(d, "opt-cadre")
    shutil.copytree(os.path.join(ROOT, "rootfs/opt/cadre"), factory)
    open(os.path.join(factory, "VERSION"), "w").write("v2026.12.02\n")
    out = os.path.join(d, "deploy")
    subprocess.run([os.path.join(ROOT, "build/build-app.sh"), "v2026.12.10", out], check=True,
                   stdout=subprocess.DEVNULL)
    pkg = os.path.join(out, "cadre-app-v2026.12.10.tar.gz")
    import tarfile
    with tarfile.open(pkg) as t:
        assert "./systeme/usr/local/sbin/cadre-wifi" in t.getnames()
    os.makedirs(os.path.join(d, "releases", "tags"))
    api = os.path.join(d, "releases", "latest")

    def publish(tag, pkg_path):
        name = os.path.basename(pkg_path)
        json.dump({"tag_name": tag, "html_url": "x", "assets": [
            {"name": "cadre-photo-os-%s.img.xz" % tag, "browser_download_url": "file:///nulle-part"},
            {"name": name, "browser_download_url": "file://" + pkg_path},
            {"name": name + ".sha256", "browser_download_url": "file://" + pkg_path + ".sha256"},
        ]}, open(api, "w"))
        shutil.copy(api, os.path.join(d, "releases", "tags", tag))
    publish("v2026.12.10", pkg)

    os.environ.update(CADRE_APP_DIR=cc.APP_UPDATE_DIR, CADRE_FACTORY_DIR=factory,
                      CADRE_UPDATE_API="file://" + api)
    upd = _load_updater()
    restarts = []
    health = {"ok": True}
    upd.restart_services = lambda: restarts.append(1)
    upd.is_active = lambda unit: True
    upd.healthy = lambda need: health["ok"]

    def auto():  # chaque appel simule un nouveau jour, heure choisie dépassée
        st = cc.read_json(upd.STATUS, {}) or {}
        st.pop("auto_day", None)
        cc.write_json(upd.STATUS, st)
        return upd.cmd_install(auto=True)

    # heure réglable : pas avant l'heure choisie, et une seule fois par jour
    import datetime
    s = cc.load_settings()
    s["update_time"] = "04:15"
    cc.save_settings(s)
    assert upd.update_time() == (4, 15)
    assert not upd.auto_due(datetime.datetime(2026, 12, 5, 4, 14))
    assert upd.auto_due(datetime.datetime(2026, 12, 5, 4, 15))
    assert upd.auto_due(datetime.datetime(2026, 12, 5, 18, 0))  # cadre rallumé dans la journée
    cc.write_json(upd.STATUS, {"auto_day": "2026-12-05"})
    assert not upd.auto_due(datetime.datetime(2026, 12, 5, 18, 0))
    assert upd.auto_due(datetime.datetime(2026, 12, 6, 4, 20))
    s["update_time"] = "00:00"
    cc.save_settings(s)

    assert upd.is_newer("v2026.12.10", "v2026.12.02") and not upd.is_newer("v2026.12.02", "v2026.12.10")
    assert not upd.is_newer("v2026.12.10", "20261202-1042-318b4b7")  # image de test : pas en auto
    assert upd.current_version() == "v2026.12.02"
    assert upd.cmd_check() == {"version": "v2026.12.02", "latest": "v2026.12.10", "available": True}

    # réglage « automatique » désactivé : rien la nuit
    s = cc.load_settings()
    s["auto_update"] = False
    cc.save_settings(s)
    assert "skipped" in auto()
    s["auto_update"] = True
    cc.save_settings(s)

    # installation : seul le dossier de l'appli change, les photos restent
    photo = os.path.join(cc.PHOTOS_DIR, cc.DEFAULT_ALBUM, "garder.jpg")
    open(photo, "wb").write(jpeg(50, 50, (1, 2, 3)).read())
    r = auto()
    assert r["state"] == "ok" and restarts, r
    assert upd.current_version() == "v2026.12.10"
    assert os.path.realpath(upd.active_dir()) == os.path.realpath(
        os.path.join(cc.APP_UPDATE_DIR, "versions", "v2026.12.10"))
    assert os.path.isfile(os.path.join(upd.active_dir(), "web/templates/systeme.html"))
    assert not os.path.exists(upd.PENDING) and os.path.exists(photo)
    assert upd.cmd_check()["available"] is False
    assert "skipped" in auto()
    # le lanceur des services choisit bien la version installée
    assert "/data/app/current" in open(os.path.join(ROOT, "rootfs/usr/local/sbin/cadre-app")).read()

    # page Système
    import app as webapp
    c = webapp.app.test_client()
    assert c.post("/connexion", data={"name": "admin", "p": "ancien1"}).status_code == 302
    c.get("/systeme")
    with c.session_transaction() as sess:
        tok = sess["csrf"]
    j = c.get("/api/maj").get_json()
    assert j["previous"] == "v2026.12.02" and j["available"] is False, j
    html = c.get("/systeme").get_data(as_text=True)
    assert "Mises à jour" in html and "Revenir à la version v2026.12.02" in html
    r = c.post("/api/maj", json={"action": "auto", "on": False}, headers={"X-Csrf": tok})
    assert r.status_code == 200 and cc.load_settings()["auto_update"] is False
    assert c.post("/api/maj", json={"action": "auto", "on": True}).status_code == 403  # CSRF
    c.post("/api/maj", json={"action": "auto", "on": True}, headers={"X-Csrf": tok})

    # retour à la version précédente (celle de l'image), et pas de réinstallation automatique
    r = upd.cmd_rollback()
    assert upd.current_version() == "v2026.12.02" and not os.path.lexists(upd.CURRENT)
    assert "skipped" in auto()
    assert c.get("/api/maj").get_json()["available"] is True

    # nouvelle version qui ne démarre pas : retour automatique à l'ancienne
    subprocess.run([os.path.join(ROOT, "build/build-app.sh"), "v2026.12.11", out], check=True,
                   stdout=subprocess.DEVNULL)
    publish("v2026.12.11", os.path.join(out, "cadre-app-v2026.12.11.tar.gz"))
    health["ok"] = False
    cc.write_json(upd.STATUS, {k: v for k, v in (cc.read_json(upd.STATUS, {}) or {}).items()
                               if k != "auto_day"})
    assert upd.main(["cadre-update", "auto"]) == 1
    st = cc.read_json(upd.STATUS)
    assert st["state"] == "error" and st["refused"] == "v2026.12.11", st
    assert upd.current_version() == "v2026.12.02" and not os.path.exists(upd.PENDING)
    assert not os.path.exists(os.path.join(upd.VERSIONS, "v2026.12.11"))
    health["ok"] = True
    assert upd.main(["cadre-update", "install"]) == 0  # à la main : on peut réessayer
    assert upd.current_version() == "v2026.12.11"
    # anciennes versions supprimées : seules la version en cours et la précédente restent
    assert os.listdir(upd.VERSIONS) == ["v2026.12.11"], os.listdir(upd.VERSIONS)
    # déjà à jour : « Mettre à jour maintenant » ne réinstalle rien
    n = len(restarts)
    assert upd.main(["cadre-update", "install"]) == 0 and len(restarts) == n
    # « Réinstaller la version » : retéléchargée et réinstallée à côté
    assert upd.main(["cadre-update", "reinstall"]) == 0 and len(restarts) > n
    assert upd.current_version() == "v2026.12.11"
    assert os.path.basename(upd.active_dir()).startswith("v2026.12.11.")
    assert len(os.listdir(upd.VERSIONS)) == 2
    # page Système : heure enregistrée, bouton de réinstallation
    r = c.post("/api/maj", json={"action": "time", "time": "02:45"}, headers={"X-Csrf": tok})
    assert r.status_code == 200 and cc.load_settings()["update_time"] == "02:45"
    assert c.post("/api/maj", json={"action": "time", "time": "25:00"},
                  headers={"X-Csrf": tok}).status_code == 400
    html = c.get("/systeme").get_data(as_text=True)
    assert 'value="02:45"' in html and "Réinstaller la version" in html
    assert "Mettre à jour maintenant" in html

    # paquet abîmé : refusé, rien ne change
    bad = os.path.join(d, "cadre-app-v2026.12.20.tar.gz")
    shutil.copy(os.path.join(out, "cadre-app-v2026.12.10.tar.gz"), bad)
    open(bad + ".sha256", "w").write("0" * 64 + "  abime.tar.gz\n")
    publish("v2026.12.20", bad)
    assert upd.main(["cadre-update", "install"]) == 1
    assert "empreinte" in cc.read_json(upd.STATUS)["message"]
    assert upd.current_version() == "v2026.12.11"

    # paquet piégé (chemin hors du dossier) : refusé
    import tarfile
    evil = os.path.join(d, "piege.tar.gz")
    with tarfile.open(evil, "w:gz") as t:
        t.add(os.path.join(factory, "VERSION"), arcname="../../piege")
    try:
        upd.safe_extract(evil, os.path.join(d, "x"))
        raise AssertionError("paquet piégé accepté")
    except upd.UpdateError:
        pass

    # release sans paquet (anciennes versions) : pas de mise à jour proposée
    json.dump({"tag_name": "v2026.12.30", "assets": []}, open(api, "w"))
    assert upd.cmd_check()["available"] is False

    # coupure de courant pendant l'essai : au démarrage, retour à la version d'avant
    cc.write_json(upd.PENDING, {"from": factory, "to": upd.active_dir(), "version": "v2026.12.11"})
    upd.cmd_boot()
    assert upd.current_version() == "v2026.12.02" and not os.path.exists(upd.PENDING)
    assert "interrompue" in cc.read_json(upd.STATUS)["message"]
    print("ok mises à jour")


def test_export():
    import zipfile
    import app as webapp
    shutil.rmtree(cc.CONFIG_DIR, ignore_errors=True)
    os.makedirs(cc.CONFIG_DIR)
    cc.write_json(webapp.AUTH_FILE, {"users": {
        "admin": {"name": "admin", "role": "admin", "hash": webapp.generate_password_hash("admin123")},
        "mamie": {"name": "Mamie", "role": "membre", "hash": webapp.generate_password_hash("mamie123")}}})
    for alb in ("Été 2026", "Noël"):
        d = os.path.join(cc.PHOTOS_DIR, alb)
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
    gros = os.urandom(700 * 1024)  # plus grand qu'un morceau envoyé
    open(os.path.join(cc.PHOTOS_DIR, "Été 2026", "20260701-100000_plage.jpg"), "wb").write(gros)
    open(os.path.join(cc.PHOTOS_DIR, "Été 2026", "20260702-100000_film.mp4"), "wb").write(b"video")
    open(os.path.join(cc.PHOTOS_DIR, "Été 2026", ".20260703-000000_x.jpg.part"), "wb").write(b"en cours")
    open(os.path.join(cc.PHOTOS_DIR, "Noël", "20261224-200000_sapin.jpg"), "wb").write(b"sapin")
    os.makedirs(os.path.join(cc.HIDDEN_DIR, "Noël"), exist_ok=True)
    open(os.path.join(cc.HIDDEN_DIR, "Noël", "20261225-090000_floue.jpg"), "wb").write(b"floue")

    m = webapp.app.test_client()
    assert m.post("/connexion", data={"name": "Mamie", "p": "mamie123"}).status_code == 302
    assert m.get("/export.zip").status_code in (302, 403)  # réservé à l'admin

    a = webapp.app.test_client()
    assert a.post("/connexion", data={"name": "admin", "p": "admin123"}).status_code == 302
    assert "Exporter les photos" in a.get("/systeme").get_data(as_text=True)
    assert "Télécharger l'album" in a.get("/?album=Noël").get_data(as_text=True)
    r = a.get("/export.zip")
    assert r.status_code == 200 and r.mimetype == "application/zip"
    assert r.is_streamed
    assert "filename*=UTF-8''cadre-photos-" in r.headers["Content-Disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.data))
    assert z.testzip() is None
    noms = set(z.namelist())
    assert {"Été 2026/20260701-100000_plage.jpg", "Été 2026/20260702-100000_film.mp4",
            "Noël/20261224-200000_sapin.jpg", "Noël/Masquées/20261225-090000_floue.jpg"} <= noms
    assert not any(".part" in n for n in noms)
    assert z.read("Été 2026/20260701-100000_plage.jpg") == gros

    r = a.get("/export.zip?album=" + "Noël")
    z = zipfile.ZipFile(io.BytesIO(r.data))
    assert sorted(z.namelist()) == ["Noël/20261224-200000_sapin.jpg", "Noël/Masquées/20261225-090000_floue.jpg"]
    # sélection : seulement les photos choisies, sans les masquées ; jeton CSRF exigé
    sel = {"album": "Été 2026", "photos": ["20260702-100000_film.mp4", "../../config/auth.json"]}
    assert a.post("/export.zip", data=sel).status_code == 403
    with a.session_transaction() as sess:
        sel["csrf"] = sess["csrf"]
    r = a.post("/export.zip", data=sel)
    assert r.status_code == 200 and "selection" in r.headers["Content-Disposition"]
    assert zipfile.ZipFile(io.BytesIO(r.data)).namelist() == ["Été 2026/20260702-100000_film.mp4"]
    assert a.post("/export.zip", data={"album": "Noël", "csrf": sel["csrf"]}).status_code == 400
    assert m.post("/export.zip", data=sel).status_code in (302, 403)
    assert "exportSel()" in a.get("/?album=Noël").get_data(as_text=True)
    assert a.get("/export.zip?album=Inconnu").status_code == 404
    assert a.get("/export.zip?album=../config").status_code == 404
    print("ok export")


if __name__ == "__main__":
    try:
        test_boot_conf()
        test_wifi_multi()
        test_fichiers_systeme()
        test_compose()
        test_ap_banner()
        test_playlist()
        test_pair()
        test_slideshow_run()
        test_veille_heure_incertaine()
        test_web()
        test_users()
        test_invite()
        test_guest_albums()
        test_heure_date()
        test_update()
        test_export()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("TOUS LES TESTS PASSENT")
