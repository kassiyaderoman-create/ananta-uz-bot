import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit

from editor import compose, should_review, social_drafts, telegram_post, youtube_video_id
from sources import NetworkReadError, News, article_details, canonical_url, collect, compact, enrich, read_url
from storage import Store


ROOT = Path(__file__).resolve().parent
MANUAL_SOURCE = {"id": "manual", "label": "Tahririyat manbasi"}
ANANTA_AUTO_SOURCES = {"ananta-site", "ananta-youtube", "ananta-steam"}
HELP = """ANANTA UZ · yangiliklar boti

/pending — ko‘rib chiqiladigan qoralamalar
/link ananta https://... — manbadan qoralama tayyorlash
/link ananta https://... | qisqa izoh — manbaga o‘zingiz tafsilot qo‘shish
/edit 7 yangi matn — 7-raqamli qoralamani tahrirlash
/format 7 — Instagram, TikTok, Shorts va X uchun matn variantlari
/auto ananta on — rasmiy manbalardan avtomatik nashrni yoqish
/auto ananta off — avtomatik nashrni to‘xtatish
/auto ananta status — avtomatik nashr holatini ko‘rish
Rasm yoki video yuborganda izohga /media 7 yozing
/media 7 off — rasm yoki videoni olib tashlash
/resolve 7 posted — noaniq yuborilgan 7-post kanalda borligini qayd etish
/resolve 7 retry — kanalni tekshirgach 7-postni yana qoralamaga qaytarish
"""


def load_env():
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and re.fullmatch(r"[A-Z][A-Z_0-9]*", key.strip()):
                os.environ.setdefault(key.strip(), value.strip().strip("'\042"))


def editor_settings():
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_key:
        return "gemini", gemini_key, os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.5-flash-lite"
    return "openai", os.getenv("OPENAI_API_KEY", "").strip(), os.getenv("OPENAI_MODEL", "gpt-4.1-mini")


def editor_check():
    provider, key, model = editor_settings()
    if not key:
        raise ValueError("Kalit topilmadi. .env fayliga GEMINI_API_KEY yoki OPENAI_API_KEY kiriting.")
    sample = [{"title": "New city trailer", "description": "ANANTA published a new Nova City trailer."}]
    try:
        draft, _ = compose("ANANTA", sample, key, model, provider=provider)
    except Exception as error:
        status = str(error) if isinstance(error, RuntimeError) and re.fullmatch(r"HTTP \d{3}", str(error)) else ""
        hint = "AI Studio’dagi kalit, loyiha va limitlarni tekshiring." if provider == "gemini" else (
            "OpenAI Platform’dagi kalit va API hisobini tekshiring."
        )
        raise RuntimeError("AI tekshiruvi o‘tmadi. " + (f"{status}. " if status else "") + hint) from None
    label = "Gemini" if provider == "gemini" else "OpenAI"
    print(f"{label} ishlayapti ({model}).\n\n{draft}")


def settings():
    data = json.loads((ROOT / "settings.json").read_text(encoding="utf-8-sig"))
    if not data["games"] or data["poll_minutes"] < 1 or data["max_age_days"] < 1:
        raise ValueError("settings.json ichida o‘yin, tekshirish oralig‘i va xabar yoshi ko‘rsatilishi kerak")
    channel = os.getenv("ANANTA_TELEGRAM_CHANNEL", "").strip()
    if channel and "ananta" in data["games"]:
        data["games"]["ananta"]["telegram_channel"] = channel
    for game in data["games"].values():
        identifiers = {source["id"] for source in game["sources"]}
        if len(identifiers) != len(game["sources"]) or not set(game["auto_publish_sources"]) <= identifiers:
            raise ValueError(f"{game['name']}: manba ID qiymatlarini tekshiring")
    return data


@contextmanager
def worker_lock(path):
    with open(path, "ab+") as handle:
        handle.seek(0, 2)
        if not handle.tell():
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("Shu ma’lumotlar bazasi bilan boshqa bot jarayoni ishlayapti") from None
        yield


class Telegram:
    def __init__(self, token):
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token):
            raise ValueError("TELEGRAM_BOT_TOKEN ni .env ichiga kiriting")
        self.base = f"https://api.telegram.org/bot{token}/"
        self.short_wait_until = 0

    def call(self, endpoint, payload, timeout=13):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            response = json.loads(read_url(
                self.base + endpoint, data, {"Content-Type": "application/json"}, timeout
            ))
        except NetworkReadError as error:
            raise NetworkReadError(error.kind, f"Telegram {endpoint} — {error}") from None
        if not response.get("ok"):
            raise RuntimeError("Telegram so‘rovni qabul qilmadi")
        return response["result"]

    def message(self, chat, text, buttons=None, *, html=False):
        payload = {"chat_id": chat, "text": text, "link_preview_options": {"is_disabled": True}}
        if html:
            payload["parse_mode"] = "HTML"
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": buttons}
        return self.call("sendMessage", payload)["message_id"]

    def media(self, chat, kind, reference, caption):
        endpoint = "sendPhoto" if kind == "photo" else "sendVideo"
        return self.call(endpoint, {"chat_id": chat, kind: reference, "caption": caption,
                                    "parse_mode": "HTML"}, timeout=30)["message_id"]

    def updates(self, offset=0):
        if time.monotonic() < self.short_wait_until:
            return self.poll_updates(offset, 5)
        try:
            return self.poll_updates(offset, 20)
        except NetworkReadError as error:
            if error.kind not in {"timeout", "reset"}:
                raise
            self.short_wait_until = time.monotonic() + 300
            print(f"{error}. 5 soniyalik kutishga o‘tildi.", flush=True)
            return self.poll_updates(offset, 5)

    def poll_updates(self, offset, wait):
        try:
            return self.call("getUpdates", {"offset": offset, "timeout": wait,
                                          "allowed_updates": ["message", "callback_query"]}, timeout=wait + 8)
        except NetworkReadError:
            raise
        except RuntimeError as error:
            if str(error) == "HTTP 409":
                raise RuntimeError(
                    "Telegram getUpdates — HTTP 409. Shu token bilan boshqa bot jarayoni yoki webhook faol."
                ) from None
            raise RuntimeError(f"Telegram getUpdates — {error}") from None


def monitor_sources(config):
    sources = [(key, source) for key, game in config["games"].items() for source in game["sources"]]
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [(key, source, pool.submit(collect, source)) for key, source in sources]
        for key, source, future in jobs:
            try:
                yield key, source, future.result()
            except Exception as exc:
                print(f"{key} / {source['label']} — {exc}", flush=True)
                yield key, source, None


def scan(config, store):
    for game, source, items in monitor_sources(config):
        if items is None:
            continue
        if store.initialize(game, source, items):
            print(f"{source['label']}: {len(items)} ta mavjud xabar hisobga olindi.", flush=True)
            continue
        for item in sorted(items, key=lambda entry: entry.timestamp or 0):
            if store.known(game, item.url)[0]:
                continue
            if item.timestamp is None or item.timestamp >= int(time.time()) - config["max_age_days"] * 86400:
                enrich(item)
            _, added = store.ingest(game, source, item, config["max_age_days"])
            if added:
                print(f"Yangi xabar — {game} / {source['id']}", flush=True)


class NewsBot:
    def __init__(self, config, store, telegram, admin):
        self.config = config
        self.store = store
        self.telegram = telegram
        self.admin = admin
        self.provider, self.api_key, self.model = editor_settings()
        self.mirror_to_site = os.getenv("ANANTA_MIRROR_TO_SITE") == "1"

    def notify(self, row):
        row_id = row["id"]
        evidence = self.store.evidence(row_id)
        buttons = [[{"text": text, "callback_data": f"{action}:{row_id}"}
                    for text, action in [("Joylash", "publish"), ("Tahrirlash", "edit"), ("O‘tkazish", "skip")]]]
        text, length = telegram_post(row["draft"], evidence, prefix=f"Qoralama #{row_id} · {row['game']}",
                                     suffix=f"Rasm yoki video biriktirish uchun izohiga /media {row_id} yozing.")
        if length > 4000:
            text = f"Qoralama #{row_id} · {row['game']}\nMatnni qisqartirish uchun /edit {row_id} ishlating."
        message_id = self.telegram.message(self.admin, text, buttons, html=True)
        self.store.save_admin_message(row_id, message_id)

    def auto_sources(self, game_code):
        game = self.config["games"][game_code]
        enabled = self.store.automatic_override(game_code)
        if enabled is None or game_code != "ananta":
            return set(game["auto_publish_sources"])
        return ANANTA_AUTO_SOURCES.intersection(source["id"] for source in game["sources"]) if enabled else set()

    def auto_command(self, arguments):
        items = arguments.split()
        if len(items) != 2 or items[0] != "ananta" or items[1] not in {"on", "off", "status"}:
            return "Avtomatik nashr — /auto ananta on, /auto ananta off yoki /auto ananta status"
        game_code, action = items
        game = self.config["games"].get(game_code)
        if not game:
            return "ANANTA sozlamasi topilmadi."
        channel = game.get("telegram_channel")
        if action == "on" and not channel:
            return "Avval settings.json faylida ANANTA uchun Telegram kanalini kiriting."
        if action == "on" and not self.api_key:
            return "O‘zbekcha avtomatik nashr uchun .env fayliga Gemini kalitini kiriting."
        if action != "status":
            self.store.set_automatic_override(game_code, action == "on")
        sources = self.auto_sources(game_code)
        if sources:
            labels = [source["label"] for source in game["sources"] if source["id"] in sources]
            return (f"ANANTA avtomatik nashri yoqilgan · {channel or 'Kanal tanlanmagan'}\n"
                    + "\n".join(f"▸ {label}" for label in labels)
                    + "\n\nⓘ Chiqish sanasi, kodlar va sovg‘alar tekshiruvga keladi.")
        return "ANANTA avtomatik nashri o‘chiq. Qoralamalar tasdiqlash uchun keladi."

    def can_auto_publish(self, game_code, evidence, draft):
        game = self.config["games"].get(game_code)
        if not game or not game["telegram_channel"] or should_review(evidence, draft):
            return False
        sources = self.auto_sources(game_code)
        return bool(evidence) and all(entry["source"] in sources for entry in evidence)

    def prepare(self):
        self.store.restart()
        for row in self.store.list("queued"):
            game = self.config["games"].get(row["game"])
            if not game:
                continue
            evidence = self.store.evidence(row["id"])
            try:
                message, generated = compose(
                    game["name"], evidence, self.api_key, self.model, provider=self.provider
                )
            except Exception:
                print(f"#{row['id']}: o‘zbekcha qoralama xizmati javob bermadi", flush=True)
                message, generated = compose(game["name"], evidence, "", self.model)
            auto = generated and self.can_auto_publish(row["game"], evidence, message)
            self.store.draft(row["id"], message, "ready" if auto else "pending")
        for row in self.store.list("ready"):
            if self.can_auto_publish(row["game"], self.store.evidence(row["id"]), row["draft"]):
                result = self.publish(row["id"])
                print(result, flush=True)
            else:
                self.store.change(row["id"], "ready", "pending")
        for row in self.store.list("pending", "uncertain"):
            if row["admin_message"] is not None:
                continue
            if row["state"] == "pending":
                self.notify(row)
            else:
                message_id = self.telegram.message(self.admin, self.uncertain_message(row["id"]))
                self.store.save_admin_message(row["id"], message_id)

    @staticmethod
    def uncertain_message(row_id):
        return (f"#{row_id} post uchun Telegram javobi tasdiqlanmadi. Kanalni tekshiring.\n"
                f"Post chiqqan bo‘lsa /resolve {row_id} posted\n"
                f"Post yo‘q bo‘lsa /resolve {row_id} retry")

    def publish(self, row_id, expected_draft=None):
        row = self.store.get(row_id)
        if not row or row["state"] not in {"pending", "ready"}:
            return "Bu qoralama allaqachon ko‘rib chiqilgan."
        if expected_draft is not None and row["draft"] != expected_draft:
            return "Qoralama o‘zgargan. Joriy matnni ko‘rib chiqing."
        channel = self.config["games"].get(row["game"], {}).get("telegram_channel")
        if not channel:
            if row["state"] == "ready":
                self.store.change(row_id, "ready", "pending")
            return "settings.json ichida kanalni kiriting va botni qayta ishga tushiring."
        evidence = self.store.evidence(row_id)
        text, length = telegram_post(row["draft"], evidence)
        if length > 3900:
            if row["state"] == "ready":
                self.store.change(row_id, "ready", "pending")
            return "Post juda uzun. Matnni qisqartiring."
        if not self.store.claim_delivery(row):
            return "Bu qoralama bo‘yicha yuborish boshlangan."
        attachment = self.store.telegram_media(row_id)
        video_url = next((entry["url"] for entry in evidence if youtube_video_id(entry["url"])), None)
        if attachment:
            kind, reference = attachment["kind"], attachment["reference"]
        elif video_url:
            kind, reference = "photo_url", f"https://i.ytimg.com/vi/{youtube_video_id(video_url)}/hqdefault.jpg"
        else:
            kind, reference = "none", ""
        if kind in {"photo", "video"} and length > 1024:
            self.store.change(row_id, "sending", "pending")
            return "Biriktirma izohi Telegram limitidan oshdi. Matnni qisqartiring."
        try:
            if kind in {"photo", "video", "photo_url"} and length <= 1024:
                try:
                    message_id = self.telegram.media(channel, "photo" if kind == "photo_url" else kind,
                                                     reference, text)
                except RuntimeError as error:
                    if kind != "photo_url" or str(error) != "HTTP 400":
                        raise
                    message_id = self.telegram.message(channel, text, html=True)
            else:
                message_id = self.telegram.message(channel, text, html=True)
        except Exception as error:
            if isinstance(error, RuntimeError) and str(error) == "HTTP 400":
                self.store.change(row_id, "sending", "pending")
                return "Telegram postni qabul qilmadi. Biriktirma va kanal sozlamasini tekshiring."
            self.store.change(row_id, "sending", "uncertain")
            self.store.save_admin_message(row_id, None)
            return self.uncertain_message(row_id)
        self.store.change(row_id, "sending", "posted", message_id, mirror_to_site=self.mirror_to_site)
        return f"#{row_id} kanalga joylandi."

    def callback(self, query):
        match = re.fullmatch(r"(publish|edit|skip):(\d+)", query.get("data") or "")
        if not match:
            return
        action, row_id = match[1], int(match[2])
        if action == "publish":
            result = self.publish(row_id)
        elif action == "edit":
            result = f"Tahrirlash uchun /edit {row_id} va yangi matnni bitta xabarda yuboring."
        else:
            changed = self.store.change(row_id, "pending", "skipped")
            result = f"#{row_id} o‘tkazildi." if changed else "Qoralama holati o‘zgargan."
        self.telegram.call("answerCallbackQuery", {"callback_query_id": query["id"]})
        self.telegram.message(self.admin, result)

    def manual_link(self, arguments):
        left, _, details = arguments.partition("|")
        pieces = left.split()
        if len(pieces) != 2 or pieces[0] not in self.config["games"]:
            return "Namuna — /link ananta https://manba | yangilik haqida qisqa izoh"
        game, raw_url = pieces
        if not raw_url.startswith("https://") or len(raw_url) > 450:
            return "450 belgidan qisqa HTTPS havolasini yuboring."
        url = canonical_url(raw_url)
        trusted = self.config["games"][game]["trusted_link_hosts"]
        fallback_title, title, body = f"{self.config['games'][game]['name']} yangiligi", "", ""
        image = None
        if urlsplit(url).hostname in trusted:
            try:
                title, body, _, image = article_details(url, trusted)
            except (RuntimeError, ValueError):
                pass
        if not details.strip() and not body:
            return "Havola olindi. Yangilikda nima deyilganini | belgisidan keyin yozing."
        details = compact(details)
        if not title and details:
            title = details[:130]
        item = News(url, title or fallback_title, compact(" ".join(filter(None, [details, body]))),
                    None, image_url=image)
        row_id, added = self.store.ingest(game, MANUAL_SOURCE, item)
        return f"#{row_id} qoralama navbatiga qo‘shildi." if added else f"Bu xabar #{row_id} da bor."

    def media_command(self, arguments, message):
        match = re.fullmatch(r"([0-9]{1,12})(?:\s+(off))?", arguments.strip())
        if not match:
            return "Rasm yoki video izohiga /media 7 yozing. 7 — qoralama raqami."
        row_id = int(match[1])
        if match[2]:
            kind, reference = "none", ""
        elif message.get("photo"):
            kind, reference = "photo", message["photo"][-1]["file_id"]
        elif message.get("video"):
            kind, reference = "video", message["video"]["file_id"]
        else:
            return f"Telegram’da rasm yoki video yuboring va izohiga /media {row_id} yozing."
        if not self.store.set_review_media(row_id, kind, reference):
            return "Biriktirma faqat tasdiq kutayotgan qoralamaga qo‘shiladi."
        if kind == "none":
            return f"#{row_id} qoralama matnli post sifatida yuboriladi."
        return f"#{row_id} qoralamaga {'rasm' if kind == 'photo' else 'video'} qo‘shildi. Joylash tugmasini bosing."

    def command(self, text, message=None):
        command, _, arguments = text.partition(" ")
        if command in {"/id", "/start", "/help"}:
            return HELP
        if command == "/pending":
            rows = self.store.list("pending", "uncertain")
            if not rows:
                return "Navbat bo‘sh."
            return "\n".join(f"#{row['id']} · {row['game']} · "
                             f"{'yuborilishi noaniq' if row['state'] == 'uncertain' else 'qoralama'} · "
                             f"{compact(row['draft'], 85)}" for row in rows[:20])
        if command == "/link":
            return self.manual_link(arguments)
        if command == "/auto":
            return self.auto_command(arguments)
        if command == "/media":
            return self.media_command(arguments, message or {})
        if command not in {"/edit", "/format", "/resolve"}:
            return None
        row_text, _, rest = arguments.strip().partition(" ")
        if not row_text.isascii() or not row_text.isdigit() or len(row_text) > 12:
            return "Post raqamini kiriting. Masalan, /format 7"
        row_id = int(row_text)
        row = self.store.get(row_id)
        if not row:
            return "Post topilmadi."
        if command == "/format":
            if not row["draft"]:
                return "Qoralama hali tayyorlanmagan."
            game = self.config["games"][row["game"]]["name"]
            return social_drafts(game, row["draft"], self.store.evidence(row_id))
        if command == "/resolve":
            if rest not in {"posted", "retry"}:
                return f"Namuna — /resolve {row_id} posted yoki /resolve {row_id} retry"
            target_state = "posted" if rest == "posted" else "pending"
            if not self.store.change(row_id, "uncertain", target_state, mirror_to_site=self.mirror_to_site):
                return "Bu post uchun yuborish holati aniqlashtirilishi kerak emas."
            if target_state == "pending":
                self.notify(self.store.get(row_id))
            return f"#{row_id} holati yangilandi."
        if row["state"] != "pending" or not 1 <= len(rest.strip()) <= 1600:
            return "Tahrir turgan qoralamaga yuboriladi. Yangi matn 1–1600 belgidan iborat bo‘lsin."
        if not self.store.edit_review(row_id, row["draft"], rest.strip()):
            return "Qoralama boshqa joyda o‘zgargan. Joriy holatini tekshiring."
        self.notify(self.store.get(row_id))
        return f"#{row_id} tahrirlandi."

    def handle(self, update):
        if "callback_query" in update:
            query = update["callback_query"]
            if query.get("from", {}).get("id") == self.admin:
                self.callback(query)
            return
        message = update.get("message", {})
        chat = message.get("chat", {})
        if chat.get("type") != "private" or chat.get("id") != self.admin:
            return
        try:
            reply = self.command(message.get("text") or message.get("caption") or "", message)
        except ValueError:
            reply = "Bu buyruq yoki havola formatini tekshiring."
        if reply:
            self.telegram.message(self.admin, reply)

    def run(self):
        next_scan = 0
        while True:
            try:
                if time.monotonic() >= next_scan:
                    scan(self.config, self.store)
                    next_scan = time.monotonic() + self.config["poll_minutes"] * 60
                self.prepare()
                for update in self.telegram.updates(self.store.get_offset()):
                    self.handle(update)
                    self.store.save_offset(update["update_id"] + 1)
            except (RuntimeError, ValueError, OSError) as exc:
                print(f"Bot qayta urinadi — {exc}", flush=True)
                time.sleep(8)


def find_admin(telegram):
    print("Botga shaxsiy chatda /id yuboring.", flush=True)
    identity = telegram.call("getMe", {})
    print("Bot — @" + identity["username"], flush=True)
    offset = 0
    while True:
        for update in telegram.updates(offset):
            offset = update["update_id"] + 1
            message = update.get("message", {})
            chat = message.get("chat", {})
            if message.get("text") == "/id" and chat.get("type") == "private":
                print(f"TELEGRAM_ADMIN_ID={chat['id']}")
                return


def main():
    parser = argparse.ArgumentParser(description="O‘yin yangiliklarini Telegram’ga olib kirish")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="manbalarni tekshirish")
    action.add_argument("--check-ai", action="store_true", help="qoralama yozuvchi APIni alohida tekshirish")
    action.add_argument("--check-telegram", action="store_true", help="Telegram bot tokeni va ulanishini tekshirish")
    action.add_argument("--auto", choices=("on", "off", "status"), help="ANANTA avtomatik nashrini boshqarish")
    action.add_argument("--find-admin", action="store_true", help="Telegram administrator ID sini olish")
    args = parser.parse_args()
    load_env()
    if args.check_ai:
        editor_check()
        return 0
    if args.check_telegram:
        telegram = Telegram(os.getenv("TELEGRAM_BOT_TOKEN", ""))
        try:
            identity = telegram.call("getMe", {})
        except NetworkReadError:
            raise
        except RuntimeError as error:
            raise RuntimeError(f"Telegram getMe — {error}") from None
        print(f"Telegram Bot API ishlayapti — @{identity['username']}")
        return 0
    config = settings()
    if args.check:
        failed = False
        for game, source, entries in monitor_sources(config):
            if entries is None:
                failed = True
                continue
            print(f"{game} / {source['label']} — {len(entries)} ta xabar")
            for item in entries[:2]:
                print(f"  {item.title}\n  {item.url}")
        return int(failed)
    if args.auto:
        path = ROOT / os.getenv("DB_PATH", "data/news.db")
        path.parent.mkdir(parents=True, exist_ok=True)
        store = Store(path)
        try:
            bot = NewsBot(config, store, None, 0)
            print(bot.auto_command(f"ananta {args.auto}"))
            if args.auto == "on":
                return int("ananta" not in config["games"] or not bot.auto_sources("ananta")
                           or not config["games"]["ananta"]["telegram_channel"] or not bot.api_key)
            return 0
        finally:
            store.db.close()
    telegram = Telegram(os.getenv("TELEGRAM_BOT_TOKEN", ""))
    if args.find_admin:
        find_admin(telegram)
        return 0
    raw_admin = os.getenv("TELEGRAM_ADMIN_ID", "")
    if not raw_admin.isdigit():
        raise ValueError("TELEGRAM_ADMIN_ID ni .env ichiga kiriting. Avval --find-admin ishlating.")
    path = ROOT / os.getenv("DB_PATH", "data/news.db")
    path.parent.mkdir(parents=True, exist_ok=True)
    with worker_lock(str(path) + ".lock"):
        store = Store(path)
        NewsBot(config, store, telegram, int(raw_admin)).run()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nBot to‘xtatildi.")
    except (ValueError, RuntimeError, OSError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
