"""Read public announcements and verified global resets from codex-reset.com."""

from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import json
import re
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from .connectors import _NoRedirect


_ORIGIN = "https://codex-reset.com/"
_TIMELINE = _ORIGIN + "api/timeline"
_FORECAST = _ORIGIN + "api/forecast"
_USER_AGENT = "VirtualAssistantDesktopPet/1.0 (+https://github.com/LOLer001/virtual-assistant-desktop-pet)"
_MAX_BYTES = 1024 * 1024
_POST_ID = re.compile(r"[0-9]{5,25}")
_ORIGINAL_POST = re.compile(r"https://(?:x|twitter)\.com/thsottiaux/status/([0-9]{5,25})")


class ResetFeedError(OSError):
    """The reset source could not provide a trustworthy snapshot."""

    def __init__(self, message: str, *, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(frozen=True)
class ResetUpdate:
    key: str
    published_at: datetime
    scheduled_for: datetime | None
    kind: str
    source_url: str
    schedule_kind: str | None = None


def _retry_delay(value: str | None) -> float | None:
    if not value:
        return None
    if re.fullmatch(r"[0-9]{1,10}", value.strip()):
        return float(value)
    try:
        deadline = parsedate_to_datetime(value)
        if deadline.tzinfo is not None:
            return max(0.0, (deadline - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _read_json(url: str) -> dict:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": _USER_AGENT})
    try:
        # Both callers load a fixed endpoint, and redirect handling cannot leave that endpoint.
        with build_opener(_NoRedirect()).open(request, timeout=8) as response:
            if response.headers.get_content_type() != "application/json":
                raise ResetFeedError("Codex Reset did not return JSON.")
            body = response.read(_MAX_BYTES + 1)
        if len(body) > _MAX_BYTES:
            raise ResetFeedError("Codex Reset returned too much data.")
        data = json.loads(body)
    except ResetFeedError:
        raise
    except HTTPError as error:
        delay = _retry_delay(error.headers.get("Retry-After")) if error.code == 429 and error.headers else None
        error.close()
        raise ResetFeedError("Codex Reset rejected the request.", retry_after=delay) from error
    except (OSError, HTTPException, ValueError, RecursionError) as error:
        raise ResetFeedError("Could not read Codex Reset.") from error
    if not isinstance(data, dict):
        raise ResetFeedError("Codex Reset returned an invalid snapshot.")
    return data


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(UTC) if stamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _post_id(value: object) -> str | None:
    return value if isinstance(value, str) and _POST_ID.fullmatch(value) else None


def _post_url(value: object) -> str | None:
    match = _ORIGINAL_POST.fullmatch(value) if isinstance(value, str) else None
    return f"https://x.com/thsottiaux/status/{match[1]}" if match else None


def _confirmed_reset(event: object) -> ResetUpdate | None:
    if not isinstance(event, dict) or (
        event.get("type") != "reset" or event.get("group") != "reset"
        or event.get("scope", "global") != "global" or event.get("preview", False) is not False
        or event.get("confirmed", event.get("announcement_state") == "announced") is not True
    ):
        return None
    event_id = _post_id(event.get("id"))
    published_at = _timestamp(event.get("announced_at"))
    if event_id and published_at:
        source = _post_url(event.get("url")) or (_ORIGIN + "timeline/")
        return ResetUpdate(f"reset:{event_id}", published_at, None, "reset", source)
    return None


def _latest_verified_alert(alert: object) -> ResetUpdate | None:
    if not isinstance(alert, dict) or alert.get("kind") != "reset" or alert.get("state") != "confirmed":
        return None
    event_id = _post_id(alert.get("id"))
    confirmation_source = _post_url(alert.get("confirmation_url"))
    confirmed_at = _timestamp(alert.get("confirmed_at")) if confirmation_source else None
    published_at = confirmed_at or _timestamp(alert.get("source_at"))
    if event_id and published_at:
        source = (confirmation_source if confirmed_at else _post_url(alert.get("url"))) or (_ORIGIN + "timeline/")
        return ResetUpdate(f"reset:{event_id}", published_at, None, "reset", source)
    return None


def _official_announcement(signal: object) -> ResetUpdate | None:
    # The site's browser countdown uses this structured commitment, separate from model forecasts.
    if not isinstance(signal, dict) or signal.get("signal_type") not in ("dated_commitment", "promise"):
        return None
    event_id = _post_id(signal.get("tweet_id"))
    published_at = _timestamp(signal.get("at"))
    source = _post_url(signal.get("url"))
    if not event_id or not published_at or source != f"https://x.com/thsottiaux/status/{event_id}":
        return None

    target = schedule_kind = None
    window = signal.get("window")
    if signal["signal_type"] == "dated_commitment" and isinstance(window, dict):
        start = _timestamp(window.get("start_at"))
        end = _timestamp(window.get("end_at"))
        declared_target = _timestamp(window.get("target_at"))
        if start and end and start < end and end > published_at:
            if (window.get("target_kind") == "center" and declared_target and start <= declared_target <= end
                    and declared_target > published_at):
                target, schedule_kind = declared_target, "center"
            else:
                target, schedule_kind = end, "deadline"
    return ResetUpdate(f"announced:{event_id}", published_at, target, "announced", source, schedule_kind)


def fetch_reset_updates() -> tuple[ResetUpdate, ...]:
    """Read the public timeline and active announcement, in newest-first order."""
    timeline = _read_json(_TIMELINE)
    forecast = _read_json(_FORECAST)
    if not isinstance(timeline.get("events"), list) or "official_signal" not in forecast:
        raise ResetFeedError("Codex Reset omitted required fields.")

    updates = {}
    for row in timeline["events"]:
        if update := _confirmed_reset(row):
            updates[update.key] = update
    if alert := _latest_verified_alert(forecast.get("latest_alert")):
        current = updates.get(alert.key)
        if current is None or alert.published_at >= current.published_at:
            updates[alert.key] = alert
    if announcement := _official_announcement(forecast["official_signal"]):
        updates[announcement.key] = announcement

    published_posts = set()
    results = []
    for item in sorted(updates.values(), key=lambda event: event.published_at, reverse=True):
        if item.kind == "reset" and item.source_url.startswith("https://x.com/"):
            if item.source_url in published_posts:
                continue
            published_posts.add(item.source_url)
        results.append(item)
    return tuple(results)
