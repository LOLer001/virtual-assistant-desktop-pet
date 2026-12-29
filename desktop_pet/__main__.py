"""Start, configure and inspect an installed desktop companion."""

import argparse
import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
from getpass import getpass
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit
from uuid import uuid4

from .cloud_link import follow, linked
from .launcher import start_child as _child
from .settings import (
    PERSONAS, PROVIDER_KEYS, apply_secrets, home_for, load_secrets, load_settings,
    qq_token, read_json, save_secrets, write_json,
)


@contextmanager
def instance_lock(path: Path):
    with path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if not handle.tell():
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True


def _run_metadata(home: Path) -> dict:
    with instance_lock(home / "service.lock") as available:
        if available:
            return {}
    try:
        return read_json(home / "service-meta.json")
    except FileNotFoundError:
        return {}


def _status(host: str, activity: str, detail: str) -> dict:
    pet, name = PERSONAS[host]
    return {
        "host": host, "name": name, "pet": pet, "activity": activity, "detail": detail,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "pid": os.getpid(),
    }


def _model_configured(home: Path, host: str) -> bool:
    key = PROVIDER_KEYS[host]
    return bool(os.environ.get(key) or load_secrets(home).get(key))


def _configure(home: Path, host: str, settings: dict, key_only: bool) -> None:
    secret_values = load_secrets(home)
    key_name = PROVIDER_KEYS[host]
    key_value = getpass(f"{key_name}（直接回车保留原有值）: ").strip()
    if key_value:
        if any(character.isspace() for character in key_value):
            raise ValueError("API Key 不能包含空白字符")
        secret_values[key_name] = key_value
    if not key_only:
        provider = settings.setdefault("provider", {})
        model = input(f"模型（输入 auto 自动分配聊天和后台）[{provider.get('model', '自动')}]: ").strip()
        if model:
            if len(model) > 100 or any(character.isspace() for character in model):
                raise ValueError("模型名格式不正确")
            provider["auto_models"] = model.casefold() in {"auto", "自动"}
            if provider["auto_models"]:
                provider.pop("model", None)
            else:
                provider["model"] = model
        qq = settings.setdefault("qq", {})
        current = qq.get("ws_url", "ws://127.0.0.1:3001")
        candidate = input(f"本机 OneBot WebSocket [{current}]: ").strip() or current
        parsed = urlsplit(candidate)
        if (parsed.scheme != "ws" or parsed.hostname not in ("127.0.0.1", "::1", "localhost")
                or not parsed.port or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("OneBot 地址必须是带端口的本机 ws 地址")
        qq["ws_url"] = candidate
        for field, label in (("bot_id", "机器人 QQ"), ("peer_id", "自己用来聊天的 QQ")):
            number = input(f"{label}（回车保留）: ").strip()
            if number:
                if not number.isascii() or not number.isdigit() or not 4 <= len(number) <= 14:
                    raise ValueError("请输入有效的账号数字")
                qq[field] = number
        if qq.get("bot_id") and qq["bot_id"] == qq.get("peer_id"):
            raise ValueError("机器人 QQ 和用于聊天的 QQ 需要是两个账号")
        token = getpass("OneBot access token（直接回车保留原有值）: ").strip()
        if token:
            secret_values["DESKTOP_PET_QQ_TOKEN"] = token
        bili = settings.setdefault("bilibili", {})
        allowed = input("允许登录的机器人账号主动发布 B 站公开评论？ [y/n/回车保留]: ").strip().casefold()
        if allowed in ("y", "n"):
            bili["allow_comments"] = allowed == "y"
        if bili.get("allow_comments"):
            user_uid = input("希望在评论中允许 @ 的 B 站数字 UID（空行保留，0 清除）: ").strip()
            if user_uid:
                if not user_uid.isascii() or not user_uid.isdigit() or len(user_uid) > 19:
                    raise ValueError("B 站 UID 必须是数字")
                bili["mention_uid"] = user_uid if user_uid != "0" else ""
            bili["allow_mentions"] = bool(bili.get("mention_uid"))
        else:
            bili["allow_mentions"] = False
    if key_value or secret_values:
        save_secrets(home, secret_values)
    write_json(home / "settings.json", settings)
    print("设置已保存。" + ("后台需要重新启动后加载凭据。" if _run_metadata(home) else ""))


async def _run(home: Path, host: str, settings: dict) -> None:
    from .core import run

    with instance_lock(home / "service.lock") as own:
        if not own:
            raise ValueError("此宿主的后台已在运行")
        cloud = linked(home)
        if not cloud:
            apply_secrets(home)
        run_id = uuid4().hex
        write_json(home / "service-meta.json", {"pid": os.getpid(), "run_id": run_id})
        service = asyncio.create_task(follow(home, host) if cloud else run(home, settings))
        denied = False
        try:
            while not service.done():
                try:
                    stop_id = read_json(home / "stop-request.json").get("run_id")
                except (FileNotFoundError, ValueError):
                    stop_id = None
                except PermissionError:
                    # Retry the same stop request on the next poll. A temporary
                    # sharing violation must not itself act like a stop command.
                    if not denied:
                        print("暂时无法读取停止请求，将继续重试。", file=sys.stderr, flush=True)
                    denied = True
                    await asyncio.sleep(0.5)
                    continue
                denied = False
                if stop_id == run_id:
                    break
                await asyncio.sleep(0.5)
            if service.done():
                await service
        finally:
            if not service.done():
                service.cancel()
                await asyncio.gather(service, return_exceptions=True)
            write_json(home / "status.json", _status(host, "offline", "后台已停止"))
            (home / "service-meta.json").unlink(missing_ok=True)


def _start(home: Path, host: str, no_pet: bool) -> None:
    was_running = bool(_run_metadata(home))
    if not was_running:
        process = _child(home, host, "run")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not _run_metadata(home):
            if process.poll() is not None:
                raise RuntimeError("后台启动失败。请查看安装目录中的 run.log")
            time.sleep(0.1)
        if not _run_metadata(home):
            raise RuntimeError("后台尚未确认启动。请运行 status 查看")
    if not no_pet:
        _child(home, host, "pet")
    print(f"{PERSONAS[host][1]}的后台{'已在运行' if was_running else '已启动'}。")


def _stop(home: Path) -> None:
    metadata = _run_metadata(home)
    if not metadata.get("run_id"):
        print("后台已停止。")
        return
    write_json(home / "stop-request.json", {"run_id": metadata["run_id"]})
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if not _run_metadata(home):
            print("后台已停止。")
            return
        time.sleep(0.2)
    raise RuntimeError("停止请求已提交，后台仍在结束当前操作")


def _show(home: Path, host: str, *, recall: bool = False) -> None:
    from .overlay import run
    from .pet_visibility import request_recall

    with instance_lock(home / "pet.lock") as own:
        if recall or not own:
            request_recall(home)
        if own:
            run(home, host)


def _arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Virtual Assistant - Desktop Pet Version")
    parser.add_argument("--host", choices=tuple(PERSONAS), default="codex")
    parser.add_argument("--home", type=Path, help="此宿主的本地数据目录")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("start").add_argument("--no-pet", action="store_true")
    commands.add_parser("configure").add_argument("--api-key-only", action="store_true")
    commands.add_parser("doctor").add_argument("--probe-api", action="store_true")
    bind = commands.add_parser("bind-napcat", help="绑定本机 NapCat 的登录状态和扫码入口")
    bind.add_argument("--runtime", type=Path, required=True, help="包含 config/webui.json 的工作目录")
    bind.add_argument("--engine", type=Path, help="可选，仅用于自动拉起已核验的独立 QQ 运行目录")
    for name in ("status", "stop", "run", "pet", "recall", "panel", "demo", "bilibili-login", "qq-login"):
        commands.add_parser(name)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = _arguments(argv)
    host = args.host
    home = (args.home or home_for(host)).expanduser().resolve()
    try:
        if args.command == "demo":
            from .desktop_interaction import DesktopInteraction
            from .overlay import run

            with TemporaryDirectory(prefix="virtual-assistant-preview-") as directory:
                preview = Path(directory)
                write_json(preview / "status.json", _status(host, "idle", "桌宠预览"))
                DesktopInteraction(preview, host).configure(enabled=False, auto_launch=False)
                run(preview, host)
            return 0
        settings = load_settings(home, host)
        if linked(home) and args.command in {"configure", "bind-napcat"}:
            raise ValueError("当前使用云端，修改本机绑定前请先完成回迁。")
        if args.command == "configure":
            _configure(home, host, settings, args.api_key_only)
        elif args.command == "run":
            asyncio.run(_run(home, host, settings))
        elif args.command == "start":
            _start(home, host, args.no_pet)
        elif args.command == "stop":
            _stop(home)
        elif args.command in {"pet", "recall"}:
            _show(home, host, recall=args.command == "recall")
        elif args.command == "panel":
            from .panel import open_panel

            open_panel(home, settings)
        elif args.command == "bind-napcat":
            from .qq_recovery import bind

            try:
                bind(home, settings["qq"], qq_token(home), args.runtime, args.engine)
            except (OSError, KeyError, ValueError, TypeError) as exc:
                raise ValueError("绑定失败，请核对本机配置、账号、令牌和程序目录。") from exc
            print("已绑定本机 QQ 登录服务。重启本助手的后台和桌宠后生效。")
        elif args.command == "qq-login":
            from .qq_recovery import BINDING
            from .qq_signin import show

            if not linked(home) and not (home / BINDING).is_file():
                raise ValueError("未绑定本机 QQ 登录服务，请先在本机完成配置。")
            with instance_lock(home / "qq-login.lock") as own:
                if own:
                    show(home, settings)
        elif args.command == "bilibili-login":
            from .cloud import bili_scan
            bili_scan(home, host)
        else:
            running = bool(_run_metadata(home))
            try:
                displayed = read_json(home / "status.json") if running else {}
            except FileNotFoundError:
                displayed = {}
            result = {
                "name": PERSONAS[host][1], "host": host, "running": running,
                "activity": displayed.get("activity", "offline"),
                "detail": displayed.get("detail", "后台未启动"),
                "qq_connected": bool(running and displayed.get("qq_connected")),
                "qq_link": displayed.get("qq_link", ""),
            }
            result["mode"] = "cloud" if linked(home) else "local"
            if linked(home) and (args.command == "doctor" or not running):
                from .cloud_link import request
                if args.command == "doctor" and args.probe_api:
                    from .cloud import verify_models
                    verify_models(home, host)
                    result["model_probe"] = "ok"
                snapshot = request(home, host, "state")
                result["desktop_running"] = running
                result["running"] = bool(snapshot["healthy"])
                result["bilibili_session_saved"] = snapshot["bilibili_session_saved"]
                result["audio_ready"] = snapshot["audio_ready"]
                for key in ("activity", "detail"):
                    if snapshot.get("healthy") and key in snapshot["status"]:
                        result[key] = snapshot["status"][key]
                result.update({"cloud_healthy": snapshot["healthy"], "models": snapshot["models"],
                               "qq_connected": bool(snapshot["healthy"] and snapshot["status"].get("qq_connected")),
                               "qq_link": snapshot["status"].get("qq_link", "")})
            elif args.command == "doctor":
                from .model_routes import ModelRouter, saved_status
                from .qq_recovery import diagnose

                qq = settings.get("qq", {})
                result["qq_recovery"] = diagnose(home, qq)
                provider = settings.get("provider", {})
                result["models"] = saved_status(home, host, provider)
                result["model_key_configured"] = _model_configured(home, host)
                result["qq_pair_configured"] = bool(qq.get("bot_id") and qq.get("peer_id"))
                session = settings.get("bilibili", {}).get("session_path", "bilibili-session.json")
                result["bilibili_session_saved"] = (home / session).is_file()
                if args.probe_api:
                    apply_secrets(home)
                    router = ModelRouter(home, host, provider)
                    asyncio.run(router.refresh(probe=True, persist=not running))
                    result["model"] = router.chat.name
                    result["background_model"] = router.background.name
                    if not running:
                        result["models"] = saved_status(home, host, provider)
                    result["model_probe"] = "ok"
            print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, RuntimeError, ValueError) as error:
        if args.command == "run":
            print(f"后台启动或执行失败（{type(error).__name__}）。", file=sys.stderr)
        else:
            print(str(error), file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("已退出。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
