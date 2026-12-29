import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys

from bot import ROOT, load_env


def backup_database(source, destination):
    if not source.is_file():
        raise FileNotFoundError(f"Baza topilmadi — {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb"):
        pass
    try:
        source_uri = source.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(source_uri, uri=True)) as live:
            with closing(sqlite3.connect(destination)) as copy:
                live.backup(copy)
                result = copy.execute("PRAGMA integrity_check").fetchall()
                if result != [("ok",)]:
                    raise RuntimeError("SQLite nusxasi tekshiruvdan o‘tmadi.")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description="ANANTA botining SQLite bazasidan nusxa olish")
    parser.add_argument("--output", type=Path, default=ROOT / "backups" / "news.db")
    args = parser.parse_args()
    load_env()
    source = ROOT / os.getenv("DB_PATH", "data/news.db")
    backup_database(source, args.output)
    print(f"SQLite nusxasi tayyor — {args.output.resolve()}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error, RuntimeError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
