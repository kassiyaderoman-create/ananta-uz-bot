from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import json
import re
import socket
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
import xml.etree.ElementTree as ET


@dataclass
class News:
    url: str
    title: str
    summary: str
    timestamp: int | None
    references: list[str] = field(default_factory=list)
    article_url: str | None = None
    image_url: str | None = None


class NetworkReadError(RuntimeError):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def describe_network_error(error):
    cause = error.reason if isinstance(error, URLError) else error
    winerror = getattr(cause, "winerror", None)
    if isinstance(cause, ssl.SSLCertVerificationError):
        return "tls", "HTTPS sertifikatini tasdiqlab bo‘lmadi"
    if isinstance(cause, socket.gaierror):
        return "dns", "Server manzili DNS orqali topilmadi"
    if isinstance(cause, TimeoutError) or winerror == 10060:
        return "timeout", "Tarmoq javobini kutish vaqti tugadi"
    if isinstance(cause, (ConnectionResetError, ConnectionAbortedError, ssl.SSLEOFError)) or winerror in {10053, 10054}:
        return "reset", "Tarmoq ulanishi uzildi"
    if isinstance(cause, ConnectionRefusedError):
        return "refused", "Server ulanishni rad etdi"
    if isinstance(cause, ssl.SSLError):
        return "tls", "HTTPS ulanishini o‘rnatib bo‘lmadi"
    return "network", "Tarmoq javobi olinmadi"


def read_url(url, data=None, headers=None, timeout=13, allowed_hosts=None):
    class HostRestrictedRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, response_headers, newurl):
            if not uses_trusted_host(newurl, allowed_hosts):
                raise ValueError("Yo‘naltirish ruxsat berilgan manbalar ro‘yxatidan tashqarida")
            return super().redirect_request(req, fp, code, msg, response_headers, newurl)

    if allowed_hosts is not None and not uses_trusted_host(url, allowed_hosts):
        raise ValueError("Manba domeni ro‘yxatda yo‘q")
    request = Request(url, data=data, headers={"User-Agent": "GameNewsUZ/1.0", **(headers or {})})
    open_url = urlopen if allowed_hosts is None else build_opener(HostRestrictedRedirect()).open
    try:
        with open_url(request, timeout=timeout) as response:
            payload = response.read(2_000_001)
    except HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}") from None
    except (URLError, OSError) as error:
        kind, message = describe_network_error(error)
        raise NetworkReadError(kind, message) from None
    if len(payload) > 2_000_000:
        raise ValueError("Manba javobi juda katta")
    return payload


def uses_trusted_host(url, domains):
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.hostname in domains
        and parts.username is None
        and parts.port in (None, 443)
    )


def canonical_url(url):
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise ValueError("HTTPS havolasini kiriting")
    host = parts.hostname.lower()
    query = parse_qs(parts.query, keep_blank_values=True)
    if host in {"www.youtube.com", "youtube.com", "m.youtube.com", "youtu.be"}:
        path_parts = parts.path.strip("/").split("/")
        video_id = query.get("v", [""])[0]
        if host == "youtu.be":
            video_id = path_parts[0]
        elif len(path_parts) == 2 and path_parts[0] in {"shorts", "live", "embed"}:
            video_id = path_parts[1]
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            return "https://www.youtube.com/watch?v=" + video_id
    if host in {"www.x.com", "twitter.com", "www.twitter.com"}:
        host = "x.com"
    clean_query = [(key, val) for key, vals in sorted(query.items())
                   if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid"}
                   for val in vals]
    return urlunsplit(("https", host, parts.path.rstrip("/") or "/", urlencode(clean_query), ""))


def date_timestamp(value):
    if not value:
        return None
    try:
        if re.fullmatch(r"\d{8}", value):
            parsed = datetime.strptime(value, "%Y%m%d")
        else:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (ValueError, TypeError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def compact(text, max_length=4500):
    return " ".join(text.split())[:max_length]


class ArticleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.article = False
        self.hidden = False
        self.title = False
        self.article_parts = []
        self.all_parts = []
        self.title_parts = []
        self.metadata = {}
        self.links = []
        self.images = []

    def handle_starttag(self, tag, attrs):
        info = dict(attrs)
        if tag in {"script", "style", "noscript"}:
            self.hidden = True
        elif tag == "article":
            self.article = True
        elif tag == "title":
            self.title = True
        elif tag == "meta":
            key = info.get("property") or info.get("name")
            if key and info.get("content"):
                self.metadata[key] = info["content"]
        elif self.article and tag in {"a", "iframe"}:
            target = info.get("href") or info.get("src")
            if target:
                self.links.append(target)
        elif self.article and tag == "img" and info.get("src"):
            self.images.append(info["src"])

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript"}:
            self.hidden = False
        elif tag == "article":
            self.article = False
        elif tag == "title":
            self.title = False

    def handle_data(self, data):
        if self.hidden or not data.strip():
            return
        self.all_parts.append(data)
        if self.article:
            self.article_parts.append(data)
        if self.title:
            self.title_parts.append(data)


def text_only(html):
    parser = ArticleText()
    parser.feed(re.sub(r"\[(?:/?(?:p|b|i|u|h[1-6]|list|url|img))[^\]]*\]", " ", html))
    return compact(" ".join(parser.all_parts))


def article_details(url, allowed_hosts):
    parser = ArticleText()
    parser.feed(read_url(url, allowed_hosts=set(allowed_hosts)).decode("utf-8", "replace"))
    meta = parser.metadata
    title = meta.get("og:title") or compact(" ".join(parser.title_parts), 300)
    body = compact(" ".join(parser.article_parts)) or meta.get("og:description") or meta.get("description", "")
    urls = []
    for link in parser.links:
        normalized = canonical_url(urljoin(url, link)) if link.startswith(("https://", "//", "/")) else ""
        if normalized.startswith("https://www.youtube.com/watch?v="):
            urls.append(normalized)
    image = None
    if urlsplit(url).hostname in {"www.anantagame.com", "anantagame.com"}:
        image_hosts = {"www.anantagame.com", "anantagame.com", "r.res.easebar.com"}
        candidates = [meta.get("og:image:secure_url"), meta.get("og:image"), *parser.images]
        for candidate in filter(None, candidates):
            image_url = urljoin(url, candidate)
            if uses_trusted_host(image_url, image_hosts) and re.search(
                r"\.(?:png|jpe?g|webp)$", urlsplit(image_url).path, re.I
            ):
                image = image_url
                break
    return title, body, urls, image


class NewsCards(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.source = source
        self.card = None
        self.active_field = None
        self.field_tag = None
        self.field_depth = 0
        self.items = []

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        classes = set((data.get("class") or "").split())
        if self.card is None:
            if tag == "a" and self.source["link_class"] in classes and data.get("href"):
                self.card = {"url": urljoin(self.source["url"], data["href"]), "title": [], "summary": []}
            return
        if self.active_field:
            if tag == self.field_tag:
                self.field_depth += 1
            return
        for field_name, config_key in (("title", "title_class"), ("summary", "description_class")):
            if self.source.get(config_key) in classes:
                self.active_field = field_name
                self.field_tag = tag
                self.field_depth = 1
                break

    def handle_endtag(self, tag):
        if self.active_field and tag == self.field_tag:
            self.field_depth -= 1
            if self.field_depth == 0:
                self.active_field = None
        if tag != "a" or self.card is None:
            return
        card = self.card
        self.card = None
        self.active_field = None
        url = canonical_url(card["url"])
        if urlsplit(url).hostname != urlsplit(self.source["url"]).hostname:
            return
        title = compact(" ".join(card["title"]), 300)
        summary = compact(" ".join(card["summary"]))
        if title:
            match = re.search(r"/(\d{8})/", url)
            self.items.append(News(url, title, summary, date_timestamp(match[1]) if match else None,
                                   article_url=url))

    def handle_data(self, data):
        if self.card is not None and self.active_field:
            self.card[self.active_field].append(data)


def parse_feed(payload):
    root = ET.fromstring(payload)
    if root.tag not in {"rss", "{http://www.w3.org/2005/Atom}feed"}:
        raise ValueError("RSS yoki Atom formatidagi oqim kutilgan edi")
    items = []
    for element in root.findall(".//item") + root.findall("{*}entry"):
        links = element.findall("{*}link")
        url = next((link.get("href") or link.text for link in links
                    if link.get("rel", "alternate") == "alternate" and (link.get("href") or link.text)), None)
        title = compact(element.findtext("{*}title") or "", 300)
        if not url or not title:
            continue
        description = (element.findtext("{*}group/{*}description") or element.findtext("{*}description")
                       or element.findtext("{*}summary") or "")
        published = (element.findtext("{*}published") or element.findtext("{*}pubDate")
                     or element.findtext("{*}updated"))
        items.append(News(canonical_url(url), title, text_only(description), date_timestamp(published)))
    return items


def youtube_text(value):
    return value.get("content") or value.get("simpleText") or "".join(
        run.get("text", "") for run in value.get("runs", [])
    )


def youtube_video_page(payload, channel_id):
    html = payload.decode("utf-8", "replace")
    start = re.search(r"\bvar ytInitialData\s*=\s*", html)
    if not start:
        raise ValueError("YouTube kanal sahifasidan video ro‘yxati topilmadi")
    data, _ = json.JSONDecoder().raw_decode(html, start.end())
    tabs = data.get("contents", {}).get("twoColumnBrowseResultsRenderer", {}).get("tabs", [])
    tab = next((entry["tabRenderer"] for entry in tabs if entry.get("tabRenderer", {}).get("selected")), {})
    browse_id = tab.get("endpoint", {}).get("browseEndpoint", {}).get("browseId")
    if browse_id != channel_id:
        raise ValueError("YouTube kanal ID qiymati mos kelmadi")

    grid = tab.get("content", {}).get("richGridRenderer", {}).get("contents", [])
    units = {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 604800,
             "month": 2592000, "year": 31536000}
    now = int(datetime.now(timezone.utc).timestamp())
    items = []
    for entry in grid:
        content = entry.get("richItemRenderer", {}).get("content", {})
        lockup = content.get("lockupViewModel", {})
        if lockup:
            if lockup.get("contentType") != "LOCKUP_CONTENT_TYPE_VIDEO":
                continue
            metadata = lockup.get("metadata", {}).get("lockupMetadataViewModel", {})
            video_id = lockup.get("contentId", "")
            title = youtube_text(metadata.get("title", {}))
            rows = metadata.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows", [])
            age_labels = [part.get("accessibilityLabel") or youtube_text(part.get("text", {}))
                          for row in rows for part in row.get("metadataParts", [])]
        else:
            video = content.get("videoRenderer", {})
            video_id = video.get("videoId", "")
            title = youtube_text(video.get("title", {}))
            age_labels = [youtube_text(video.get("publishedTimeText", {}))]
        if not title or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            continue
        age = re.search(r"\b(\d+) (second|minute|hour|day|week|month|year)s? ago\b",
                        " ".join(age_labels), re.I)
        if not age:
            continue
        published = now - int(age[1]) * units[age[2].lower()]
        url = f"https://www.youtube.com/watch?v={video_id}"
        items.append(News(url, compact(title, 300), "", published, article_url=url))
    if not items:
        raise ValueError("YouTube kanal sahifasida sanasi aniqlanadigan video topilmadi")
    return items


def collect_feed(url):
    try:
        return parse_feed(read_url(url))
    except RuntimeError as error:
        parts = urlsplit(url)
        channel_id = parse_qs(parts.query).get("channel_id", [""])[0]
        if (str(error) not in {"HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504"}
                or parts.hostname != "www.youtube.com"
                or parts.path != "/feeds/videos.xml"
                or not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel_id)):
            raise
    page = f"https://www.youtube.com/channel/{channel_id}/videos?hl=en"
    return youtube_video_page(read_url(page, allowed_hosts={"www.youtube.com"}), channel_id)


def parse_steam(payload, app_id):
    feed = json.loads(payload)["appnews"]
    if str(feed["appid"]) != str(app_id):
        raise ValueError("Steam ilova ID qiymati mos kelmadi")
    items = []
    for item in feed["newsitems"]:
        if item.get("is_external_url"):
            continue
        url = canonical_url(item["url"])
        if urlsplit(url).hostname not in {"store.steampowered.com", "steamcommunity.com"}:
            continue
        items.append(News(url, compact(item["title"], 300), text_only(item.get("contents", "")),
                          int(item["date"]) if item.get("date") else None))
    return items


def collect(source):
    source_type = source["type"]
    if source_type == "steam":
        endpoint = "https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/"
        query = urlencode({"appid": source["app_id"], "count": 30, "maxlength": 4500})
        return parse_steam(read_url(f"{endpoint}?{query}"), source["app_id"])
    if source_type == "feed":
        return collect_feed(source["url"])
    if source_type == "news_html":
        parser = NewsCards(source)
        parser.feed(read_url(source["url"]).decode("utf-8", "replace"))
        if not parser.items:
            raise ValueError("Yangilik ro‘yxati topilmadi. Sayt tuzilmasi o‘zgargan bo‘lishi mumkin")
        return parser.items
    raise ValueError(f"Noma’lum manba turi: {source_type}")


def enrich(item):
    if item.article_url:
        try:
            _, body, urls, item.image_url = article_details(
                item.article_url, [urlsplit(item.article_url).hostname]
            )
        except (ValueError, RuntimeError):
            return item
        item.summary = body or item.summary
        if not re.search(r"giveaway|winner|contest|repost", item.title + " " + item.summary[:300], re.I):
            item.references = urls
    return item
