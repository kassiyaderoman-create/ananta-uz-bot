from contextlib import redirect_stdout
from io import StringIO
import os
import socket
import sys
import time
import unittest
from unittest.mock import patch
from urllib.error import URLError

from bot import MANUAL_SOURCE, NewsBot, Telegram, main
from editor import social_drafts, telegram_post
from sources import NetworkReadError, News, NewsCards, canonical_url, parse_feed, parse_steam, read_url
from storage import Store


SITE = {"id": "site", "label": "Rasmiy sayt"}
VIDEO = {"id": "video", "label": "Rasmiy YouTube"}
URL = "https://example.com/ananta"
VIDEO_URL = "https://www.youtube.com/watch?v=VnFwQQD3z1U"


class TelegramMock:
    def __init__(self):
        self.sent = []
        self.media_sent = []
        self.fail_publish = False
        self.reject_photo = False

    def message(self, chat, text, buttons=None, *, html=False):
        self.sent.append((chat, text, buttons))
        if self.fail_publish and chat == "@test_channel":
            raise RuntimeError("No confirmation")
        return len(self.sent)

    def media(self, chat, kind, reference, caption):
        self.media_sent.append((chat, kind, reference, caption))
        if self.reject_photo:
            raise RuntimeError("HTTP 400")
        if self.fail_publish:
            raise RuntimeError("No confirmation")
        return 12


class NewsBotTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.db.close)
        self.telegram = TelegramMock()
        self.config = {"games": {
            "ananta": {"name": "ANANTA", "telegram_channel": "@test_channel",
                       "auto_publish_sources": [], "trusted_link_hosts": []},
        }}
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "GEMINI_API_KEY": ""}):
            self.bot = NewsBot(self.config, self.store, self.telegram, 104)

    def test_baseline_and_manual_retrieval(self):
        old = News(URL, "Game overview trailer", "Recorded in Nova City", None)
        first_snapshot = self.store.initialize("ananta", SITE, [old])
        self.assertTrue(first_snapshot)
        self.assertFalse(self.store.initialize("ananta", SITE, [old]))
        self.assertEqual(self.store.ingest("ananta", SITE, old), (None, False))
        self.assertEqual(self.store.list("queued"), [])
        self.assertTrue(self.store.ingest("ananta", MANUAL_SOURCE, old)[1])

    def test_merge_related_sources_with_video_reference(self):
        site = News(URL, "A fresh look at gameplay", "Official trailer", int(time.time()), [VIDEO_URL])
        youtube = News(VIDEO_URL, "A tour around Nova City", "Video", int(time.time()))
        row_id, created = self.store.ingest("ananta", SITE, site)
        self.assertTrue(created)
        self.assertEqual(self.store.ingest("ananta", VIDEO, youtube), (row_id, False))
        self.assertEqual(len(self.store.evidence(row_id)), 2)
        another_id, created = self.store.ingest("other", VIDEO, youtube)
        self.assertTrue(created)
        self.assertNotEqual(row_id, another_id)

    def test_distinct_patch_numbers_do_not_merge(self):
        left = News(URL, "Official global version 1.1 gameplay preview trailer", "", None)
        right = News(VIDEO_URL, "Official global version 1.2 gameplay preview trailer", "", None)
        row_id, _ = self.store.ingest("ananta", SITE, left)
        new_id, created = self.store.ingest("ananta", VIDEO, right)
        self.assertTrue(created)
        self.assertNotEqual(row_id, new_id)

    def test_default_review_can_edit_and_publish_only_once(self):
        row_id, _ = self.store.ingest("ananta", SITE, News(URL, "New trailer", "Game news", None))
        self.bot.prepare()
        self.assertEqual(self.store.get(row_id)["state"], "pending")
        self.assertEqual(self.telegram.sent[0][0], 104)
        self.assertIsNotNone(self.telegram.sent[0][2])
        self.bot.command(f"/edit {row_id} Yangi treyler taqdim etildi.")
        self.assertIn("YouTube Shorts", self.bot.command(f"/format {row_id}"))
        self.bot.publish(row_id)
        self.bot.publish(row_id)
        sent = [text for chat, text, _ in self.telegram.sent if chat == "@test_channel"]
        self.assertEqual(len(sent), 1)
        self.assertIn(URL, sent[0])
        self.assertIn("Yangi treyler", sent[0])

    def test_auto_publish_only_when_enabled_and_clear(self):
        self.config["games"]["ananta"]["auto_publish_sources"] = ["site"]
        auto_id, _ = self.store.ingest("ananta", SITE, News(URL, "Character art", "New art", None))
        sensitive_id, _ = self.store.ingest(
            "ananta", SITE, News(URL + "/event", "New reward", "Official game reward", None)
        )
        with patch("bot.compose", return_value=("O‘zbekcha xabar", True)):
            self.bot.prepare()
        self.assertEqual(self.store.get(auto_id)["state"], "posted")
        self.assertEqual(self.store.get(sensitive_id)["state"], "pending")

    def test_unconfirmed_delivery_requires_resolution(self):
        row_id, _ = self.store.ingest("ananta", SITE, News(URL, "New trailer", "Game news", None))
        self.bot.prepare()
        self.telegram.fail_publish = True
        self.bot.publish(row_id)
        self.bot.prepare()
        self.bot.publish(row_id)
        self.assertEqual(self.store.get(row_id)["state"], "uncertain")
        self.assertEqual(sum(chat == "@test_channel" for chat, _, _ in self.telegram.sent), 1)
        self.bot.command(f"/resolve {row_id} retry")
        self.assertEqual(self.store.get(row_id)["state"], "pending")

    def test_unauthorized_message_is_ignored(self):
        self.bot.handle({"message": {"chat": {"type": "private", "id": 105}, "text": "/pending"}})
        self.assertEqual(self.telegram.sent, [])

    def test_auto_command_generates_official_thumbnail_and_leaves_event_for_review(self):
        source = {"id": "ananta-youtube", "label": "ANANTA rasmiy YouTube"}
        self.config["games"]["ananta"]["sources"] = [source]
        self.bot.api_key = "test-key"
        self.assertIn("yoqilgan", self.bot.command("/auto ananta on"))
        row_id, _ = self.store.ingest("ananta", source, News(VIDEO_URL, "New gameplay trailer",
                                                            "A Nova City gameplay video.", None))
        event_id, _ = self.store.ingest("ananta", source, News(URL, "New giveaway", "Prize announced.", None))
        with patch("bot.compose", return_value=("Yangi treyler\nNova City ko‘rsatildi.", True)):
            self.bot.prepare()
        self.assertEqual(self.store.get(row_id)["state"], "posted")
        self.assertEqual(self.store.get(event_id)["state"], "pending")
        self.assertEqual(self.telegram.media_sent[0][:3], (
            "@test_channel", "photo", "https://i.ytimg.com/vi/VnFwQQD3z1U/hqdefault.jpg"
        ))
        self.assertIn("<b>▶ Yangi treyler</b>", self.telegram.media_sent[0][3])
        self.assertIn("o‘chiq", self.bot.command("/auto ananta off"))
        self.assertFalse(self.bot.auto_sources("ananta"))

    def test_admin_can_attach_video_to_pending_draft(self):
        row_id, _ = self.store.ingest("ananta", SITE, News(URL, "Trailer", "Game news", None),
                                      draft_text="Treyler\nYangi video.")
        update = {"message": {"chat": {"type": "private", "id": 105}, "caption": f"/media {row_id}",
                              "video": {"file_id": "input-video"}}}
        self.bot.handle(update)
        self.assertIsNone(self.store.telegram_media(row_id))
        update["message"]["chat"]["id"] = 104
        self.bot.handle(update)
        self.bot.publish(row_id)
        self.assertEqual(self.telegram.media_sent[0][:3], ("@test_channel", "video", "input-video"))
        self.assertEqual(self.store.get(row_id)["state"], "posted")

    def test_official_photo_rejection_falls_back_to_one_text_post(self):
        source = {"id": "ananta-site", "label": "ANANTA rasmiy sayti"}
        photo = "https://r.res.easebar.com/pic/official.jpg"
        row_id, _ = self.store.ingest("ananta", source, News(URL, "Official", "Game news", None,
                                                            image_url=photo),
                                      draft_text="ANANTA\nYangi xabar.")
        self.telegram.reject_photo = True
        self.bot.publish(row_id)
        self.assertEqual(len(self.telegram.media_sent), 1)
        self.assertEqual(len(self.telegram.sent), 1)
        self.assertEqual(self.store.get(row_id)["state"], "posted")

    def test_media_timeout_does_not_send_second_post(self):
        row_id, _ = self.store.ingest("ananta", SITE, News(VIDEO_URL, "Trailer", "Game news", None),
                                      draft_text="Treyler\nYangi rasm.")
        self.telegram.fail_publish = True
        self.bot.publish(row_id)
        self.assertEqual(len(self.telegram.media_sent), 1)
        self.assertEqual(self.telegram.sent, [])
        self.assertEqual(self.store.get(row_id)["state"], "uncertain")


class SourceTests(unittest.TestCase):
    def test_telegram_format_escapes_text_and_classifies_sections(self):
        entries = [{"title": "Character profile", "label": "Rasmiy & manba", "url": URL}]
        output, length = telegram_post("Qahramon <A>\n- Kunlik vazifa\nNoyoblik: 5\nEslatma: A & B", entries)
        self.assertIn("<b>◈ Qahramon &lt;A&gt;</b>", output)
        self.assertIn("▸ Kunlik vazifa", output)
        self.assertIn("✦ 5", output)
        self.assertIn("<i>ⓘ A &amp; B</i>", output)
        self.assertIn("Rasmiy &amp; manba", output)
        self.assertLess(length, len(output))

    def test_youtube_links_are_canonical(self):
        self.assertEqual(canonical_url("https://youtu.be/VnFwQQD3z1U?si=123"), VIDEO_URL)
        self.assertEqual(canonical_url(VIDEO_URL + "&utm_source=abc"), VIDEO_URL)

    def test_official_cards_and_atom(self):
        parser = NewsCards({"url": URL, "link_class": "news-item", "title_class": "news-title",
                            "description_class": "news-desc"})
        parser.feed('<a class="news-item" href="/news/20261228/a.html"><div class="news-title">Title</div>'
                    '<div class="news-desc">Detail</div></a>')
        self.assertEqual(parser.items[0].summary, "Detail")
        self.assertIsNotNone(parser.items[0].timestamp)
        entries = parse_feed(b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>T</title>'
                             b'<link rel="alternate" href="https://youtu.be/VnFwQQD3z1U"/>'
                             b'<published>2026-12-28T15:00:00Z</published></entry></feed>')
        self.assertEqual(entries[0].url, VIDEO_URL)

    def test_steam_ignores_external_items(self):
        payload = b'{"appnews": {"appid": 123, "newsitems": ['
        payload += b'{"is_external_url":true, "url":"https://external.example"},'
        payload += b'{"is_external_url":false, "url":"https://store.steampowered.com/news/1", '
        payload += b'"title":"Release","contents":"<p>New content</p>", "date": 1798400000}]}}'
        entries = parse_steam(payload, 123)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].summary, "New content")

    def test_platform_package_is_text(self):
        result = social_drafts("ANANTA", "Yangi xabar\n\nQahramon namoyish qilindi.", [{"url": URL}])
        for label in ["Instagram Reels / TikTok", "YouTube Shorts", "X"]:
            self.assertIn(label, result)
        self.assertIn(URL, result)


class TelegramConnectionTests(unittest.TestCase):
    def test_long_poll_timeout_keeps_offset_and_uses_shorter_wait(self):
        telegram = Telegram("123:dummy")
        disconnected = NetworkReadError("timeout", "Telegram getUpdates — kutish vaqti tugadi")
        with patch.object(telegram, "call", side_effect=[disconnected, [], []]) as call, redirect_stdout(StringIO()):
            telegram.updates(17)
            telegram.updates(18)
        requests = [item.args[1] for item in call.call_args_list]
        self.assertEqual([(request["offset"], request["timeout"]) for request in requests], [
            (17, 20), (17, 5), (18, 5)
        ])

    def test_conflict_names_poll_method_without_retry(self):
        telegram = Telegram("123:dummy")
        with patch.object(telegram, "call", side_effect=RuntimeError("HTTP 409")) as call:
            with self.assertRaisesRegex(RuntimeError, r"Telegram getUpdates — HTTP 409"):
                telegram.updates(17)
        self.assertEqual(call.call_count, 1)

    def test_dns_diagnostics_do_not_repeat_credentials(self):
        error = URLError(socket.gaierror(-2, "private-value"))
        with patch("sources.urlopen", side_effect=error):
            with self.assertRaises(NetworkReadError) as failure:
                read_url("https://example.com")
        self.assertEqual(failure.exception.kind, "dns")
        self.assertNotIn("private-value", str(failure.exception))

    def test_telegram_check_only_calls_get_me(self):
        output = StringIO()
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "123:dummy"}), \
                patch.object(sys, "argv", ["bot.py", "--check-telegram"]), \
                patch("bot.load_env"), patch("bot.Telegram.call", return_value={"username": "test_bot"}) as call, \
                redirect_stdout(output):
            self.assertEqual(main(), 0)
        call.assert_called_once_with("getMe", {})
        self.assertIn("@test_bot", output.getvalue())
        self.assertNotIn("dummy", output.getvalue())


if __name__ == "__main__":
    unittest.main()
