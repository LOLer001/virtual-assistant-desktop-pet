"""Validate settings and assemble public-source news tables."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import html
from pathlib import Path
import re
import unicodedata
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import xml.etree.ElementTree as ET


DEFAULT_FEEDS = (
    "https://feeds.bbci.co.uk/news/world/rss.xml",
    "https://www.pbs.org/newshour/feeds/rss/headlines",
    "https://www.lemonde.fr/en/international/rss_full.xml",
)
PUBLIC_WORK = re.compile(r"https://www\.bilibili\.com/(?:video/BV[A-Za-z0-9]{10}|read/cv[1-9][0-9]*|opus/[1-9][0-9]*)/?$")
PUBLIC_ID = re.compile(r"BV[A-Za-z0-9]{10}|cv[1-9][0-9]*|opus:[1-9][0-9]*")
_SECRET = re.compile(
    r"\b(?:sk|rk|pk)[_-][a-z0-9_-]{8,}|\bbearer\s+\S+|"
    r"(?:手机号|密码|令牌|密钥|验证码|cookie|token|password)\s*[:：=]|"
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
_CLOCK = re.compile(rf"(?<![0-9])({_HOUR})(?:\s*[:：]([0-5][0-9])|\s*点(?:(半)|\s*({_MINUTE})分?)?)(?![0-9])")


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
    normalized = unicodedata.normalize("NFKC", value)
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
    directory = "video" if item_id.startswith("BV") else "read" if item_id.startswith("cv") else "opus"
    if url.rstrip("/") != "https://www.bilibili.com/" + directory + "/" + item_id.removeprefix("opus:"):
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
        for key, maximum in (("cid", 2 ** 63 - 1), ("duration_seconds", 86400), ("part", 1000)):
            amount = value.get(key)
            if type(amount) is int and 0 < amount <= maximum:
                item[key] = amount
    return item


def daily_time(value: object) -> str | None:
    if not isinstance(value, str) or not (match := _CLOCK.fullmatch(value.strip())):
        return None
    hour, minute, half, chinese_minute = match.groups()
    return f"{_clock_number(hour):02d}:{_clock_number(minute or chinese_minute or ('30' if half else '0')):02d}"


def _clock_number(value: str) -> int:
    if value.isascii():
        return int(value)
    first, has_ten, last = value.replace("两", "二").partition("十")
    if not has_ten:
        return _CHINESE_DIGITS.index(first)
    return (10 * (_CHINESE_DIGITS.index(first) if first else 1)
            + (_CHINESE_DIGITS.index(last) if last else 0))


def mentioned_time(evidence: str, time: str) -> bool:
    for match in _CLOCK.finditer(evidence):
        original = daily_time(match.group())
        prefix = evidence[max(0, match.start() - 5):match.start()].strip()
        if original is None:
            continue
        original_hour = int(original[:2])
        evening = any(prefix.endswith(word) for word in ("下午", "傍晚", "晚上", "晚"))
        if evening and original_hour < 12:
            original = f"{original_hour + 12:02d}{original[2:]}"
        elif original_hour == 12 and prefix.endswith(("晚上", "晚")):
            original = "00" + original[2:]
        if time == original:
            return True
    return False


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
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _secure_url(newurl):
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
    if not data or len(data) > 1024 * 1024 or b"\x00" in data or b"<!DOCTYPE" in data.upper():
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


def collect_headlines(feeds: list[str] | tuple[str, ...], now: datetime) -> list[dict]:
    opener = build_opener(_FeedRedirect())
    records = []
    for feed in feeds[:8]:
        if not _secure_url(feed):
            continue
        try:
            request = Request(feed, headers={"User-Agent": "DesktopPet/1.0 RSS reader"})
            with opener.open(request, timeout=9) as response:
                data = response.read(1024 * 1024 + 1)
            records.extend(parse_headlines(data, now, urlsplit(feed).netloc))
        except (URLError, OSError, ValueError, ET.ParseError):
            continue
    records.sort(key=lambda entry: entry["posted"], reverse=True)
    unique = {}
    for record in records:
        unique.setdefault(record["link"], record)
    return list(unique.values())[:22]


def _spreadsheet_cell(value: str) -> str:
    return "'" + value if value.lstrip().startswith(("=", "+", "@", "-")) else value


def write_news_table(path: Path, headlines: list[dict], display_zone) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as output:
        rows = csv.writer(output)
        rows.writerow(("发布时间", "标题", "来源", "原文链接"))
        for entry in headlines:
            rows.writerow((entry["posted"].astimezone(display_zone).isoformat(timespec="minutes"),
                           _spreadsheet_cell(entry["title"]), _spreadsheet_cell(entry["source"]), entry["link"]))
