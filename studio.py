import argparse
from contextlib import closing
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import time
from urllib.parse import urlsplit

from bot import MANUAL_SOURCE, ROOT, NewsBot, Telegram, load_env, settings
from editor import social_drafts
from sources import News, canonical_url, compact
from storage import Store


SITE = ROOT / "site"
PUBLIC_ASSETS = {
    "home.css", "home.js", "fonts.css", "ananta-hero.webp", "ananta-city.webp", "ananta-lingyun.webp",
    "barlow-bold.woff", "barlow-italic.woff", "dm-sans.woff", "dm-sans-bold.woff",
    "Barlow-OFL.txt", "DM-Sans-OFL.txt"
}
ADMIN_ASSETS = {"studio.css", "studio.js"}
PUBLIC_GAME = "ananta"
COOKIE_NAME = "ananta_studio"
SESSION_SECONDS = 8 * 60 * 60
CSP = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; " \
      "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"


def db_path():
    path = ROOT / os.getenv("DB_PATH", "data/news.db")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def json_bytes(data):
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def split_draft(text):
    title, _, body = text.strip().partition("\n")
    return title.strip(), body.strip()


def public_news(store, *, mirrored_only=False):
    posts = []
    rows = store.mirrored_site_rows(PUBLIC_GAME) if mirrored_only else store.site_rows(PUBLIC_GAME)
    for row in rows:
        title, body = split_draft(row["body"])
        refs = [{"label": item["label"], "url": item["url"]} for item in store.evidence(row["id"])[:4]]
        posts.append({"id": row["id"], "title": title, "body": body, "date": row["published_at"], "sources": refs})
    return {"posts": posts}


def export_public(store, target):
    target = target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    assets = target / "assets"
    assets.mkdir(exist_ok=True)
    shutil.copyfile(SITE / "index.html", target / "index.html")
    for name in PUBLIC_ASSETS:
        shutil.copyfile(SITE / "assets" / name, assets / name)
    (assets / "news.json").write_bytes(json_bytes(public_news(store)))


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, config, path, password):
        super().__init__(address, StudioHandler)
        self.config = config
        self.db_path = path
        self.password = password.encode("utf-8")
        self.sessions = {}
        self.login_after = 0


class StudioHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        return

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def send_content(self, status, content, mime, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def send_json(self, status, data, headers=None):
        self.send_content(status, json_bytes(data), "application/json; charset=utf-8", headers)

    def error_json(self, status, message):
        self.send_json(status, {"error": message})

    def send_file(self, path):
        if not path.is_file():
            self.error_json(404, "Fayl topilmadi.")
            return
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix in {".html", ".js", ".css"}:
            mime += "; charset=utf-8"
        self.send_content(200, path.read_bytes(), mime)

    def local_request(self):
        port = self.server.server_port
        okay = {f"127.0.0.1:{port}", f"localhost:{port}"}
        return self.headers.get("Host", "").lower() in okay

    def session_token(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            return ""
        session = cookie.get(COOKIE_NAME)
        return session.value if session else ""

    def authenticated(self):
        return self.server.sessions.get(self.session_token(), 0) > time.monotonic()

    def authorize(self):
        if self.authenticated():
            return True
        self.error_json(401, "Panelga kirish uchun parol kerak.")
        return False

    def login(self, data):
        if not self.server.password:
            self.error_json(503, ".env faylida STUDIO_PASSWORD qiymatini kiriting va panelni qayta oching.")
            return
        now = time.monotonic()
        if now < self.server.login_after:
            self.error_json(429, "Bir soniyadan keyin qayta urinib ko‘ring.")
            return
        password = data.get("password", "")
        if not isinstance(password, str) or not secrets.compare_digest(password.encode("utf-8"), self.server.password):
            self.server.login_after = now + 1
            self.error_json(401, "Parol mos kelmadi.")
            return
        self.server.sessions = {key: expiry for key, expiry in self.server.sessions.items() if expiry > now}
        token = secrets.token_urlsafe(32)
        self.server.sessions[token] = now + SESSION_SECONDS
        cookie = f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_SECONDS}"
        self.send_json(200, {"ok": True}, {"Set-Cookie": cookie})

    def read_json(self):
        if self.headers.get_content_type() != "application/json" or self.headers.get("X-Studio-Request") != "1":
            raise ValueError("Panel so‘rovi kutilgan formatda kelmadi.")
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + self.headers["Host"]:
            raise ValueError("So‘rov panel manzilidan kelmadi.")
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size <= 16000:
            raise ValueError("So‘rov hajmi chegaradan tashqarida.")
        data = json.loads(self.rfile.read(size))
        if not isinstance(data, dict):
            raise ValueError("So‘rov formati noto‘g‘ri.")
        return data

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.local_request():
            self.error_json(403, "Panel kompyuterning mahalliy manzilida ishlaydi.")
            return
        path = urlsplit(self.path).path
        if path == "/":
            self.send_file(SITE / "index.html")
        elif path == "/admin":
            self.send_file(SITE / "admin.html")
        elif path == "/assets/news.json":
            store = Store(self.server.db_path)
            with closing(store.db):
                self.send_json(200, public_news(store))
        elif path.startswith("/assets/") and path.removeprefix("/assets/") in PUBLIC_ASSETS | ADMIN_ASSETS:
            self.send_file(SITE / path.lstrip("/"))
        elif path == "/api/studio/session":
            self.send_json(200, {"authenticated": self.authenticated(), "configured": bool(self.server.password)})
        elif path == "/api/studio/posts":
            if self.authorize():
                store = Store(self.server.db_path)
                with closing(store.db):
                    store.restart()
                    self.send_json(200, self.panel_data(store))
        else:
            self.error_json(404, "Sahifa topilmadi.")

    def do_POST(self):
        if not self.local_request():
            self.error_json(403, "Bu manzilga kirish yopiq.")
            return
        path = urlsplit(self.path).path
        try:
            data = self.read_json()
            if path == "/api/studio/login":
                self.login(data)
                return
            if not self.authorize():
                return
            if path == "/api/studio/logout":
                self.server.sessions.pop(self.session_token(), None)
                self.send_json(200, {"ok": True}, {"Set-Cookie":
                    f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})
                return
            store = Store(self.server.db_path)
            with closing(store.db):
                self.dispatch(path, data, store)
        except (ValueError, KeyError) as error:
            message = str(error) if isinstance(error, ValueError) and not isinstance(error, json.JSONDecodeError) else ""
            self.error_json(400, message or "Maydonlarni tekshirib qayta urinib ko‘ring.")
        except sqlite3.Error:
            self.error_json(503, "Ma’lumotlar bazasi band. Birozdan keyin qayta urinib ko‘ring.")

    def panel_data(self, store):
        games = {key: {"name": game["name"], "telegram": bool(game["telegram_channel"])}
                 for key, game in self.server.config["games"].items()}
        rows = [dict(row) for row in store.editorial_rows()]
        for row in rows:
            row["sources"] = [{"url": entry["url"], "label": entry["label"]}
                              for entry in store.evidence(row["id"])[:4]]
        return {"games": games, "posts": rows}

    def dispatch(self, path, data, store):
        if path == "/api/studio/new":
            self.new_post(data, store)
            return
        if path == "/api/studio/digest":
            self.digest(data, store)
            return
        action = re.fullmatch(r"/api/studio/posts/([0-9]{1,12})/(edit|site|hide|telegram|formats|skip)", path)
        if not action:
            self.error_json(404, "Amal topilmadi.")
            return
        row = store.get(int(action[1]))
        if not row:
            self.error_json(404, "Qoralama topilmadi.")
            return
        result = self.post_action(action[2], row, data, store)
        if result is not None:
            self.send_json(200, result)

    def new_post(self, data, store):
        game = data.get("game")
        if not isinstance(game, str) or game not in self.server.config["games"]:
            raise ValueError("O‘yinni tanlang.")
        fields = [data.get(key) for key in ("title", "body", "url")]
        if not all(isinstance(value, str) for value in fields):
            raise ValueError("Sarlavha, matn va manba havolasini kiriting.")
        title, body, url = (value.strip() for value in fields)
        if not 1 <= len(title) <= 140 or not 1 <= len(body) <= 1400:
            raise ValueError("Sarlavha va matnni kiriting. Matn 1400 belgigacha bo‘lsin.")
        if not url.startswith("https://") or len(url) > 450:
            raise ValueError("Asl manbaning HTTPS havolasini kiriting.")
        draft = f"{compact(title, 140)}\n\n{body}"
        item = News(canonical_url(url), title, body, None)
        row_id, created = store.ingest(game, MANUAL_SOURCE, item, draft_text=draft)
        if not created:
            self.error_json(409, f"Bu xabar #{row_id} yozuvida bor.")
            return
        self.send_json(201, {"id": row_id, "message": "Qoralama saqlandi."})

    def digest(self, data, store):
        game = data.get("game") or None
        if game is not None and (not isinstance(game, str) or game not in self.server.config["games"]):
            raise ValueError("O‘yin topilmadi.")
        rows = store.digest_rows(int(time.time()) - 7 * 86400, game)
        lines = []
        for row in rows:
            title, _ = split_draft(row["body"])
            sources = store.evidence(row["id"])
            game_name = self.server.config["games"].get(row["game"], {}).get("name", row["game"])
            link = f"\n{sources[0]['url']}" if sources else ""
            lines.append(f"• {game_name} — {compact(title, 130)}{link}")
        message = "Hafta yakuni\n\n" + "\n\n".join(lines) if lines else "Oxirgi 7 kunda nashr qilingan yangilik yo‘q."
        self.send_json(200, {"text": message})

    def post_action(self, action, row, data, store):
        row_id = row["id"]
        if action == "formats":
            if not row["draft"]:
                raise ValueError("Qoralama hali tayyorlanmagan.")
            game = self.server.config["games"].get(row["game"], {}).get("name", row["game"])
            evidence = store.evidence(row_id)
            title, body = split_draft(row["draft"])
            words = (body or title).split()
            narration = " ".join(words[:68])
            if len(words) > 68:
                punctuation = max(narration.rfind(". "), narration.rfind("! "), narration.rfind("? "))
                narration = narration[:punctuation + 1] if punctuation > 0 else narration + "…"
            text = f"Yangilanish 30 soniyada\n{title}\n{narration}\n\n" + social_drafts(game, row["draft"], evidence)
            return {"text": text}
        if action == "edit":
            draft = data.get("draft")
            if not isinstance(draft, str) or not 1 <= len(draft.strip()) <= 1600:
                raise ValueError("Matn 1–1600 belgidan iborat bo‘lsin.")
            previous = data.get("previous")
            if not isinstance(previous, str) or not store.edit_review(row_id, previous, draft.strip()):
                self.error_json(409, "Qoralama o‘zgargan yoki tasdiqlangan. Ro‘yxatni yangilang.")
                return None
            return {"message": "O‘zgarishlar saqlandi."}
        if action == "site":
            if row["game"] != PUBLIC_GAME:
                raise ValueError("Ochiq sayt hozir ANANTA yangiliklarini ko‘rsatadi.")
            previous = data.get("previous")
            if not isinstance(previous, str) or not store.site_publish(row_id, previous):
                self.error_json(409, "Qoralama o‘zgargan. Joriy matnni tekshiring va qayta urinib ko‘ring.")
                return None
            return {"message": "Yangilik ANANTA UZ saytiga chiqdi."}
        if action == "hide":
            store.site_hide(row_id)
            return {"message": "Yangilik saytdan yashirildi."}
        if action == "skip":
            if not store.change(row_id, "pending", "skipped"):
                self.error_json(409, "Qoralama holati o‘zgargan.")
                return None
            return {"message": "Qoralama o‘tkazib yuborildi."}
        try:
            telegram = Telegram(os.getenv("TELEGRAM_BOT_TOKEN", ""))
        except ValueError:
            self.error_json(409, "Telegram bot tokeni .env fayliga kiritilmagan.")
            return None
        try:
            worker = NewsBot(self.server.config, store, telegram, int(os.getenv("TELEGRAM_ADMIN_ID") or 0))
        except ValueError:
            self.error_json(409, "TELEGRAM_ADMIN_ID raqam bo‘lishi kerak.")
            return None
        if not self.server.config["games"].get(row["game"], {}).get("telegram_channel"):
            self.error_json(409, "Bu o‘yin uchun Telegram kanalini settings.json faylida kiriting.")
            return None
        previous = data.get("previous")
        if not isinstance(previous, str) or not previous:
            raise ValueError("Qoralama matnini qayta ochib tekshiring.")
        return {"message": worker.publish(row_id, expected_draft=previous)}


def main():
    parser = argparse.ArgumentParser(description="ANANTA UZ tahririyat paneli")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--export", type=Path, help="Ochiq saytni statik papkaga chiqarish")
    args = parser.parse_args()
    load_env()
    config = settings()
    path = db_path()
    Store(path).db.close()
    if args.export:
        store = Store(path)
        with closing(store.db):
            export_public(store, args.export)
        print(f"Ochiq sayt tayyor — {args.export.resolve()}")
        return
    with StudioServer(("127.0.0.1", args.port), config, path, os.getenv("STUDIO_PASSWORD", "")) as server:
        print(f"Sayt — http://127.0.0.1:{server.server_port}", flush=True)
        print(f"Tahririyat — http://127.0.0.1:{server.server_port}/admin", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nPanel to‘xtatildi.")


if __name__ == "__main__":
    main()
