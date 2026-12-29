from contextlib import closing
import json
from pathlib import Path
import tempfile
import unittest

from backup_db import backup_database
from cloud import create_public_app
from sources import News
from storage import Store

SOURCE = {"id": "ananta-site", "label": "ANANTA rasmiy sayti"}
SITE_ORIGIN = "https://ananta.example.invalid"


def feed_request(app, path, origin="", method="GET"):
    result = {}

    def started(status, headers):
        result["status"] = status
        result["headers"] = dict(headers)

    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "HTTP_ORIGIN": origin}
    result["body"] = b"".join(app(environ, started))
    return result


class CloudTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "news.db"
        self.store = Store(self.database)
        self.addCleanup(self.store.db.close)

    def draft(self, name, game="ananta"):
        item = News(f"https://example.invalid/{name}", name, "Qisqa matn", None)
        row_id, _ = self.store.ingest(game, SOURCE, item, draft_text=f"{name}\n\nQisqa matn")
        return row_id

    def test_public_feed_contains_only_site_publications(self):
        posted = self.draft("Saytga uzatilgan")
        pending = self.draft("Kutilayotgan qoralama")
        other = self.draft("Boshqa o‘yin", game="other")
        website_only = self.draft("Sayt tahririyatining alohida yozuvi")
        self.store.change(posted, "pending", "posted", 8, mirror_to_site=True)
        self.store.change(pending, "pending", "uncertain", mirror_to_site=True)
        self.store.change(other, "pending", "posted", 9, mirror_to_site=True)
        self.store.site_publish(website_only, "Sayt tahririyatining alohida yozuvi\n\nQisqa matn")
        app = create_public_app(self.database, True, SITE_ORIGIN)
        response = feed_request(app, "/news.json", SITE_ORIGIN)
        self.assertEqual(response["status"], "200 OK")
        self.assertEqual(response["headers"]["Access-Control-Allow-Origin"], SITE_ORIGIN)
        self.assertEqual([x["title"] for x in json.loads(response["body"])["posts"]], ["Saytga uzatilgan"])
        self.assertNotIn("Access-Control-Allow-Origin", feed_request(app, "/news.json", "https://other.invalid")["headers"])
        self.assertEqual(feed_request(app, "/admin")["status"], "404 Not Found")
        self.assertEqual(feed_request(app, "/news.json", method="POST")["status"], "405 Method Not Allowed")
        self.store.site_hide(posted)
        self.assertEqual(json.loads(feed_request(app, "/news.json")["body"])["posts"], [])

    def test_mirror_preserves_site_edit_and_requires_delivery_confirmation(self):
        story = self.draft("Maqola")
        self.assertTrue(self.store.site_publish(story, "Maqola\n\nQisqa matn"))
        self.assertTrue(self.store.edit_review(story, "Maqola\n\nQisqa matn", "Faqat Telegram uchun"))
        self.store.change(story, "pending", "uncertain")
        self.store.change(story, "uncertain", "posted", mirror_to_site=True)
        self.assertEqual(self.store.site_rows("ananta")[0]["body"], "Maqola\n\nQisqa matn")
        self.assertEqual(self.store.mirrored_site_rows("ananta")[0]["body"], "Faqat Telegram uchun")

    def test_setup_mode_allows_health_check_before_restore(self):
        app = create_public_app(self.root / "absent.db", False, "")
        self.assertEqual(json.loads(feed_request(app, "/healthz")["body"])["startup_mode"], "setup")
        self.assertEqual(feed_request(app, "/news.json")["status"], "503 Service Unavailable")
        self.assertEqual(feed_request(app, "/healthz", method="HEAD")["body"], b"")

    def test_backup_copies_committed_wal_and_preserves_existing_destination(self):
        story = self.draft("Saqlanadigan xabar")
        self.store.set_automatic_override("ananta", True)
        self.store.change(story, "pending", "posted", 42, mirror_to_site=True)
        target = self.root / "backups" / "news.db"
        backup_database(self.database, target)
        copy = Store(target, read_only=True)
        with closing(copy.db):
            self.assertTrue(copy.automatic_override("ananta"))
            self.assertEqual(copy.get(story)["channel_message"], 42)
            self.assertEqual(len(copy.site_rows()), 1)
        with self.assertRaises(FileExistsError):
            backup_database(self.database, target)
