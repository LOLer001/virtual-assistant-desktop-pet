"""Install-scoped configuration and current-user credential storage."""

import json
import os
from pathlib import Path
import platform
import secrets


PERSONAS = {"codex": ("bailong", "白龙娘"), "deepseekharness": ("dafeiyu", "大肥鱼")}
PROVIDER_KEYS = {"codex": "OPENAI_API_KEY", "deepseekharness": "DEEPSEEK_API_KEY"}
SECRET_KEYS = frozenset((*PROVIDER_KEYS.values(), "DESKTOP_PET_QQ_TOKEN"))


def home_for(host: str) -> Path:
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) if local else Path.home() / ".local" / "share"
    return base / "VirtualAssistantDesktopPet" / host


def write_bytes(path: Path, value: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(6)}")
    try:
        with temporary.open("xb") as handle:
            handle.write(value)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value


def write_json(path: Path, value: dict) -> None:
    write_bytes(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def initial_settings(host: str) -> dict:
    return {
        "host": host,
        "provider": {"auto_models": True},
        "qq": {"ws_url": "ws://127.0.0.1:3001", "bot_id": "", "peer_id": ""},
        "bilibili": {"allow_comments": False, "allow_mentions": False, "mention_uid": ""},
        "sharing": {"enabled": True, "interval_min": 2700, "interval_max": 6300, "quiet_after_chat": 180},
        "news": {"timezone": "Asia/Shanghai"},
    }


def load_settings(home: Path, host: str) -> dict:
    home.mkdir(parents=True, exist_ok=True)
    path = home / "settings.json"
    try:
        settings = read_json(path)
    except FileNotFoundError:
        settings = initial_settings(host)
        write_json(path, settings)
    if settings.get("host") != host:
        raise ValueError("这个数据目录属于另一个宿主")
    return settings


def load_secrets(home: Path) -> dict[str, str]:
    path = home / "secrets.dpapi"
    if not path.is_file():
        return {}
    if platform.system() != "Windows":
        raise RuntimeError("请在创建此凭据的 Windows 用户下启动桌宠")
    import win32crypt

    _, serialized = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 0)
    values = json.loads(serialized.decode("utf-8"))
    return {key: value for key, value in values.items()
            if key in SECRET_KEYS and isinstance(value, str) and value}


def save_secrets(home: Path, values: dict[str, str]) -> None:
    if platform.system() != "Windows":
        raise RuntimeError("当前系统请通过进程环境变量传入 API Key 和 OneBot token")
    import win32crypt

    protected = win32crypt.CryptProtectData(
        json.dumps({key: values[key] for key in SECRET_KEYS if values.get(key)}).encode("utf-8"),
        "Virtual Assistant Desktop Pet", None, None, None, 0,
    )
    write_bytes(home / "secrets.dpapi", protected)


def qq_token(home: Path) -> str:
    """Use the same host-scoped credential for OneBot, setup and the sign-in window."""
    return load_secrets(home).get("DESKTOP_PET_QQ_TOKEN") or os.environ.get("DESKTOP_PET_QQ_TOKEN", "")


def apply_secrets(home: Path) -> None:
    for key, value in load_secrets(home).items():
        # Do not export a saved OneBot credential to other hosts or child processes.
        if key != "DESKTOP_PET_QQ_TOKEN":
            os.environ.setdefault(key, value)
