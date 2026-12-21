"""Discover available text models and promote tested chat/background pairs together."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime
import re
import time
from pathlib import Path

from .provider import Model, ProviderError, UnsupportedEffort
from .settings import read_json, write_json


INTERVAL = 6 * 3600
RETRY = 30 * 60
_STATE = "model-routes.json"
_DS = re.compile(r"deepseek-(?:v(\d{1,3})(?:\.(\d{1,3}))?-)?(pro|flash|lite)(?:-(latest|\d{4}|\d{8}))?")
_GPT = re.compile(r"gpt-(\d{1,3})(?:\.(\d{1,3}))?(-astra)?(?:-(\d{4}-\d{2}-\d{2}))?")
_LEVELS = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")
_DS_LEVELS = ("low", "high", "max")
_EFFORT = {"off": "关闭思考", "minimal": "最低", "low": "低", "medium": "中", "high": "高",
           "xhigh": "超高", "max": "最高", "ultra": "最高", None: "原配置"}
_BASELINE = {"deepseekharness": ("deepseek-v4-pro", "deepseek-flash"), "codex": ("gpt-6.3-astra",)}


@dataclass(frozen=True)
class Target:
    model: str
    effort: str | None
    version: str = ""


@dataclass(frozen=True)
class Routes:
    chat: Target
    background: Target
    levels: tuple[str, ...] = ()


def _levels(item: dict) -> tuple[str, ...]:
    info = item.get("effort")
    values = info.get("supported_levels") if isinstance(info, dict) else None
    if not isinstance(values, list):
        return ()
    return tuple(level for level in _LEVELS if level in values)


def _ds_version(item: dict, model: str) -> str:
    # The Flash alias can point to a new generation without its API id changing.
    name = item.get("name")
    return name if isinstance(name, str) and _DS.fullmatch(name.lower()) else model


def _deepseek(items: list[dict]) -> Routes:
    choices = {"pro": [], "flash": []}
    for item in items:
        mid = item["id"]
        parsed = _DS.fullmatch(mid)
        if not parsed:
            continue
        tier = parsed[3]
        display = _ds_version(item, mid)
        capabilities = item.get("input_modalities")
        if isinstance(capabilities, list) and "text" not in capabilities:
            continue
        advertised = _levels(item)
        levels = tuple(level for level in _DS_LEVELS if level in advertised) if advertised else _DS_LEVELS
        if tier == "pro" and not any(level in levels for level in ("high", "max")):
            continue
        versions = (parsed, _DS.fullmatch(display.lower()))
        version = max((int(m[1] or 0), int(m[2] or 0)) for m in versions if m is not None)
        # Stable aliases track patches; use a dated snapshot only without a stable id.
        rank = (tier != "lite", version, parsed[4] in (None, "latest"), parsed[4] or "", mid)
        choices["pro" if tier == "pro" else "flash"].append((rank, mid, display, levels))
    if not all(choices.values()):
        raise ProviderError("没有同时找到可用的 Pro 和 Flash 系列")
    _, pro, pro_name, levels = max(choices["pro"])
    _, flash, flash_name, _ = max(choices["flash"])
    return Routes(Target(pro, levels[-1], pro_name), Target(flash, "off", flash_name), levels)


def _codex(items: list[dict]) -> Routes:
    candidates = []
    for item in items:
        mid = item["id"]
        match = _GPT.fullmatch(mid)
        if not match or int(match[1]) < 5:
            continue
        major, minor = int(match[1]), int(match[2] or 0)
        levels = _levels(item)
        if not levels:
            # OpenAI /models normally supplies ids only. Do not count "none" as reasoning.
            levels = ("low", "medium", "high")
            if (major, minor) >= (5, 2):
                levels += ("xhigh",)
            if major >= 6:
                levels += ("max",)
        if len(levels) < 2:
            continue
        rank = (major, minor, bool(match[3]), not match[4], match[4] or "", mid)
        candidates.append((rank, mid, levels))
    if not candidates:
        raise ProviderError("没有找到兼容的 GPT 旗舰文本模型")
    _, model, levels = max(candidates)
    return Routes(Target(model, levels[-1]), Target(model, levels[1]), levels)


def choose_routes(host: str, items: list[dict]) -> Routes:
    """Never sort ids lexicographically or promote previews, tools, vision-only or fine-tuned models."""
    if host == "deepseekharness":
        return _deepseek(items)
    if host == "codex":
        return _codex(items)
    raise ProviderError("宿主无法识别")


def automatic(provider: dict) -> bool:
    return provider.get("auto_models", not provider.get("model")) is True


def _validated_cache(host: str, data: dict) -> Routes | None:
    try:
        if data.get("host") != host or not data.get("verified_at"):
            return None
        pair = Routes(Target(**data["chat"]), Target(**data["background"]), tuple(data.get("levels", ())))
        chat, bg = pair.chat, pair.background
        if host == "codex":
            if (chat.model != bg.model or not _GPT.fullmatch(chat.model) or len(pair.levels) < 2
                    or tuple(level for level in _LEVELS if level in pair.levels) != pair.levels
                    or chat.effort != pair.levels[-1] or bg.effort != pair.levels[1]):
                return None
        elif host == "deepseekharness":
            p, f = _DS.fullmatch(chat.model), _DS.fullmatch(bg.model)
            if (not p or not f or p[3] != "pro" or f[3] not in {"flash", "lite"}
                    or not pair.levels or tuple(v for v in _DS_LEVELS if v in pair.levels) != pair.levels
                    or chat.effort != pair.levels[-1] or chat.effort not in ("high", "max")
                    or bg.effort != "off"):
                return None
        else:
            return None
        return pair
    except (KeyError, TypeError, ValueError):
        return None


def saved_status(home: Path, host: str, provider: dict) -> dict:
    if not automatic(provider):
        return {"mode": "fixed", "model": provider.get("model")}
    try:
        data = read_json(home / _STATE)
    except (OSError, ValueError):
        data = {}
    pair = _validated_cache(host, data)
    status = {"mode": "auto", "verified": bool(pair)}
    if pair:
        status.update(asdict(pair))
    for key in ("checked_at", "verified_at", "next_check", "check_ok"):
        if data.get("host") == host and type(data.get(key)) in (float, int, bool):
            status[key] = data[key]
    return status


async def check_model(model: Model) -> None:
    payload = await model.json('Return exactly the JSON object {"ok":true}.',
                               [{"role": "user", "content": "JSON health check."}])
    if payload.get("ok") is not True:
        raise ProviderError("候选模型未通过 JSON 回复检查")


class ModelRouter:
    """The service owns one router. Catalog refreshes never send conversation content."""

    def __init__(self, home: Path, host: str, provider: dict):
        self.home, self.host = home, host
        self.auto = automatic(provider)
        self._lock = asyncio.Lock()
        self.checked_at = self.next_check = self.verified_at = 0.0
        self.check_ok = False
        self.routes = None
        self.chat = self.background = Model(host, provider.get("model"))
        if self.auto:
            previous = saved_status(home, host, provider)
            cached = _validated_cache(host, {"host": host, **previous})
            if cached:
                self.routes = cached
                self.chat, self.background = self._clients(cached)
                self.verified_at = previous["verified_at"]
            else:
                # No discovery yet: keep each host's requested split even if /models is down.
                baseline = choose_routes(host, [{"id": name} for name in _BASELINE[host]])
                self.chat, self.background = self._clients(baseline)

    def _clients(self, pair: Routes) -> tuple[Model, Model]:
        return (Model(self.host, pair.chat.model, effort=pair.chat.effort),
                Model(self.host, pair.background.model, effort=pair.background.effort))

    async def _test_pair(self, pair: Routes, probe: bool) -> tuple[Routes, Model, Model]:
        tested = set() if probe or not self.routes else {self.routes.chat, self.routes.background}
        for _ in range(len(_LEVELS)):
            chat, background = self._clients(pair)
            try:
                for target, client in ((pair.chat, chat), (pair.background, background)):
                    if target not in tested:
                        await check_model(client)
                        tested.add(target)
                return pair, chat, background
            except UnsupportedEffort as error:
                if self.host == "deepseekharness":
                    # Only an explicit refusal of the requested chat effort can
                    # change the candidate. Timeouts must preserve a verified pair.
                    if error.requested != pair.chat.effort:
                        raise
                    levels = tuple(v for v in _DS_LEVELS if v in (error.supported or pair.levels)
                                   and v in pair.levels and v != error.requested)
                    if not levels or levels[-1] != "high":
                        raise
                    pair = Routes(Target(pair.chat.model, levels[-1], pair.chat.version), pair.background, levels)
                    continue
                supported = error.supported or pair.levels
                levels = [level for level in _LEVELS if level in supported and level != error.requested]
                if len(levels) < 2:
                    raise
                pair = _codex([{"id": pair.chat.model, "effort": {"supported_levels": levels}}])
        raise ProviderError("旗舰模型未返回可验证的推理档位")

    async def refresh(self, *, force: bool = False, probe: bool = False, persist: bool = True) -> bool:
        if not self.auto:
            if probe:
                await check_model(self.chat)
            return False
        async with self._lock:
            now = time.time()
            if not probe and self.checked_at <= now < (self.checked_at + 60 if force else self.next_check):
                return False
            changed = False
            try:
                entries = await asyncio.to_thread(self.chat.list_models)
                pair = choose_routes(self.host, entries)
                if (self.host == "codex" and not probe and self.routes
                        and pair.chat.model == self.routes.chat.model
                        and not any(_levels(item) for item in entries if item["id"] == pair.chat.model)):
                    # A tested combination is stronger evidence than guessing from the same id.
                    pair = self.routes
                if probe or pair != self.routes:
                    pair, chat, background = await self._test_pair(pair, probe)
                    changed = self.routes != pair
                    self.chat, self.background, self.routes = chat, background, pair
                    self.verified_at = time.time()
                self.check_ok = True
            except (ProviderError, OSError):
                self.check_ok = False
                if probe:
                    raise
            finally:
                self.checked_at = time.time()
                self.next_check = self.checked_at + (INTERVAL if self.check_ok else RETRY)
                state = {"host": self.host, "checked_at": self.checked_at, "check_ok": self.check_ok,
                         "verified_at": self.verified_at, "next_check": self.next_check}
                if self.routes:
                    state.update(asdict(self.routes))
                try:
                    if persist:
                        await asyncio.to_thread(write_json, self.home / _STATE, state)
                except OSError:
                    pass  # A temporary disk issue must not interrupt the active conversation.
            return changed

    async def monitor(self) -> None:
        while self.auto:
            await self.refresh()
            await asyncio.sleep(min(300, max(1, self.next_check - time.time())))

    def describe(self) -> str:
        if not self.auto:
            return f"当前固定使用 {self.chat.name}，未启用自动选模。"
        result = (f"私聊用 {self.chat.name}（{self.chat.effort}，{_EFFORT[self.chat.effort]}），"
                  f"后台用 {self.background.name}（{self.background.effort}，{_EFFORT[self.background.effort]}）。")
        if not self.checked_at:
            return result + "正在检查模型列表。"
        next_time = datetime.fromtimestamp(self.next_check).strftime("%m月%d日 %H:%M")
        note = "模型检查通过" if self.check_ok else "新模型检查没通过，保留原配置"
        if not self.routes:
            note = "还没核实模型列表，暂用本机预设"
        return result + f"{note}，下次检查在{next_time}。"
