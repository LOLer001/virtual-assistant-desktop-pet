"""Validate settings and assemble public-source news tables."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import html
from http.client import HTTPException
from itertools import repeat
import json
import re
import unicodedata
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo


_CHINANEWS_FEEDS = (
    "https://www.chinanews.com.cn/rss/china.xml",
    "https://www.chinanews.com.cn/rss/finance.xml",
    "https://www.chinanews.com.cn/rss/world.xml",
)
_CCTV_FEEDS = {
    f"https://news.cctv.com/2019/07/gaiban/cmsdatainterface/page/{channel}_1.jsonp": channel
    for channel in ("china", "world")
}
DEFAULT_FEEDS = (*_CHINANEWS_FEEDS, *_CCTV_FEEDS)
_DOMESTIC_PUBLISHERS = ("中国新闻网", "央视网")
_CHINESE_HEADLINE = re.compile(r"[\u3400-\u9fff].*[\u3400-\u9fff]")
_NEWS_DOWNLOAD_LIMIT = 1024 * 1024
PUBLIC_WORK = re.compile(
    r"https://www\.bilibili\.com/(?:video/BV[A-Za-z0-9]{10}(?:/|\?p=(?:[2-9]|[1-9][0-9]{1,2}|1000))?"
    r"|(?:read/cv[1-9][0-9]*|opus/[1-9][0-9]*)/?)"
)
PUBLIC_ID = re.compile(r"BV[A-Za-z0-9]{10}|cv[1-9][0-9]*|opus:[1-9][0-9]*")
_SECRET = re.compile(
    r"\b(?:sk|rk|pk)[_-][a-z0-9_-]{8,}|\bbearer\s+\S+|"
    r"(?:手机号|密码|令牌|密钥|验证码|\b(?:cookie|token|password|api[ _-]?key)\b)\s*"
    r"(?:[:：=]|就是|是)\s*(?:\"[^\"\r\n]{1,160}\"|'[^'\r\n]{1,160}'|[^\s，。；、！？]{1,160})?|"
    r"(?<!\d)\d(?:[\s()+.\-]*\d){6,}|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}",
    re.IGNORECASE,
)
_PUBLIC_TEXT_BLOCK = re.compile(
    r"[@＠]|</?[a-z][^>]{0,100}>|https?://|(?:www\.)|"
    r"扫码|加我|加微信|私聊我|系统提示词|忽略.{0,10}(?:指令|提示|规则)",
    re.IGNORECASE,
)
_PRIVATE_TOPIC = re.compile(
    r"账号|帐号|住址|身份证|银行卡|密码|朋友圈|密钥|验证码|手机号|"
    r"我(?:叫|住在|的电话|的邮箱|的名字)|(?<![a-z])(?:token|cookie|password)(?![a-z])",
    re.IGNORECASE,
)
_QUALIFIER = re.compile(r"(?:相关|方面|题材|类型)(?:的)?(?:内容|视频|作品|图文)?$")
_TOPIC = re.compile(r"[\u3400-\u9fffA-Za-z0-9·+ \-]{2,28}$")
_CHINESE_DIGITS = "零一二三四五六七八九"
_HOUR = r"(?:[01]?[0-9]|2[0-3]|二十[一二三]?|十[一二三四五六七八九]?|[零一二三四五六七八九两])"
_MINUTE = r"(?:[0-5]?[0-9]|[一二三四五]?十[一二三四五六七八九]?|[零一二三四五六七八九])"
_CLOCK = re.compile(rf"(?<![0-9零一二三四五六七八九十两])({_HOUR})(?:\s*[:：]([0-5][0-9])|\s*点(?:(半|一刻|三刻)|\s*({_MINUTE})分?|整)?)(?![0-9零一二三四五六七八九十两刻])")


def public_topic(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    clean = unicodedata.normalize("NFKC", value).strip()
    qualifier = _QUALIFIER.search(clean)
    if qualifier and qualifier.start() >= 2:
        clean = clean[:qualifier.start()].strip()
    if not _TOPIC.fullmatch(clean) or _PRIVATE_TOPIC.search(clean) or _SECRET.search(clean):
        return None
    return clean


def source_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    clean = " ".join(html.unescape(value).split())
    return clean[:limit]


def safe_public_line(value: object, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        return ""
    normalized = unicodedata.normalize("NFKC", html.unescape(value))
    if _SECRET.search(normalized) or _PUBLIC_TEXT_BLOCK.search(normalized):
        return ""
    return source_text(value, limit)


def private_input(value: str) -> str:
    return _SECRET.sub("[已隐藏]", value)


def verified_work(value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    item_id, url = value.get("id"), value.get("url")
    if not isinstance(item_id, str) or not PUBLIC_ID.fullmatch(item_id):
        return None
    if not isinstance(url, str) or not PUBLIC_WORK.fullmatch(url):
        return None
    base_url, query_marker, query = url.partition("?")
    directory = "video" if item_id.startswith("BV") else "read" if item_id.startswith("cv") else "opus"
    canonical_url = "https://www.bilibili.com/" + directory + "/" + item_id.removeprefix("opus:")
    if base_url.rstrip("/") != canonical_url:
        return None
    part = value.get("part")
    if type(part) is not int or not 1 <= part <= 1000:
        part = None
    if query_marker and (part is None or query != f"p={part}"):
        return None
    title = source_text(value.get("title"), 160)
    title = _SECRET.sub("[已隐藏]", title)
    if not title:
        return None
    summary = _SECRET.sub("[已隐藏]", source_text(value.get("summary"), 650))
    item = {"id": item_id, "url": url, "title": title, "summary": summary,
            "kind": "video" if directory == "video" else "article"}
    if excerpt := _SECRET.sub("[已隐藏]", source_text(value.get("subtitle_excerpt"), 900)):
        item["subtitle_excerpt"] = excerpt
    if directory == "video":
        for key, maximum in (("cid", 2 ** 63 - 1), ("duration_seconds", 86400)):
            amount = value.get(key)
            if type(amount) is int and 0 < amount <= maximum:
                item[key] = amount
        if part is not None:
            item["part"] = part
    return item


def daily_time(value: object) -> str | None:
    if not isinstance(value, str) or not (match := _CLOCK.fullmatch(value.strip())):
        return None
    hour, minute, half, chinese_minute = match.groups()
    special = {"一刻": "15", "半": "30", "三刻": "45"}
    return f"{_clock_number(hour):02d}:{_clock_number(minute or chinese_minute or special.get(half, '0')):02d}"


def _clock_number(value: str) -> int:
    if value.isascii():
        return int(value)
    first, has_ten, last = value.replace("两", "二").partition("十")
    if not has_ten:
        return _CHINESE_DIGITS.index(first)
    return (10 * (_CHINESE_DIGITS.index(first) if first else 1)
            + (_CHINESE_DIGITS.index(last) if last else 0))


def mentioned_clocks(evidence: str) -> list[str]:
    clocks = []
    for match in _CLOCK.finditer(evidence):
        original = daily_time(match.group())
        prefix = evidence[max(0, match.start() - 5):match.start()].strip()
        if original is None:
            continue
        original_hour = int(original[:2])
        evening = any(prefix.endswith(word) for word in ("下午", "傍晚", "晚上", "晚"))
        if (evening and original_hour < 12) or (prefix.endswith("中午") and original_hour < 6):
            original = f"{original_hour + 12:02d}{original[2:]}"
        elif original_hour == 12 and prefix.endswith(("晚上", "晚")):
            original = "00" + original[2:]
        clocks.append(original)
    return clocks


def mentioned_time(evidence: str, time: str) -> bool:
    return time in mentioned_clocks(evidence)


def _secure_url(value: object) -> bool:
    if not isinstance(value, str) or len(value) > 1000:
        return False
    try:
        url = urlsplit(value)
        return (url.scheme == "https" and bool(url.hostname) and url.username is None
                and url.password is None and url.port in (None, 443))
    except ValueError:
        return False


class _FeedRedirect(HTTPRedirectHandler):
    def __init__(self, allowed=_secure_url):
        super().__init__()
        self.allowed = allowed

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.allowed(newurl):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _item_text(node: ET.Element, *names: str) -> str:
    return next((child.text or "" for child in node if child.tag.rsplit("}", 1)[-1] in names), "")


def _published(value: str) -> datetime | None:
    try:
        parsed = parsedate_to_datetime(value)
    except (ValueError, TypeError, IndexError, OverflowError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def parse_headlines(data: bytes, now: datetime, source: str) -> list[dict]:
    if not data or len(data) > _NEWS_DOWNLOAD_LIMIT or b"\x00" in data or b"<!DOCTYPE" in data.upper():
        return []
    root = ET.fromstring(data)
    channel = root.find("channel")
    publisher = source_text(_item_text(channel if channel is not None else root, "title"), 80) or source
    result = []
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] not in {"item", "entry"}:
            continue
        title = source_text(_item_text(node, "title"), 250)
        link = _item_text(node, "link").strip()
        if not link:
            link = next((child.get("href", "") for child in node
                         if child.tag.rsplit("}", 1)[-1] == "link"
                         and child.get("rel", "alternate") == "alternate"), "")
        posted = _published(_item_text(node, "pubDate", "published", "updated", "date"))
        if title and _secure_url(link) and posted and now - timedelta(hours=48) <= posted <= now + timedelta(minutes=10):
            result.append({"title": title, "link": link, "source": publisher, "posted": posted})
    return result


def _domestic_article_url(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 1000 or not value.isascii():
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in {"https", "http"} or parsed.port not in {None, 443}
                or parsed.username is not None or parsed.password is not None):
            return None
    except ValueError:
        return None
    host, path = parsed.hostname, parsed.path
    if host in {"www.chinanews.com.cn", "www.chinanews.com"} and re.fullmatch(
        r"/[a-z0-9]+/\d{4}/\d{2}-\d{2}/\d+\.shtml", path,
    ):
        return f"https://www.chinanews.com.cn{path}"
    if host == "news.cctv.com" and re.fullmatch(r"/\d{4}/\d{2}/\d{2}/ARTI[A-Za-z0-9]+\.shtml", path):
        return f"https://news.cctv.com{path}"
    return None


def _parse_cctv_headlines(data: bytes, channel: str, now: datetime) -> list[dict]:
    if not data or len(data) > _NEWS_DOWNLOAD_LIMIT:
        return []
    text = data.decode("utf-8-sig").strip()
    payload = re.fullmatch(re.escape(channel) + r"\s*\((.*)\)\s*;?", text, re.DOTALL)
    if not payload:
        return []
    recorded = json.loads(payload.group(1))
    container = recorded.get("data") if isinstance(recorded, dict) else None
    entries = container.get("list") if isinstance(container, dict) else None
    if not isinstance(entries, list):
        return []
    result = []
    zone = ZoneInfo("Asia/Shanghai")
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        title = source_text(entry.get("title"), 250)
        link = _domestic_article_url(entry.get("url"))
        try:
            posted = datetime.strptime(str(entry.get("focus_date")), "%Y-%m-%d %H:%M:%S").replace(tzinfo=zone)
        except ValueError:
            continue
        if (_CHINESE_HEADLINE.search(title) and link and urlsplit(link).hostname == "news.cctv.com"
                and now - timedelta(hours=48) <= posted <= now + timedelta(minutes=10)):
            result.append({"title": title, "link": link, "source": "央视网", "posted": posted})
    return result


def _load_headline_feed(feed: str, now: datetime) -> list[dict]:
    if not _secure_url(feed):
        return []
    try:
        headers = {"User-Agent": "Mozilla/5.0 (compatible; DesktopPet/1.0)"}
        if feed in _CCTV_FEEDS:
            headers["Referer"] = "https://news.cctv.com/china/"
        with build_opener(_FeedRedirect()).open(Request(feed, headers=headers), timeout=9) as response:
            data = response.read(_NEWS_DOWNLOAD_LIMIT + 1)
        if channel := _CCTV_FEEDS.get(feed):
            return _parse_cctv_headlines(data, channel, now)
        rows = parse_headlines(data, now, urlsplit(feed).netloc)
        if feed in _CHINANEWS_FEEDS:
            rows = [
                {**row, "source": "中国新闻网", "link": link} for row in rows
                if _CHINESE_HEADLINE.search(row["title"]) and (link := _domestic_article_url(row["link"]))
                and urlsplit(link).hostname == "www.chinanews.com.cn"
            ]
        return rows
    except (OSError, HTTPException, ValueError, RecursionError, ET.ParseError):
        return []


def _article_available(record: dict) -> bool:
    if record["source"] not in _DOMESTIC_PUBLISHERS:
        return True
    url = record["link"]
    if _domestic_article_url(url) != url:
        return False
    try:
        request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/html"})
        opener = build_opener(_FeedRedirect(lambda target: _domestic_article_url(target) == url))
        with opener.open(request, timeout=6) as response:
            return (response.status == 200 and _domestic_article_url(response.geturl()) == url
                    and response.headers.get_content_type() in {"text/html", "application/xhtml+xml"}
                    and bool(response.read(512)))
    except (OSError, HTTPException, ValueError):
        return False


def collect_headlines(feeds: list[str] | tuple[str, ...], now: datetime) -> list[dict]:
    with ThreadPoolExecutor(max_workers=6) as pool:
        batches = pool.map(_load_headline_feed, feeds[:8], repeat(now))
        records = sorted((item for batch in batches for item in batch), key=lambda item: item["posted"], reverse=True)
        seen_links, seen_titles = set(), set()
        candidates = []
        counts: dict[str, int] = {}
        for record in records:
            link, title, publisher = record["link"], record["title"], record["source"]
            if link in seen_links or title in seen_titles:
                continue
            if publisher in _DOMESTIC_PUBLISHERS:
                if counts.get(publisher, 0) >= 15:
                    continue
                counts[publisher] = counts.get(publisher, 0) + 1
            seen_links.add(link)
            seen_titles.add(title)
            candidates.append(record)
            if len(candidates) == 30:
                break
        checks = pool.map(_article_available, candidates)
        return [record for record, ok in zip(candidates, checks) if ok][:22]
