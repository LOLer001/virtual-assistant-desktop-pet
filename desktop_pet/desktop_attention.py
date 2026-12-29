"""Timing and short-lived, content-free memory for spontaneous desktop reactions."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from hashlib import blake2s
from random import uniform
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .desktop_screensense import WindowTarget


@dataclass(frozen=True)
class Rhythm:
    dwell: tuple[float, float]
    revisit: tuple[float, float]
    same_page: tuple[float, float]
    new_page: tuple[float, float]
    change: float
    expressions: float


RHYTHMS = {
    "quiet": Rhythm((12, 21), (32, 52), (220, 350), (130, 210), 65, 0.35),
    "natural": Rhythm((5, 10), (15, 26), (80, 145), (43, 76), 20, 0.68),
    "lively": Rhythm((1.5, 2.5), (3.5, 5.5), (19, 24), (10, 14), 10, 0.90),
}
RHYTHM_NAMES = {"quiet": "安静", "natural": "自然", "lively": "活泼"}


def digest(value: str) -> bytes:
    return blake2s(value.encode("utf-8", "replace"), digest_size=16).digest()


def page_id(target: WindowTarget) -> bytes:
    # The filename, tab caption or conversation name must not become a history.
    return digest(f"{target.pid}/{target.window}/{target.title.lstrip('*• ')}")


@dataclass(frozen=True)
class Beat:
    page: bytes
    moment: float
    kind: str
    value: int
    topic: bytes


@dataclass(frozen=True)
class Impression:
    """Pending memory for one bubble. Contains no client text, pixels or generated reply."""

    scene: bytes
    stamp: bytes
    words: frozenset[bytes]
    event: tuple[bytes, str, int] | None
    followable: bool = False
    used_facts: tuple[bytes, ...] = ()


class Attention:
    """Sample stable windows, and spend a separate, slower budget on talking.

    The UI acknowledges delivery between worker jobs. Store opaque signatures,
    bounded counters and trusted event names, never OCR text or frames.
    """

    def __init__(self) -> None:
        self._page = b""
        self._due = 0.0
        self._last_poll = 0.0
        self._last_spoken = b""
        self._same_after = self._new_after = self._change_after = 0.0
        self._recent: deque[tuple[bytes, float]] = deque(maxlen=96)
        self._beats: deque[Beat] = deque(maxlen=24)
        self._paragraphs: deque[tuple[bytes, frozenset[bytes], float]] = deque(maxlen=6)
        self._rate = "natural"
        self._second: tuple[bytes, bytes, float, float] | None = None
        self._covered: tuple[bytes, ...] = ()
        self._last_check: tuple[bytes, float] | None = None
        self._view: tuple[bytes, frozenset[bytes], frozenset[bytes]] | None = None

    def reset_window(self) -> None:
        self._page, self._due = b"", 0.0
        self._second = self._last_check = None
        self._covered = ()
        self._view = None

    def active_rows(self, page: bytes, rows: frozenset[bytes]) -> frozenset[bytes]:
        """Identify what changed in place using only the last visible row signatures."""
        previous = self._view
        changed = frozenset()
        if previous and previous[0] == page and previous[1] & rows:
            added = rows - previous[1]
            if not added:
                changed = previous[2] & rows
            elif len(added) <= max(3, len(rows) // 3):
                changed = added
        self._view = page, rows, changed
        return changed

    def ready(self, target: WindowTarget, now: float, rate: str) -> bool:
        page = page_id(target)
        pace = RHYTHMS[rate]
        if rate != self._rate:
            self._same_after = self._new_after = self._change_after = 0.0
            self._rate = rate
            self._second = None
            self.reset_window()
        # Gaps include sleep, menus, focus mode, and long captures. Dwell again.
        if page != self._page or now - self._last_poll > 35:
            self.reset_window()
            self._page = page
            self._due = now + uniform(*pace.dwell)
        self._last_poll = now
        if now < self._due:
            return False
        self._due = now + (uniform(4, 7) if self.awaiting_result(page, now) else uniform(*pace.revisit))
        return True

    def recheck(self, now: float, delay: float) -> None:
        self._due = min(self._due, now + delay)

    def _speak_at(self, page: bytes, transition: bool) -> float:
        if transition:
            return self._change_after
        return self._same_after if page == self._last_spoken else self._new_after

    def can_speak(self, page: bytes, now: float, *, transition: bool = False) -> bool:
        return now >= self._speak_at(page, transition)

    def ready_to_react(self, page: bytes, now: float, *, transition: bool, milestone: bool) -> bool:
        # A short-lived completion or near-finished job in a new client can
        # otherwise disappear during the longer pause for ordinary comments.
        lively = self._rate == "lively"
        priority = transition or (lively and milestone and page != self._last_spoken)
        available = self._speak_at(page, priority)
        if now >= available:
            return True
        if lively:
            # Re-read when the pause ends. Do not queue stale words or images.
            self._due = min(self._due, available)
        return False

    def seen(self, key: bytes, now: float) -> bool:
        return any(key == item and now < until for item, until in self._recent)

    def remember(self, key: bytes, now: float, seconds: float) -> None:
        self._recent.append((key, now + seconds))

    def spoke(self, page: bytes, now: float, rate: str) -> None:
        pace = RHYTHMS[rate]
        self._last_spoken = page
        self._same_after = now + uniform(*pace.same_page)
        self._new_after = now + uniform(*pace.new_page)
        self._change_after = now + pace.change

    @staticmethod
    def shingles(text: str) -> frozenset[bytes]:
        # Ignore minor edits or a scrolling overlap. Only short hashes live past this tick.
        if len(text) < 18:
            return frozenset()
        return frozenset(digest(text[i:i + 5])[:8] for i in range(min(len(text) - 4, 400)))

    def overlaps(self, page: bytes, text: str, now: float) -> bool:
        current = self.shingles(text)
        if not current:
            return False
        return any(seen_page == page and now - at < 600
                   and len(current & old) >= 0.77 * max(len(current), len(old))
                   for seen_page, old, at in self._paragraphs)

    def awaiting_result(self, page: bytes, now: float) -> bool:
        """Briefly revisit an unfinished task, only on its original page."""
        if self._rate != "lively" or page != self._last_spoken:
            return False
        latest = next((b for b in reversed(self._beats) if b.page == page), None)
        return bool(latest and latest.kind in {"progress", "last_bit"} and now - latest.moment < 75)

    def followup_due(self, page: bytes, now: float, scene: bytes | None = None) -> bool:
        """Allow one new thought after the same subject has stayed in view."""
        if self._second is None:
            return False
        origin, subject, earliest, latest = self._second
        return (page == origin and earliest <= now < latest and
                (scene is None or subject == scene) and self.can_speak(page, now))

    def take_second_look(self, page: bytes, scene: bytes, now: float) -> tuple[bytes, ...]:
        """One fresh read of unused facts on an uninterrupted page. No text is replayed."""
        if not self.followup_due(page, now, scene):
            return ()
        covered, self._covered = self._covered, ()
        self._second = None
        return covered

    def retry_delay(self, key: bytes, now: float, reason: str) -> float:
        """Do not let a malformed first answer silence a lively window for minutes."""
        usual = 95 if reason in {"quiet", "unsafe"} else 30
        if self._rate != "lively" or reason in {"unsafe", "quiet", "copied"}:
            return usual
        if self._last_check and self._last_check[0] == key and now < self._last_check[1]:
            return 95
        self._last_check = key, now + 120
        return uniform(12, 18)

    def delivered(self, page: bytes, note: Impression, line: str, rate: str, now: float) -> None:
        self._second = self._last_check = None
        self._covered = ()
        if rate == "lively" and note.followable:
            self._second = (page, note.scene, now + uniform(38, 55), now + 145)
            self._covered = note.used_facts
        self.remember(b"line/" + digest(line), now, 360 if rate == "lively" else 1200)
        self.remember(b"topic/" + note.scene, now, 900 if note.event else 1500)
        if note.stamp:
            self.remember(page + note.stamp, now, 480)
        if note.event:
            topic, kind, value = note.event
            self.note(page, topic, now, kind, value)
        elif note.words:
            self._paragraphs.append((page, note.words, now))
        self.spoke(page, now, rate)

    def previous(self, page: bytes, topic: bytes, now: float) -> Beat | None:
        return next((item for item in reversed(self._beats)
                     if item.page == page and item.topic == topic and now - item.moment < 900), None)

    def note(self, page: bytes, topic: bytes, now: float, kind: str, value: int) -> None:
        self._beats.append(Beat(page, now, kind, value, topic))
