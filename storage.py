from contextlib import contextmanager
import re
import sqlite3
import time
from pathlib import Path


def story_terms(title):
    return set(re.findall(r"[^\W_]+(?:\.\d+)?", title.casefold())) - {
        "ananta", "official", "the", "a", "an", "of", "for", "to", "and", "new", "is"
    }


def similar_title(left, right):
    left_terms, right_terms = story_terms(left), story_terms(right)
    left_numbers = {term for term in left_terms if term[0].isdigit()}
    right_numbers = {term for term in right_terms if term[0].isdigit()}
    if left_numbers != right_numbers:
        return False
    if left_terms == right_terms:
        return len(left_terms) >= 3
    common = left_terms & right_terms
    return len(common) >= 4 and len(common) / len(left_terms | right_terms) >= 0.8


def story_title(item):
    if re.search(r"giveaway|winner|contest|repost", item.title, re.I):
        return f"{item.title} {item.summary[:180]}"
    return item.title


class Store:
    def __init__(self, path, *, read_only=False):
        if read_only:
            self.db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        else:
            self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        if read_only:
            return
        self.db.executescript("""
            PRAGMA foreign_keys=ON;
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS baselines (
                game TEXT NOT NULL, source TEXT NOT NULL, PRIMARY KEY (game, source)
            );
            CREATE TABLE IF NOT EXISTS stories (
                id INTEGER PRIMARY KEY,
                game TEXT NOT NULL,
                title TEXT NOT NULL,
                posted_at INTEGER NOT NULL,
                state TEXT NOT NULL,
                draft TEXT NOT NULL DEFAULT '',
                admin_message INTEGER,
                channel_message INTEGER
            );
            CREATE INDEX IF NOT EXISTS stories_by_game_date ON stories(game, posted_at);
            CREATE TABLE IF NOT EXISTS urls (
                game TEXT NOT NULL,
                url TEXT NOT NULL,
                story INTEGER REFERENCES stories(id),
                source TEXT NOT NULL,
                label TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (game, url)
            );
            CREATE TABLE IF NOT EXISTS story_references (
                game TEXT NOT NULL,
                url TEXT NOT NULL,
                story INTEGER NOT NULL REFERENCES stories(id),
                PRIMARY KEY (game, url)
            );
            CREATE TABLE IF NOT EXISTS runtime (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS site_posts (
                story INTEGER PRIMARY KEY REFERENCES stories(id),
                body TEXT NOT NULL,
                published_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS site_feed_deliveries (
                story INTEGER PRIMARY KEY REFERENCES stories(id),
                published_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS telegram_deliveries (
                story INTEGER PRIMARY KEY REFERENCES stories(id),
                published_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS telegram_attempts (
                story INTEGER PRIMARY KEY REFERENCES stories(id),
                started_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS telegram_media (
                story INTEGER PRIMARY KEY REFERENCES stories(id),
                kind TEXT NOT NULL,
                reference TEXT NOT NULL
            );
        """)

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        with self.db:
            yield

    def initialize(self, game, source, items):
        with self.transaction():
            exists = self.db.execute("SELECT 1 FROM baselines WHERE game=? AND source=?",
                                     (game, source["id"])).fetchone()
            if exists:
                return False
            for item in items:
                self.remember(game, source, item, None)
            self.db.execute("INSERT INTO baselines VALUES (?, ?)", (game, source["id"]))
        return True

    def known(self, game, url):
        row = self.db.execute("SELECT story FROM urls WHERE game=? AND url=?", (game, url)).fetchone()
        return row is not None, row["story"] if row else None

    def remember(self, game, source, item, story):
        self.db.execute("INSERT OR IGNORE INTO urls VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (game, item.url, story, source["id"], source["label"], item.title, item.summary))

    def ingest(self, game, source, item, max_age=None, draft_text=None):
        with self.transaction():
            known, row_id = self.known(game, item.url)
            if known:
                if row_id is not None or source["id"] != "manual":
                    return row_id, False
                self.db.execute("DELETE FROM urls WHERE game=? AND url=? AND story IS NULL", (game, item.url))
            now = int(time.time())
            when = item.timestamp or now
            if max_age is not None and when < now - max_age * 86400:
                self.remember(game, source, item, None)
                return None, False
            row_id = self.find_story(game, source["id"], item, when)
            new_story = row_id is None
            if new_story:
                row_id = self.db.execute(
                    "INSERT INTO stories (game, title, posted_at, state, draft) VALUES (?, ?, ?, ?, ?)",
                    (game, story_title(item), when, "queued" if draft_text is None else "pending",
                     draft_text or ""),
                ).lastrowid
            self.remember(game, source, item, row_id)
            if item.image_url:
                self.db.execute("INSERT OR IGNORE INTO telegram_media VALUES (?, 'photo_url', ?)",
                                (row_id, item.image_url))
            for url in {item.url, *item.references}:
                self.db.execute("INSERT OR IGNORE INTO story_references VALUES (?, ?, ?)", (game, url, row_id))
            return row_id, new_story

    def find_story(self, game, source_id, item, when):
        for url in [item.url, *item.references]:
            reference = self.db.execute("SELECT story FROM story_references WHERE game=? AND url=?",
                                        (game, url)).fetchone()
            if reference:
                return reference["story"]
        candidates = self.db.execute(
            """SELECT id, title FROM stories
               WHERE game=? AND posted_at BETWEEN ? AND ?
               AND NOT EXISTS (SELECT 1 FROM urls WHERE urls.story=stories.id AND urls.source=?)
               ORDER BY id DESC""",
            (game, when - 3 * 86400, when + 3 * 86400, source_id),
        )
        return next((row["id"] for row in candidates if similar_title(row["title"], story_title(item))), None)

    def list(self, *states):
        placeholders = ",".join("?" for _ in states)
        return self.db.execute(f"SELECT * FROM stories WHERE state IN ({placeholders}) ORDER BY id",
                               states).fetchall()

    def get(self, row_id):
        return self.db.execute("SELECT * FROM stories WHERE id=?", (row_id,)).fetchone()

    def evidence(self, row_id):
        return [dict(row) for row in self.db.execute(
            "SELECT url, source, label, title, description FROM urls WHERE story=? ORDER BY rowid", (row_id,)
        )]

    def telegram_media(self, row_id):
        return self.db.execute("SELECT kind, reference FROM telegram_media WHERE story=?",
                               (row_id,)).fetchone()

    def set_review_media(self, row_id, kind, reference):
        with self.db:
            result = self.db.execute("""
                INSERT INTO telegram_media(story, kind, reference)
                SELECT id, ?, ? FROM stories WHERE id=? AND state='pending'
                ON CONFLICT(story) DO UPDATE SET kind=excluded.kind, reference=excluded.reference
            """, (kind, reference, row_id))
        return result.rowcount == 1

    def automatic_override(self, game):
        row = self.db.execute("SELECT value FROM runtime WHERE name=?", (f"auto:{game}",)).fetchone()
        return bool(row["value"]) if row else None

    def set_automatic_override(self, game, enabled):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO runtime VALUES (?, ?)", (f"auto:{game}", int(enabled)))

    def draft(self, row_id, message, state):
        with self.db:
            self.db.execute("UPDATE stories SET draft=?, state=? WHERE id=?", (message, state, row_id))

    def save_admin_message(self, row_id, message_id):
        with self.db:
            self.db.execute("UPDATE stories SET admin_message=? WHERE id=?", (message_id, row_id))

    def change(self, row_id, old_state, new_state, message_id=None, *, mirror_to_site=False):
        with self.db:
            result = self.db.execute(
                "UPDATE stories SET state=?, channel_message=COALESCE(?, channel_message) WHERE id=? AND state=?",
                (new_state, message_id, row_id, old_state),
            )
            if result.rowcount and new_state == "posted":
                published_at = int(time.time())
                self.db.execute("INSERT OR IGNORE INTO telegram_deliveries VALUES (?, ?)",
                                (row_id, published_at))
                if mirror_to_site:
                    self.db.execute("""
                        INSERT OR IGNORE INTO site_posts(story, body, published_at)
                        SELECT id, draft, ? FROM stories
                        WHERE id=? AND game='ananta' AND length(trim(draft)) > 0
                    """, (published_at, row_id))
                    self.db.execute("""
                        INSERT OR IGNORE INTO site_feed_deliveries(story, published_at)
                        SELECT id, ? FROM stories
                        WHERE id=? AND game='ananta' AND length(trim(draft)) > 0
                    """, (published_at, row_id))
            if result.rowcount and old_state == "sending":
                self.db.execute("DELETE FROM telegram_attempts WHERE story=?", (row_id,))
        return result.rowcount == 1

    def claim_delivery(self, row):
        with self.db:
            result = self.db.execute(
                "UPDATE stories SET state='sending' WHERE id=? AND state=? AND draft=?",
                (row["id"], row["state"], row["draft"]),
            )
            if result.rowcount:
                self.db.execute("INSERT OR REPLACE INTO telegram_attempts VALUES (?, ?)",
                                (row["id"], int(time.time())))
        return result.rowcount == 1

    def edit_review(self, row_id, earlier_text, updated_text):
        with self.db:
            result = self.db.execute(
                "UPDATE stories SET draft=? WHERE id=? AND state='pending' AND draft=?",
                (updated_text, row_id, earlier_text),
            )
        return result.rowcount == 1

    def editorial_rows(self):
        return self.db.execute("""
            SELECT stories.*, site_posts.published_at AS site_published_at
            FROM stories LEFT JOIN site_posts ON site_posts.story=stories.id
            ORDER BY id DESC LIMIT 300
        """).fetchall()

    def site_publish(self, row_id, expected_text):
        with self.db:
            result = self.db.execute("""
                INSERT INTO site_posts(story, body, published_at)
                SELECT id, draft, ? FROM stories
                WHERE id=? AND draft=? AND state IN ('pending', 'posted', 'uncertain') AND length(trim(draft)) > 0
                ON CONFLICT(story) DO UPDATE SET body=excluded.body
            """, (int(time.time()), row_id, expected_text))
        return result.rowcount == 1

    def site_hide(self, row_id):
        with self.db:
            self.db.execute("DELETE FROM site_posts WHERE story=?", (row_id,))

    def site_rows(self, game=None, since=0):
        return self.db.execute("""
            SELECT stories.id, stories.game, site_posts.body, site_posts.published_at
            FROM site_posts JOIN stories ON stories.id=site_posts.story
            WHERE (? IS NULL OR stories.game=?) AND site_posts.published_at >= ?
            ORDER BY site_posts.published_at DESC, stories.id DESC LIMIT 75
        """, (game, game, since)).fetchall()

    def mirrored_site_rows(self, game):
        return self.db.execute("""
            SELECT stories.id, stories.game, stories.draft AS body, site_feed_deliveries.published_at
            FROM site_feed_deliveries
            JOIN stories ON stories.id=site_feed_deliveries.story
            JOIN site_posts ON site_posts.story=stories.id
            WHERE stories.game=? AND stories.state='posted'
            ORDER BY site_feed_deliveries.published_at DESC, stories.id DESC LIMIT 75
        """, (game,)).fetchall()

    def digest_rows(self, since, game=None):
        return self.db.execute("""
            SELECT stories.id, stories.game,
                   COALESCE(site_posts.body, stories.draft) AS body,
                   MAX(COALESCE(site_posts.published_at, 0), COALESCE(telegram_deliveries.published_at, 0)) AS latest
            FROM stories
            LEFT JOIN site_posts ON site_posts.story=stories.id
            LEFT JOIN telegram_deliveries ON telegram_deliveries.story=stories.id
            WHERE (? IS NULL OR stories.game=?) AND
                  (site_posts.published_at >= ? OR telegram_deliveries.published_at >= ?)
            ORDER BY latest DESC, stories.id DESC LIMIT 10
        """, (game, game, since, since)).fetchall()

    def restart(self):
        with self.db:
            self.db.execute("""
                UPDATE stories SET state='uncertain', admin_message=NULL
                WHERE state='sending' AND NOT EXISTS (
                    SELECT 1 FROM telegram_attempts
                    WHERE telegram_attempts.story=stories.id AND started_at > ?
                )
            """, (int(time.time()) - 60,))
            self.db.execute("DELETE FROM telegram_attempts WHERE story IN (SELECT id FROM stories WHERE state!='sending')")

    def get_offset(self):
        row = self.db.execute("SELECT value FROM runtime WHERE name='telegram_offset'").fetchone()
        return row["value"] if row else 0

    def save_offset(self, offset):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO runtime VALUES ('telegram_offset', ?)", (offset,))
