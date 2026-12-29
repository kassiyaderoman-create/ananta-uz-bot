from contextlib import closing
from http.cookiejar import CookieJar
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

from bot import MANUAL_SOURCE, settings
from sources import News
from storage import Store
from studio import StudioServer, export_public


class StudioTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db_path = self.root / "news.db"
        Store(self.db_path).db.close()
        self.server = StudioServer(("127.0.0.1", 0), settings(), self.db_path, "test-password")
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.worker = Thread(target=self.server.serve_forever)
        self.worker.start()
        self.addCleanup(self.close_server)
        self.http = build_opener(HTTPCookieProcessor(CookieJar()))

    def close_server(self):
        self.server.shutdown()
        self.worker.join()
        self.server.server_close()

    def request(self, path, data=None, headers=None):
        content = None if data is None else json.dumps(data).encode()
        defaults = {} if content is None else {"Content-Type": "application/json", "X-Studio-Request": "1"}
        req = Request(self.base + path, content, {**defaults, **(headers or {})})
        try:
            response = self.http.open(req, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.loads(response.read())

    def login(self):
        self.assertEqual(self.request("/api/studio/login", {"password": "test-password"})[0], 200)

    def test_only_authenticated_browser_can_read_drafts(self):
        self.assertEqual(self.request("/api/studio/posts")[0], 401)
        self.assertEqual(self.request("/api/studio/login", {"password": "test-password"},
                                      {"Origin": "https://other.invalid"})[0], 400)
        self.login()
        self.assertEqual(self.request("/api/studio/posts")[0], 200)
        self.assertEqual(self.request("/api/studio/logout", {})[0], 200)
        self.assertEqual(self.request("/api/studio/posts")[0], 401)

    def test_edit_snapshot_and_export(self):
        self.login()
        status, result = self.request("/api/studio/new", {
            "game": "ananta", "title": "Sinov yangiligi", "body": "Birinchi matn.",
            "url": "https://www.anantagame.com/news/test.html",
        })
        self.assertEqual(status, 201)
        route = f"/api/studio/posts/{result['id']}"
        draft = "Sinov yangiligi\n\nBirinchi matn."
        self.assertEqual(self.request("/assets/news.json")[1]["posts"], [])
        self.assertEqual(self.request(route + "/site", {"previous": "Eski matn"})[0], 409)
        self.assertEqual(self.request(route + "/site", {"previous": draft})[0], 200)
        self.assertEqual(self.request("/assets/news.json")[1]["posts"][0]["body"], "Birinchi matn.")
        self.assertEqual(self.request(route + "/edit", {"draft": "Sinov yangiligi\n\nYangi matn.",
                                                         "previous": draft})[0], 200)
        self.assertEqual(self.request("/assets/news.json")[1]["posts"][0]["body"], "Birinchi matn.")
        self.assertIn("YouTube Shorts", self.request(route + "/formats", {})[1]["text"])
        self.assertIn("Sinov yangiligi", self.request("/api/studio/digest", {})[1]["text"])
        store = Store(self.db_path)
        with closing(store.db):
            export_public(store, self.root / "dist")
        destination = self.root / "dist"
        self.assertTrue((destination / "index.html").is_file())
        self.assertTrue((destination / "assets/ananta-hero.webp").is_file())
        self.assertFalse((destination / "admin.html").exists())
        self.assertFalse((destination / "assets/studio.js").exists())
        self.assertIn("Birinchi matn.", (destination / "assets/news.json").read_text(encoding="utf-8"))
        self.assertEqual(self.request(route + "/hide", {})[0], 200)
        self.assertEqual(self.request("/assets/news.json")[1]["posts"], [])

    def test_in_progress_delivery_is_not_replayed(self):
        store = Store(self.db_path)
        with closing(store.db):
            new_id, _ = store.ingest("ananta", MANUAL_SOURCE,
                                     News("https://example.com/new", "New announcement", "Draft", None),
                                     draft_text="Tayyor matn")
            self.assertTrue(store.claim_delivery(store.get(new_id)))
            store.restart()
            self.assertEqual(store.get(new_id)["state"], "sending")
            with store.db:
                store.db.execute("UPDATE telegram_attempts SET started_at=? WHERE story=?",
                                 (int(time.time()) - 61, new_id))
            store.restart()
            self.assertEqual(store.get(new_id)["state"], "uncertain")


if __name__ == "__main__":
    unittest.main()
