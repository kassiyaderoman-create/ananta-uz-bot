from contextlib import closing
import json
import os
import signal
import sqlite3
import sys
from threading import Thread

import bot
from storage import Store
from studio import db_path, public_news


def create_public_app(database, enabled, site_origin):
    def app(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "/")
        if method not in {"GET", "HEAD"}:
            status = "405 Method Not Allowed"
            data = {"error": "method_not_allowed"}
        elif path == "/healthz":
            status = "200 OK"
            data = {"status": "ok", "startup_mode": "worker" if enabled else "setup"}
        elif path == "/news.json":
            try:
                store = Store(database, read_only=True)
                with closing(store.db):
                    store.db.execute("BEGIN")
                    data = public_news(store, mirrored_only=True)
                status = "200 OK"
            except sqlite3.Error:
                status = "503 Service Unavailable"
                data = {"error": "news_unavailable"}
        else:
            status = "404 Not Found"
            data = {"error": "not_found"}

        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        headers = [("Content-Type", "application/json; charset=utf-8"),
                   ("Content-Length", str(len(payload))), ("X-Content-Type-Options", "nosniff")]
        if path == "/news.json" and status == "200 OK":
            headers.extend([("Cache-Control", "public, max-age=60"), ("Vary", "Origin")])
            if site_origin and environ.get("HTTP_ORIGIN") == site_origin:
                headers.append(("Access-Control-Allow-Origin", site_origin))
        else:
            headers.append(("Cache-Control", "no-store"))
        if status.startswith("405"):
            headers.append(("Allow", "GET, HEAD"))
        start_response(status, headers)
        return [payload] if method != "HEAD" else [b""]

    return app


def stop_process(_signum, _frame):
    raise KeyboardInterrupt


def main():
    from waitress import create_server

    bot.load_env()
    enabled = os.getenv("ANANTA_WORKER_ENABLED", "0") == "1"
    database = db_path()
    if enabled:
        if not database.is_file():
            raise ValueError(f"Avval mavjud bot bazasini {database} manziliga yuklang.")
        Store(database).db.close()
    origin = os.getenv("ANANTA_SITE_ORIGIN", "").rstrip("/")
    app = create_public_app(database, enabled, origin)
    server = create_server(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")), threads=4)
    signal.signal(signal.SIGTERM, stop_process)
    try:
        if not enabled:
            print("Ko‘chirish rejimi. ANANTA_WORKER_ENABLED=1 bo‘lganda bot ishga tushadi.", flush=True)
            server.run()
            return 0
        http = Thread(target=server.run, name="ananta-public-feed", daemon=True)
        http.start()
        return bot.main()
    finally:
        server.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("ANANTA xizmati to‘xtatildi.")
    except (ValueError, RuntimeError, OSError) as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
