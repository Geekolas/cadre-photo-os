"""Tests hors ligne de la réception de photos par Telegram (faux serveur) et e-mail (faux IMAP)."""
import email.message
import io
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
os.environ["CADRE_DATA"] = os.path.join(TMP, "data")
os.environ["CADRE_RUN"] = os.path.join(TMP, "run")
sys.path.insert(0, os.path.join(ROOT, "rootfs/opt/cadre"))
sys.path.insert(0, os.path.join(ROOT, "rootfs/opt/cadre/web"))

from PIL import Image  # noqa: E402


def jpeg_bytes(w, h, color=(200, 30, 30)):
    im = Image.new("RGB", (w, h), color)
    for x in range(0, w, 7):  # du détail, pour que le JPEG ne soit pas minuscule
        im.paste(((x * 13) % 255, (x * 7) % 255, 90), (x, 0, x + 3, h))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=95)
    return b.getvalue()


# --------------------------------------------------------------------------
# Faux serveur Telegram
# --------------------------------------------------------------------------
TOKEN = "123456:ABCdef"
TG = {"updates": [], "sent": [], "files": {}}


class FakeTelegram(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        prefix = "/file/bot%s/photos/" % TOKEN
        fid = self.path[len(prefix):-4] if self.path.startswith(prefix) else None
        if fid in TG["files"]:
            b = TG["files"][fid]
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        q = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}
        tok, _, method = self.path[4:].partition("/")
        if tok != TOKEN:
            return self._json({"ok": False, "error_code": 401, "description": "Unauthorized"}, 401)
        if method == "getMe":
            return self._json({"ok": True, "result": {"username": "CadreDeMamieBot"}})
        if method == "deleteWebhook":
            return self._json({"ok": True, "result": True})
        if method == "getUpdates":
            off = int(q.get("offset", 0))
            return self._json({"ok": True, "result": [u for u in TG["updates"] if u["update_id"] >= off]})
        if method == "getFile":
            return self._json({"ok": True, "result": {"file_id": q["file_id"], "file_size": 1000,
                                                      "file_path": "photos/%s.jpg" % q["file_id"]}})
        if method == "sendMessage":
            TG["sent"].append((q["chat_id"], q["text"]))
            return self._json({"ok": True, "result": {}})
        self._json({"ok": False, "error_code": 404, "description": "Not Found"}, 404)


srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeTelegram)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["CADRE_TELEGRAM_API"] = "http://127.0.0.1:%d" % srv.server_port

import cadre_common as cc  # noqa: E402
import app as webapp  # noqa: E402
import recevoir  # noqa: E402

recevoir.set_importer(webapp._import_received, webapp._notify_received)


def admin_client():
    c = webapp.app.test_client()
    if not webapp.has_password():
        c.post("/premier-demarrage", data={"name": "Nicolas", "p1": "secret1", "p2": "secret1"})
    else:
        c.post("/connexion", data={"name": "Nicolas", "p": "secret1"})
    c.get("/")
    with c.session_transaction() as sess:
        tok = sess["csrf"]
    return c, {"X-Csrf": tok}


def msg(uid, mid, **kw):
    m = {"message_id": mid, "from": {"id": uid, "first_name": "Mamie", "username": "mamie"},
         "chat": {"id": uid, "type": "private"}}
    m.update(kw)
    return {"update_id": mid, "message": m}


def test_caption():
    assert cc.caption_from_name("20261203-101500_IMG_1.jpg") == "03/12/2026"
    assert cc.caption_from_name("20261203-101500_~Noël chez Mamie.jpg") == "Noël chez Mamie · 03/12/2026"
    assert cc.caption_from_name("20261203-101500_~Noël chez Mamie-2.jpg") == "Noël chez Mamie · 03/12/2026"
    assert cc.caption_from_name("20261203-101500_~.jpg") == "03/12/2026"
    assert recevoir.clean_subject("Fwd: TR: Re:  Les  petits ") == "Les petits"
    assert recevoir.imap_server({"address": "cadre.mamie@gmail.com"}) == "imap.gmail.com"
    assert recevoir.imap_server({"address": "x@exemple.org"}) == "imap.exemple.org"
    assert recevoir.imap_server({"address": "x@orange.fr", "server": " mail.perso.fr "}) == "mail.perso.fr"
    assert recevoir.is_allowed_address("mamie.dupont+cadre@orange.fr")
    assert not recevoir.is_allowed_address("x\"onclick=1@a.fr")
    print("ok légendes")


def test_telegram():
    c, H = admin_client()
    r = c.post("/api/recevoir", json={"action": "telegram", "token": "faux"}, headers=H)
    assert r.status_code == 400
    r = c.post("/api/recevoir", json={"action": "telegram", "token": " " + TOKEN + " "}, headers=H)
    assert r.status_code == 200 and r.get_json()["bot"] == "CadreDeMamieBot", r.data
    assert c.get("/systeme").status_code == 200
    assert TOKEN not in c.get("/systeme").get_data(as_text=True)  # le secret ne revient jamais

    # une inconnue écrit au bot : demande en attente, rien n'est ajouté
    TG["files"]["big"] = jpeg_bytes(1280, 960)
    TG["updates"] = [msg(42, 1, text="/start"),
                     msg(42, 2, photo=[{"file_id": "small", "width": 90, "height": 60},
                                       {"file_id": "big", "width": 1280, "height": 960}])]
    assert recevoir.tg_poll_once(timeout=0)
    pend = recevoir.load()["telegram"]["pending"]
    assert list(pend) == ["42"] and pend["42"]["name"] == "Mamie" and pend["42"]["detail"] == "@mamie"
    assert TG["sent"] and TG["sent"][0][0] == "42" and "demande" in TG["sent"][0][1]
    assert cc.list_photos(cc.DEFAULT_ALBUM) == []
    assert recevoir.load()["telegram"]["offset"] == 3
    page = c.get("/systeme").get_data(as_text=True)
    assert "Demandes en attente" in page and "@mamie" in page

    # un membre de la famille non-administrateur ne peut rien changer
    r = c.post("/api/users", json={"action": "add", "name": "Léa", "password": "secret2"}, headers=H)
    assert r.status_code == 200
    m = webapp.app.test_client()
    m.post("/connexion", data={"name": "Léa", "p": "secret2"})
    m.get("/")
    with m.session_transaction() as sess:
        mt = {"X-Csrf": sess["csrf"]}
    assert m.post("/api/recevoir", json={"action": "allow", "canal": "telegram", "id": "42"}, headers=mt).status_code == 403

    # acceptée, rattachée au compte de Léa
    r = c.post("/api/recevoir", json={"action": "allow", "canal": "telegram", "id": "42", "account": "léa"}, headers=H)
    assert r.status_code == 200, r.data
    t = recevoir.load()["telegram"]
    assert t["pending"] == {} and t["allowed"]["42"] == {"name": "Mamie", "account": "léa"}
    assert c.post("/api/recevoir", json={"action": "allow", "canal": "telegram", "id": "999"}, headers=H).status_code == 404

    # elle envoie deux photos d'un coup (dont une sans compression) avec une légende
    TG["files"]["doc"] = jpeg_bytes(1000, 1500)
    TG["sent"].clear()
    TG["updates"] = [msg(42, 3, media_group_id="g1", caption="Le gâteau 🎂",
                         photo=[{"file_id": "big", "width": 1280, "height": 960}]),
                     msg(42, 4, media_group_id="g1",
                         document={"file_id": "doc", "file_name": "IMG_2001.JPG", "mime_type": "image/jpeg"}),
                     msg(42, 5, text="coucou")]
    recevoir.tg_poll_once(timeout=0)
    photos = cc.list_photos(cc.DEFAULT_ALBUM)
    assert len(photos) == 2, photos
    cap = [p for p in photos if "~" in p]
    assert cap and cc.caption_from_name(cap[0]).startswith("Le gâteau"), photos
    o = webapp.owners()
    assert all(o[cc.DEFAULT_ALBUM + "/" + p] == "léa" for p in photos)  # Léa peut les gérer
    assert [t for _, t in TG["sent"]].count("📷 Merci, c'est sur le cadre !") == 1  # une réponse par envoi
    assert any("légende" in t for _, t in TG["sent"])  # aide en réponse au texte
    assert open(cc.CMD_FILE).read().startswith("show:")  # affichée tout de suite

    # sans compte associé : le nom de la personne apparaît comme auteur
    c.post("/api/recevoir", json={"action": "allow", "canal": "telegram", "id": "42", "name": "Mamie Jo"}, headers=H)
    TG["updates"] = [msg(42, 6, photo=[{"file_id": "big", "width": 1280, "height": 960}])]
    recevoir.tg_poll_once(timeout=0)
    o = webapp.owners()
    assert sorted(o.values()).count("recu:Mamie Jo") == 1
    assert "Mamie Jo" in c.get("/").get_data(as_text=True)

    # retirée : ses nouveaux messages redeviennent une demande
    c.post("/api/recevoir", json={"action": "remove", "canal": "telegram", "id": "42"}, headers=H)
    TG["updates"] = [msg(42, 7, photo=[{"file_id": "big", "width": 1280, "height": 960}])]
    recevoir.tg_poll_once(timeout=0)
    assert len(cc.list_photos(cc.DEFAULT_ALBUM)) == 3 and "42" in recevoir.load()["telegram"]["pending"]

    # désactiver : le jeton est effacé
    c.post("/api/recevoir", json={"action": "telegram", "token": ""}, headers=H)
    assert not recevoir.load()["telegram"].get("token")
    assert recevoir.tg_poll_once() is False
    print("ok telegram")


# --------------------------------------------------------------------------
# Fausse boîte IMAP
# --------------------------------------------------------------------------
BOX = {"msgs": {}, "seen": set(), "validity": b"777", "logins": []}


class FakeIMAP:
    def __init__(self, host, port, timeout=None):
        assert host == "imap.gmail.com" and port == 993

    def login(self, user, pwd):
        BOX["logins"].append((user, pwd))
        if pwd != "abcdefghijklmnop":
            import imaplib
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")

    def select(self, box):
        return "OK", [str(len(BOX["msgs"])).encode()]

    def response(self, code):
        return code, [BOX["validity"]]

    def uid(self, cmd, *args):
        if cmd == "search":
            crit = args[1]
            if crit.startswith("UID "):
                lo = int(crit[4:].split(":")[0])
                ids = [u for u in BOX["msgs"] if u >= lo] or [max(BOX["msgs"] or [0])]
            else:
                ids = list(BOX["msgs"])
            return "OK", [" ".join(str(u) for u in sorted(ids) if u).encode()]
        if cmd == "fetch":
            u = int(args[0])
            raw = BOX["msgs"][u]
            if "SIZE" in args[1]:
                return "OK", [b"1 (UID %d RFC822.SIZE %d)" % (u, len(raw))]
            return "OK", [(b"1 (UID %d BODY[] {%d}" % (u, len(raw)), raw), b")"]
        if cmd == "store":
            BOX["seen"].add(int(args[0]))
            return "OK", [b""]
        raise AssertionError(cmd)

    def logout(self):
        pass


def mail(frm, subject, images=(), inline=None, auth=None):
    m = email.message.EmailMessage()
    m["From"] = frm
    m["To"] = "cadre.mamie@gmail.com"
    m["Subject"] = subject
    if auth:
        m["Authentication-Results"] = auth
    m.set_content("Bisous !")
    if inline:
        m.add_alternative('<p>Bisous <img src="cid:p1"></p>', subtype="html")
        m.get_payload()[1].add_related(inline, maintype="image", subtype="jpeg", cid="<p1>")
    for i, data in enumerate(images):
        m.add_attachment(data, maintype="image", subtype="jpeg", filename="IMG_%d.jpg" % i)
    return m.as_bytes()


def test_mail():
    recevoir.IMAP = FakeIMAP
    c, H = admin_client()
    os.makedirs(os.path.join(cc.PHOTOS_DIR, "Famille"), exist_ok=True)
    assert c.post("/api/recevoir", json={"action": "options", "album": "Inconnu"}, headers=H).status_code == 400
    r = c.post("/api/recevoir", json={"action": "options", "album": "Famille", "show_now": False}, headers=H)
    assert r.status_code == 200
    assert c.post("/api/recevoir", json={"action": "mail", "address": "pas-une-adresse", "password": "x"},
                  headers=H).status_code == 400
    r = c.post("/api/recevoir", json={"action": "mail", "address": "Cadre.Mamie@gmail.com",
                                      "password": "abcd efgh ijkl mnop"}, headers=H)
    assert r.status_code == 200, r.data
    assert "abcd" not in c.get("/systeme").get_data(as_text=True)
    # le mot de passe peut rester vide pour garder l'actuel
    assert c.post("/api/recevoir", json={"action": "mail", "address": "cadre.mamie@gmail.com", "password": ""},
                  headers=H).status_code == 200
    assert recevoir.load()["mail"]["password"] == "abcd efgh ijkl mnop"
    r = c.post("/api/recevoir", json={"action": "allow", "canal": "mail", "id": "Papy@Orange.fr", "name": "Papy"},
               headers=H)
    assert r.status_code == 200

    photo, small = jpeg_bytes(1600, 1200), jpeg_bytes(40, 40)
    BOX["msgs"] = {
        3: mail("Papy <papy@orange.fr>", "Fwd: Les vacances", images=[photo, small], inline=jpeg_bytes(900, 1200)),
        4: mail("Pub <promo@magasin.fr>", "Soldes", images=[photo]),
        5: mail("Papy <papy@orange.fr>", "Faux", images=[photo], auth="mx.google.com; dmarc=fail"),
        6: mail("Papy <papy@orange.fr>", "Rien", images=[]),
    }
    assert recevoir.mail_check_once() == 2  # pièce jointe + image dans le texte, pas le logo
    assert BOX["logins"][-1] == ("cadre.mamie@gmail.com", "abcdefghijklmnop")  # espaces retirés pour Gmail
    photos = cc.list_photos("Famille")
    assert len(photos) == 2 and all(cc.caption_from_name(p).startswith("Les vacances") for p in photos), photos
    assert all(webapp.owners()["Famille/" + p] == "recu:Papy" for p in photos)
    assert BOX["seen"] == {3, 6}
    assert list(recevoir.load()["mail"]["pending"]) == ["promo@magasin.fr"]  # l'usurpation n'est pas proposée
    assert open(cc.CMD_FILE).read() == "reload"  # affichage immédiat désactivé
    page = c.get("/systeme").get_data(as_text=True)
    assert "E-mails ignorés récemment" in page and "promo@magasin.fr" in page

    # relève suivante : rien de nouveau, puis un nouveau message seulement
    assert recevoir.mail_check_once() == 0
    BOX["msgs"][7] = mail("papy@orange.fr", "", images=[photo])
    assert recevoir.mail_check_once() == 1
    assert len(cc.list_photos("Famille")) == 3

    # boîte vidée et recréée (UIDVALIDITY différent) : on repart des messages récents
    BOX["validity"] = b"778"
    BOX["msgs"] = {1: mail("papy@orange.fr", "Encore", images=[photo])}
    assert recevoir.mail_check_once() == 1

    # mauvais mot de passe
    recevoir.update(lambda d: d["mail"].__setitem__("password", "faux"))
    try:
        recevoir.mail_check_once()
        raise AssertionError("connexion acceptée")
    except recevoir.imaplib.IMAP4.error:
        pass
    assert "mot de passe d'application" in recevoir.mail_test("cadre.mamie@gmail.com", "faux")
    assert recevoir.mail_test("cadre.mamie@gmail.com", "abcdefghijklmnop") is None
    c.post("/api/recevoir", json={"action": "mail", "address": ""}, headers=H)
    assert recevoir.mail_check_once() is None
    assert "papy@orange.fr" in recevoir.load()["mail"]["allowed"]  # la liste est conservée
    print("ok e-mail")


if __name__ == "__main__":
    try:
        test_caption()
        test_telegram()
        test_mail()
    finally:
        srv.shutdown()
        shutil.rmtree(TMP, ignore_errors=True)
    print("TOUS LES TESTS PASSENT")
