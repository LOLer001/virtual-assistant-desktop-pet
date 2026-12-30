"""Reconstruct a bounded reading from one foreground observation.

Geometry stays on the device. A field is sent together with its value, or
not at all. A side of a conversation never identifies the person speaking.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import unicodedata

from .desktop_attention import digest


@dataclass(frozen=True, slots=True)
class Scene:
    kind: str = "正文"
    lines: tuple[str, ...] = field(default=(), repr=False)
    roles: tuple[str, ...] = ()
    primary: int = 0

    def structure(self, material: list[str]) -> dict:
        if not self.lines or tuple(material) != self.lines or not 0 <= self.primary < len(self.lines):
            return {}
        result = {"类型": self.kind, "重点": str(self.primary + 1)}
        if self.roles and len(self.roles) == len(self.lines):
            result["分组"] = {str(i): role for i, role in enumerate(self.roles, 1)}
        return result


def _groups(rows):
    """Cluster aligned fragments using actual line heights, not a global pixel tolerance."""
    bands = []
    for item in sorted(rows, key=lambda v: v.y + v.height * .5):
        mid = item.y + item.height * .5
        if (not bands or mid - bands[-1][0] > .56 * min(item.height, bands[-1][1])):
            bands.append((mid, item.height, []))
        bands[-1][2].append(item)
    return [sorted(band, key=lambda v: v.x) for _, _, band in bands]


def _near(a, b):
    return min(abs(a.x - b.x), abs(a.x + a.width - b.x - b.width),
               abs(a.x + a.width / 2 - b.x - b.width / 2)) <= min(.027, .45 * max(a.width, b.width))


_VALUE = re.compile(r"[+\-−↑↓]?\s*\d{1,4}(?:\.\d{1,4})?\s*(?:%|％|‰|度|米|秒|分钟|小时|次|件|个|万|亿|℃|°C|ms|k?m|[KMGT]?B)?", re.I)
_LABEL = re.compile(r"(?=.{2,16}$)(?=.*[一-鿿A-Za-z])[一-鿿A-Za-z /（）()·%]+[：:]?$")


def _number(cell):
    return bool(_VALUE.fullmatch(unicodedata.normalize("NFKC", cell.text).strip()))


def _label(cell, allowed):
    word = cell.text.strip()
    return bool(_LABEL.fullmatch(word) and allowed(word))


def _matrix(bands, allowed):
    # Require a header and a second aligned row, not merely two adjacent numbers.
    for hi, headers in enumerate(bands[:-2]):
        headings = [h for h in headers if _label(h, allowed)]
        if len(headings) < 2:
            continue
        matches = []
        for band in bands[hi + 1:hi + 15]:
            if band[0].y - headers[0].y > .45:
                break
            cells = []
            for col, h in enumerate(headings):
                hits = [cell for cell in band if _number(cell) and _near(cell, h)]
                if len(hits) == 1 and sum(_near(hits[0], k) for k in headings) == 1:
                    cells.append((col, h, hits[0]))
            if len(cells) < 2:
                if matches or band[0].y - headers[0].y > .095:
                    break
                continue
            labels = [cell for cell in band if cell.x + cell.width < cells[0][2].x and _label(cell, allowed)]
            if len(labels) != 1:
                continue
            matches.append((labels[0], cells))
        for label, cells in matches:
            shared = [c for c in cells if any(label is not peer and _near(label, peer)
                      and any(d[0] == c[0] for d in group) for peer, group in matches)]
            if len(shared) >= 2:
                text = "｜".join([label.text, *(h.text + "：" + v.text for _, h, v in shared[:4])])
                yield hi, label, text


_INLINE = re.compile(r"(.{2,16}?)(?:\s*[:：]\s*|\s+|(?=[+−\-↑↓\d]))(" + _VALUE.pattern + r")", re.I)


def _pairs(bands, allowed):
    # Pair only immediately adjacent cells. Never bridge a hidden, suppressed
    # or unrecognised column to manufacture a label/value association.
    groups = []
    for band in bands:
        pairs = []
        for k, label in enumerate(band):
            # Windows OCR can return a whole field, not just its label.
            inline = _INLINE.fullmatch(label.text.strip())
            if inline and _LABEL.fullmatch(inline[1]) and allowed(label.text) and allowed(inline[1]):
                pairs.append((label, label, inline[1].rstrip(":：") + "：" + inline[2]))
            elif k + 1 < len(band):
                value = band[k + 1]
                gap = value.x - label.x - label.width
                if -.004 <= gap <= .07 and _label(label, allowed) and _number(value):
                    pairs.append((label, value, label.text.rstrip(":：") + "：" + value.text))
        if pairs:
            groups.append(pairs)
    for i, group in enumerate(groups):
        supported = []
        for name, value, field_text in group:
            if len(group) >= 2 or any(
                    i != j and abs(name.y - n.y) < .13 and _near(name, n) and _near(value, v)
                    for j, peer in enumerate(groups) for n, v, _ in peer):
                supported.append((name, field_text))
        if supported:
            yield -1, supported[0][0], "｜".join(s for _, s in supported[:4])


def measurements(rows, allowed, point=None, focus=frozenset()) -> Scene:
    """Bind cell values to labels before generic menu suppression removes small cells."""
    bands = _groups(v for v in rows if .075 < v.y + v.height / 2 < .91 and v.width < .55)
    candidates = list(_matrix(bands, allowed))
    if not candidates:
        candidates = list(_pairs(bands, allowed))
    candidates = [(i, r, s) for i, r, s in candidates if len(s) <= 180 and allowed(s)]
    if not candidates:
        return Scene()

    def interest(item):
        _, row, text = item
        ref = digest(re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)))
        y = row.y + row.height / 2
        return (ref in focus, -abs(y - (point[1] if point else .5)), len(text))

    hi, anchor, text = max(candidates, key=interest)
    # One visible dataset, not a combination of unrelated cards in two columns.
    nearby = [(r, s) for i, r, s in candidates if i == hi and abs(r.y - anchor.y) <= .15
              and (r is anchor or _near(anchor, r))]
    chosen = sorted(nearby, key=lambda pair: abs(pair[0].y - anchor.y))[:4]
    lines = tuple(dict.fromkeys(s for r, s in sorted(chosen, key=lambda pair: pair[0].y)))
    return Scene("表格" if hi >= 0 else "指标", lines, (), lines.index(text))


def _slices(text: str):
    """Keep complete clauses where possible, never silently drop an entire long message."""
    while len(text) > 230:
        cut = max((k + 1 for k, ch in enumerate(text[:220]) if ch in "。！？!?；;\n"), default=0)
        if cut < 65:
            cut = 215
        yield text[:cut].strip()
        text = text[cut:].strip()
    if text:
        yield text


def _overlaps(a, b):
    dx = min(a.x + a.width, b.x + b.width) - max(a.x, b.x)
    dy = min(a.y + a.height, b.y + b.height) - max(a.y, b.y)
    return dx > .45 * min(a.width, b.width) and dy > .45 * min(a.height, b.height)


def conversation(visual, clean, name_pattern, *, verify_visible: bool = False) -> Scene:
    # Preserve the previous contact rail, header, and composer exclusion zones.
    bubbles = [v for v in visual if v.lane in {"outgoing", "incoming"} and .12 <= v.y
               and v.y + v.height <= .84 and v.x + v.width * .5 > .24 and v.x < .94]
    entries = list(bubbles)
    for v in visual:
        if (v.lane or not .16 <= v.y or v.y + v.height >= .76 or not .32 <= v.x < .82
                or v.width < .095 or len(v.text) < 6 or name_pattern.search(v.text)):
            continue
        if bubbles and (len(re.sub(r"[\W_]", "", v.text)) < 7
                        or min(abs(v.y - b.y) for b in bubbles) > (.17 if len(bubbles) >= 2 else .26)):
            continue
        if any(_overlaps(v, old) or (abs(v.y - old.y) < .01 and (v.text in old.text or old.text in v.text))
               for old in entries):
            continue
        entries.append(v)

    parts = []
    previous = None
    for row in sorted(entries, key=lambda v: (v.y, v.x)):
        # Do not interleave rows separated by another pane or a long scroll gap.
        if previous and row.y - previous.y - previous.height > .28:
            parts.clear()
        side = {"incoming": "左侧", "outgoing": "右侧"}.get(row.lane, "中部")
        text = row.text.strip()
        if (parts and previous and previous.lane == row.lane and abs(previous.x - row.x) < .027
                and -.003 <= row.y - previous.y - previous.height < min(.013, .42 * row.height)
                and previous.width >= .22 and not re.search(r"[。！？!?；;…]$", previous.text)
                and len(parts[-1][0]) + len(text) <= 230 and clean(text)):
            text = parts.pop()[0] + "\n" + text
        for i, fragment in enumerate(_slices(text)):
            if value := clean(fragment):
                parts.append((value, side + ("续行" if i else "")))
        previous = row
    if not parts:
        return Scene()
    # The prompt remains bounded. A new message can push a cited line
    # beyond the selection without removing it from the visible message area.
    if not verify_visible:
        parts = parts[-5:]
    roles = tuple(role for _, role in parts)
    kind = "消息" if any(role.startswith(("左侧", "右侧")) for role in roles) else "中部文字"
    return Scene(kind, tuple(t for t, _ in parts), roles, len(parts) - 1)
