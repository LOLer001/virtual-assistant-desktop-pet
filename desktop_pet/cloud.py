"""Prepare and switch a paired pet to a private Linux machine over verified SSH."""
from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tarfile
import time

from .cloud_link import LINK, LinkError, check_link, check_target, compose, linked, read_link, remote_dir, request, ssh
from .cloud_state import MAX_DATABASE, portable_settings, snapshot
from .settings import PERSONAS, PROVIDER_KEYS, home_for, load_secrets, read_json, write_json

CANDIDATE = "cloud-prepared.json"
MAX_PACKET = MAX_DATABASE + 65536
IMAGE = re.compile(r"(?:[a-z0-9][a-z0-9._-]*(?:/[a-z0-9][a-z0-9._-]*){1,4}@)?sha256:[0-9a-f]{64}")
HOSTED = ("cloud/compose.yaml", "cloud/Dockerfile", "cloud/Dockerfile.dockerignore", "pyproject.toml")


def source_bundle(project: Path) -> bytes:
    """Send a bounded app-only build context. No checkout metadata, venv or operator profiles."""
    project = project.resolve(strict=True)
    pkg = project / "desktop_pet"
    files = [project / f for f in HOSTED]
    manifest = (project / "cloud/manifest.txt").read_text(encoding="utf-8").splitlines()
    for item in manifest:
        if not re.fullmatch(r"desktop_pet/(?:[a-z0-9_-]+/)*[A-Za-z0-9_-][A-Za-z0-9_.-]*", item):
            raise LinkError("部署文件清单不正确。")
        files.append(project / item)
    if pkg / "cloud_node.py" not in files:
        raise LinkError("请从完整的插件源码目录运行部署。")
    stream = io.BytesIO()
    with tarfile.open(mode="w:gz", fileobj=stream, compresslevel=3) as archive:
        for path in sorted(files):
            if not path.is_file() or path.resolve() != path:
                raise LinkError("发布包有异常文件。")
            rel = path.relative_to(project).as_posix()
            name = "compose.yaml" if rel == "cloud/compose.yaml" else rel
            content = path.read_bytes()
            if len(content) > 16 * 1024 * 1024 or re.search(
                    rb"(?i)sk-(?:proj-)?[a-z0-9_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY|ghp_[a-z0-9]{18,}", content):
                raise LinkError("发布包存在超限文件或疑似凭据，已停止。")
            member = tarfile.TarInfo(name)
            member.size = len(content)
            member.mode = 0o644
            archive.addfile(member, io.BytesIO(content))
    if stream.tell() > 48 * 1024 * 1024:
        raise LinkError("发布包超出预期大小。")
    return stream.getvalue()


def checked_remote(link: dict, command: str, *, data=b"", timeout=90, verify=True) -> bytes:
    host = link["host"]
    check_link(link, host)
    prefix = "set -eu; umask 077; "
    if verify:
        prefix += f'cd {remote_dir(host)}; test "$(cat owner)" = {link["node"]}; '
    try:
        p = subprocess.run(ssh(link["target"], prefix + command), input=data, capture_output=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LinkError("SSH 操作没有收到回执。请检查云端状态再继续。") from exc
    if p.returncode:
        if p.returncode == 38:
            raise LinkError("网关镜像与服务器处理器架构不一致。")
        if p.returncode == 39:
            raise LinkError("部署结构有变化，请先回迁，再重新部署。")
        hint = "请确认 SSH 主机指纹、密钥和网络。" if p.returncode == 255 else "请检查云端 Docker、权限和部署状态。"
        raise LinkError(f"SSH 操作未完成（{p.returncode}）。{hint}")
    return p.stdout


def preflight(home: Path, host: str) -> dict:
    """Check local readiness without exporting a file or displaying any account number."""
    import shutil
    settings = read_json(home / "settings.json")
    if settings.get("host") != host:
        raise LinkError("所选助手与数据目录不匹配。")
    if linked(home):
        raise LinkError("已经绑定云端，使用 status 检查实际运行状态。")
    try:
        portable_settings(settings)
        paired = True
    except (TypeError, ValueError, KeyError):
        paired = False
    tables = snapshot(home / "state.sqlite3")
    flags = dict(tables.get("setting", {}).get("rows", []))
    variable = PROVIDER_KEYS[host]
    key_ready = bool(os.environ.get(variable) or load_secrets(home).get(variable))
    package = source_bundle(Path(__file__).resolve().parent.parent)
    return {"mode": "local", "host": host, "paired": paired, "model_key_present": key_ready,
            "ssh_client": bool(shutil.which("ssh")), "package_bytes": len(package),
            "prepared": (home / CANDIDATE).is_file(),
            "preferences": {k: bool(json.loads(flags.get(k, "null"))) for k in ("topics", "news", "codex_reset_watch")},
            "include_history": False}


def original_bili_identity(home: Path, settings: dict, node: str) -> str:
    from .connectors import _load_session
    from .cloud_state import bili_identity
    path = home / (settings["bilibili"].get("session_path") or "bilibili-session.json")
    if not path.is_file():
        return ""
    try:
        # Only an account check is needed. Never move the desktop cookie jar.
        return bili_identity(node, _load_session(path)["DedeUserID"])
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        raise LinkError("本机 B 站身份无法核对，请先更新助手的登录状态。") from exc


def verify_models(home: Path, host: str) -> None:
    link = read_link(home, host)
    checked_remote(link, f"{compose(host)} exec -T assistant python -B -m desktop_pet.cloud_node verify", timeout=420)


def image_name(value: str) -> str:
    if not isinstance(value, str) or not IMAGE.fullmatch(value):
        raise LinkError("请使用已核对的网关仓库和 SHA256 摘要，或已导入的完整镜像 ID。")
    return value


def prepare(home: Path, host: str, target: str, image: str, project: Path) -> None:
    if linked(home):
        raise LinkError("当前已启用云模式，不会覆盖现有服务。")
    image = image_name(image)
    target = check_target(target)
    candidate = home / CANDIDATE
    if candidate.exists():
        link = read_json(candidate)
        if check_link(link, host)["target"] != target:
            raise LinkError("已有另一个待切换的环境，请先核对 SSH 目标。")
        link["image"] = image
    else:
        link = {"host": host, "target": target, "node": secrets.token_hex(16), "image": image}
    # This phase neither loads credentials nor transfers the current QQ identity.
    checked_remote(link, 'test "$(id -u)" -gt 0; docker info >/dev/null; docker compose version >/dev/null; '
                         'command -v tar >/dev/null; command -v flock >/dev/null; '
                         'case "$(uname -m)" in x86_64|aarch64) ;; *) exit 38 ;; esac', verify=False)
    bundle = source_bundle(project)
    write_json(candidate, link)
    directory, dc = remote_dir(host), compose(host)
    fetch = "" if image.startswith("sha256:") else f"docker pull {image} >/dev/null; "
    archive = ""
    if (home / "cloud-previous.json").is_file():
        prior = check_link(read_json(home / "cloud-previous.json"), host)
        if prior["target"] == target:
            # An explicit new deployment after return-local keeps the retired
            # data under a different name. Never displace a running project.
            archive = (
                f'if [ -d {directory} ] && [ "$(cat {directory}/owner)" = {prior["node"]} ]; then '
                f'(cd {directory}; exec 9>handover.lock; flock -n 9; '
                f'running=$({dc} ps --status running -q); test -z "$running"; '
                f'test -f returned; test ! -e {directory}.{prior["node"]}; '
                f'mv -T {directory} {directory}.{prior["node"]}); fi; ')
    create = (archive +
        f'mkdir -p {directory}; test ! -L {directory}; cd {directory}; '
        'if [ ! -e owner ]; then entries=$(ls -A); test -z "$entries"; '
        f'printf "%s" {link["node"]} > owner; fi; test "$(cat owner)" = {link["node"]}; '
        'exec 9>handover.lock; flock -n 9; test ! -e private/live; tar -xzf -; '
        'mkdir -p private/models; chmod 700 private private/models; '
        f'printf "PET_HOST=%s\\nPET_UID=%s\\nPET_GID=%s\\nNAPCAT_IMAGE=%s\\n" {host} "$(id -u)" "$(id -g)" {image} > .env; '
        f'{dc} config -q; {fetch}docker image inspect {image} >/dev/null; '
        'actual=$(docker image inspect --format "{{.Os}}/{{.Architecture}}" ' + image + '); '
        'case "$(uname -m):$actual" in x86_64:linux/amd64|aarch64:linux/arm64) ;; *) exit 38 ;; esac; '
        f'{dc} build assistant')
    checked_remote(link, create, data=bundle, timeout=1800, verify=False)
    print("云端环境已准备好。本机仍是唯一运行端，尚未迁移私人数据。")


def activate(home: Path, host: str, include_history=False) -> None:
    from .__main__ import _run_metadata, _start, _stop, instance_lock
    link = check_link(read_json(home / CANDIDATE), host)
    if linked(home):
        raise LinkError("已有云端绑定。请用 resume 或 status 核对。")
    local = read_json(home / "settings.json")
    settings = portable_settings(local)
    if settings["host"] != host:
        raise LinkError("宿主不一致。")
    bili_id = original_bili_identity(home, local, link["node"])
    keyname = PROVIDER_KEYS[host]
    key = load_secrets(home).get(keyname) or os.environ.get(keyname)
    if not key:
        raise LinkError("需要先配置当前助手的模型密钥。")
    dc = compose(host)
    image = image_name(link.get("image"))
    checked_remote(link, f'test ! -e private/live; {dc} config -q; '
                         f'docker image inspect desktop-pet-redistributable:{host} >/dev/null; '
                         f'docker image inspect {image} >/dev/null')
    check = json.dumps({"host": host, "key": key, "provider": settings["provider"]}).encode()
    if checked_remote(link, f'{dc} run --rm -T --no-deps probe', data=check, timeout=420).strip() != b"ok":
        raise LinkError("云端模型没有通过核验，本机继续运行。")
    was_running = bool(_run_metadata(home))
    if was_running:
        _stop(home)
    try:
        with instance_lock(home / "service.lock") as own:
            if not own:
                raise LinkError("本机后台还未释放，已停止切换。")
            tables = snapshot(home / "state.sqlite3", include_history=include_history)
            record = {"settings": settings, "node": link["node"], "tables": tables, "key": key, "bili_id": bili_id}
            payload = json.dumps(record, ensure_ascii=False, allow_nan=False).encode()
            if len(payload) > MAX_PACKET:
                raise LinkError("迁移包过大，未发送。")
            checked_remote(link, f"exec 9>handover.lock; flock -n 9; {dc} run --rm -T --no-deps initialize",
                           data=payload, timeout=180)
            # The local fail-closed marker always precedes the only remote start.
            # A network timeout after this point cannot bring up two dispatchers.
            write_json(home / LINK, {**link, "with_history": include_history})
    finally:
        if was_running and not linked(home):
            _start(home, host, True)
    resume(home, host)


def require_healthy(home: Path, host: str) -> dict:
    # "up -d" only means Docker accepted the request. Never report that a
    # running container is a live assistant until our own node answers.
    deadline = time.monotonic() + 80
    while True:
        try:
            status = request(home, host, "state")
            if status.get("healthy") and status.get("status", {}).get("host") == host:
                return status
        except LinkError:
            pass
        if time.monotonic() >= deadline:
            raise LinkError("还未核实云端心跳。保留云端绑定，请用 status 或 resume 检查。")
        time.sleep(3)


def upgrade(home: Path, host: str, project: Path) -> None:
    """Build new code away from active data. Recreate only the assistant, never the gateway."""
    link = read_link(home, host)
    if link.get("returning") or not request(home, host, "state").get("healthy"):
        raise LinkError("请先完成回迁或确认当前云端服务可用。")
    dc = compose(host)
    name = f"desktop-pet-redistributable:{host}"
    candidate = name + "-next"
    backup = name + "-previous-" + link["node"][:12]
    compose_hash = sha256((project / "cloud/compose.yaml").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    # An incompatible Compose layout must go through a normal handover. This
    # update path cannot add mounts, grant new ports or reconfigure the gateway.
    prepare_new = (
        'exec 9>handover.lock; flock -n 9; test ! -e returned; '
        'test -f private/live/state/node.json; '
        f'test "$(tr -d \'\\r\' < compose.yaml | sha256sum | cut -d \' \' -f 1)" = {compose_hash} || exit 39; '
        f'docker build -t {candidate} -f cloud/Dockerfile -; '
        f'docker run --rm --read-only --network none --cap-drop ALL --security-opt no-new-privileges '
        f'--entrypoint python {candidate} -B -c "import desktop_pet.cloud_node, desktop_pet.core, desktop_pet.panel"; '
        f'active=$({dc} ps --status running -q assistant); test -n "$active"; '
        'old=$(docker inspect -f "{{.Image}}" "$active"); '
        f'docker tag "$old" {backup}; docker tag {candidate} {name}; '
        f'{dc} up -d --no-deps --no-build --pull never --force-recreate assistant')
    checked_remote(link, prepare_new, data=source_bundle(project), timeout=1800)
    require_healthy(home, host)
    print("云端助手已更新并通过心跳检查。QQ 网关沿用原来的进程。")


def rollback(home: Path, host: str) -> None:
    link = read_link(home, host)
    if link.get("returning"):
        raise LinkError("回迁期间不能切换镜像。")
    dc = compose(host)
    name = f"desktop-pet-redistributable:{host}"
    backup = name + "-previous-" + link["node"][:12]
    command = ('exec 9>handover.lock; flock -n 9; test ! -e returned; '
               f'docker tag {backup} {name}; '
               f'{dc} up -d --no-deps --no-build --pull never --force-recreate assistant')
    checked_remote(link, command, timeout=180)
    require_healthy(home, host)
    print("已恢复上一个助手镜像，云端心跳正常。")


def resume(home: Path, host: str) -> None:
    from .__main__ import _start
    link = read_link(home, host)
    dc = compose(host)
    if link.get("returning"):
        raise LinkError("已开始回迁，请重新执行 return-local。")
    start = (f'exec 9>handover.lock; flock -n 9; if [ ! -e private/live ]; then '
             f'test "$(cat private/pending/owner)" = {link["node"]}; '
             'test -f private/pending/state/node.json; mv -T private/pending private/live; fi; '
             f'test "$(cat private/live/owner)" = {link["node"]}; test -f private/live/state/node.json; '
             f'{dc} up -d --no-build --pull never gateway assistant')
    checked_remote(link, start, timeout=180)
    _start(home, host, False)
    state = require_healthy(home, host)
    print("云端心跳正常。" + ("QQ 在线。" if state["status"].get("qq_connected") else "QQ 还未连上，必要时使用 qq-login。"))


def bili_scan(home: Path, host: str) -> None:
    """The same entry point works before deployment, in the cloud and after a return."""
    from .__main__ import instance_lock
    from .bili_signin import checked_url, present
    from .connectors import bilibili_login

    link = read_link(home, host) if linked(home) else None
    if link and link.get("returning"):
        raise LinkError("请先完成回迁再登录 B 站。")
    settings = read_json(home / "settings.json")
    if settings.get("host") != host:
        raise LinkError("本机助手配置不匹配。")

    def action(display, attempt):
        if not link:
            if linked(home):
                raise LinkError("助手已切换运行位置，请重新打开登录窗口。")
            bili = settings.get("bilibili", {})
            path = home / (bili.get("session_path") or "bilibili-session.json")
            bilibili_login(path, show=display, exclude=bili.get("mention_uid"),
                           identity_ok=lambda _: not attempt.cancelled.is_set() and not linked(home))
            return
        if read_link(home, host) != link:
            raise LinkError("云端绑定已改变，请重新打开登录窗口。")
        command = (f'cd {remote_dir(host)} && test "$(cat owner)" = {link["node"]} && '
                   f'{compose(host)} exec -T assistant python -B -m desktop_pet.cloud_node bilibili')
        with subprocess.Popen(ssh(link["target"], command), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            try:
                attempt.attach(proc)
                data = json.loads(proc.stdout.readline(8192))
                if data.get("node") != link["node"]:
                    raise LinkError("云端身份不正确。")
                display(checked_url(data.get("url")))
                if proc.wait(205) or proc.stdout.readline(20).strip() != b"ok" or read_link(home, host) != link:
                    raise LinkError("B 站未确认登录，请检查是否使用了助手账号。")
            finally:
                if proc.poll() is None:
                    proc.terminate()

    with instance_lock(home / "bili-login.lock") as own:
        if not own:
            raise LinkError("已有 B 站登录窗口，请在原窗口操作。")
        present(host, bool(link), action)
    print("云端 B 站登录已核验。" if link else "本机 B 站登录已核验。")


def merge_return(home: Path, link: dict, result: dict) -> None:
    """Restore mutable cloud records, keeping desktop-only preferences and local events."""
    from .cloud_state import TABLES, SAVED
    from .core import ActivityDisplay, Service, Store
    from .continuity import CompanionJournal
    if (result.get("node") != link["node"] or result.get("host") != link["host"]
            or not isinstance(result.get("tables"), dict) or not set(result["tables"]) <= TABLES
            or not {"setting", "action", "reminder", "memory_card"} <= set(result["tables"])):
        raise LinkError("云端身份或回迁数据不一致，未切换。")
    settings = read_json(home / "settings.json")
    if settings["host"] != link["host"]:
        raise LinkError("回迁目标不一致。")
    with closing(Store(home / "state.sqlite3")) as store:
        marker = "returned_" + link["node"]
        if store.get(marker):
            return
        Service(home, settings, store, ActivityDisplay(home, link["host"]), None, None, None)
        CompanionJournal(home).recent(1)
        db = store.db
        with db:
            for name, payload in result["tables"].items():
                cols = [r[1] for r in db.execute(f"PRAGMA table_info({name})")]
                if not cols or cols != payload["columns"]:
                    raise LinkError("两端数据库版本不一致，回迁未提交。")
                slots = ",".join("?" for _ in cols)
                rows = payload["rows"]
                if name == "setting":
                    safe = SAVED | {"last_work", "last_seen_work", "conversation_feeling"}
                    db.executemany("INSERT OR REPLACE INTO setting VALUES (?,?)", (r for r in rows if r[0] in safe))
                elif name == "turn" and not link.get("with_history"):
                    db.executemany("INSERT INTO turn(role,body) VALUES (?,?)", (r[1:] for r in rows))
                elif name == "companion_event":
                    # Keep the local desktop timeline, and avoid replaying previously seen bubbles.
                    if link.get("with_history"):
                        db.execute("DELETE FROM companion_event WHERE channel != 'desktop'")
                    db.executemany("INSERT OR IGNORE INTO companion_event VALUES (" + slots + ")",
                                   ([None, *r[1:]] for r in rows if r[1] != "desktop"))
                elif name == "comment_reply_receipt":
                    db.executemany(f"INSERT OR IGNORE INTO comment_reply_receipt VALUES ({slots})", rows)
                elif name == "action":
                    db.executemany(f"INSERT OR REPLACE INTO action VALUES ({slots})", rows)
                else:
                    db.execute(f"DELETE FROM {name}")
                    db.executemany(f"INSERT INTO {name} VALUES ({slots})", rows)
            db.execute("INSERT INTO setting VALUES (?,?)", (marker, "true"))


def return_local(home: Path, host: str) -> None:
    from .__main__ import _stop, _start, instance_lock
    link = read_link(home, host)
    dc = compose(host)
    # No automatic fallback on transport loss. Verify both cloud containers are
    # stopped and read their last committed records before releasing ownership.
    if not link.get("returning"):
        write_json(home / LINK, {**link, "returning": True})
    stop = (f'exec 9>handover.lock; flock -n 9; {dc} stop assistant gateway; '
            'if [ ! -e private/live ]; then '
            f'test "$(cat private/pending/owner)" = {link["node"]}; mv -T private/pending private/live; fi; '
            f'running=$({dc} ps --status running -q); test -z "$running"; '
            f'test "$(cat private/live/owner)" = {link["node"]}; {dc} run --rm -T --no-deps initialize export; '
            'touch returned')
    payload = checked_remote(link, stop, timeout=250)
    if len(payload) > MAX_PACKET:
        raise LinkError("回迁数据过大，未自动切换。")
    _stop(home)
    with instance_lock(home / "service.lock") as own:
        if not own:
            raise LinkError("本机后台仍在退出。")
        merge_return(home, link, json.loads(payload))
        write_json(home / "cloud-previous.json", link)
        (home / CANDIDATE).unlink(missing_ok=True)
        (home / LINK).unlink()
    _start(home, host, False)
    print("已停用云端、回迁任务和记忆并启动本机。云端数据保留，QQ 可能要求重新扫码。")


def main(argv=None):
    parser = argparse.ArgumentParser(description="虚拟助手 · 云端部署和交接")
    parser.add_argument("--host", choices=tuple(PERSONAS), default="deepseekharness")
    parser.add_argument("--home", type=Path)
    tasks = parser.add_subparsers(dest="task", required=True)
    setup = tasks.add_parser("prepare")
    setup.add_argument("--target", required=True, help="已验证 SSH 别名或 user@host")
    setup.add_argument("--gateway", required=True, help="已核对的 NapCat 镜像，必须使用 @sha256 摘要")
    switch = tasks.add_parser("activate")
    switch.add_argument("--with-history", action="store_true", help="同时传输旧对话、作品和非桌面活动记录")
    emergency = tasks.add_parser("recover-local", help="仅在原云端已永久停用且无法正常回迁时恢复本机")
    emergency.add_argument("--cloud-retired", action="store_true", help="确认原实例已释放，或已关机且不会重启")
    emergency.add_argument("--original-local", action="store_true", help="放弃使用恢复副本，仅使用本机原有数据")
    for task in ("resume", "status", "return-local", "bilibili-login", "check", "upgrade", "rollback",
                 "save-local", "recovery-status"):
        tasks.add_parser(task)
    args = parser.parse_args(argv)
    host = args.host
    home = (args.home or home_for(host)).resolve()
    from .__main__ import instance_lock
    from . import cloud_recovery
    try:
        if args.task in {"prepare", "activate", "resume", "return-local", "upgrade", "rollback",
                         "save-local", "recover-local"}:
            with instance_lock(home / "cloud-change.lock") as own:
                if not own:
                    raise LinkError("正在切换运行位置，请等当前操作完成。")
                if args.task == "prepare":
                    settings = portable_settings(read_json(home / "settings.json"))
                    if settings["host"] != host:
                        raise LinkError("本机宿主与配置不一致。")
                    prepare(home, host, args.target, args.gateway, Path(__file__).resolve().parent.parent)
                elif args.task == "activate":
                    activate(home, host, args.with_history)
                elif args.task == "resume":
                    resume(home, host)
                elif args.task == "upgrade":
                    upgrade(home, host, Path(__file__).resolve().parent.parent)
                elif args.task == "rollback":
                    rollback(home, host)
                elif args.task == "save-local":
                    when = cloud_recovery.save(home, host)
                    print("已在本机加密保存恢复副本。保存时间 " + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(when)))
                elif args.task == "recover-local":
                    cloud_recovery.recover(home, host, retired=args.cloud_retired, original=args.original_local)
                else:
                    return_local(home, host)
        elif args.task == "recovery-status":
            result = cloud_recovery.status(home, host)
            if not result["local_data"]:
                raise LinkError("本机数据不完整，请先检查助手目录。")
            if result["backup_verified"]:
                print("本机数据已保留。最近可用的加密副本 " +
                      time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(result["saved_at"])))
            else:
                print("本机数据已保留。当前没有通过校验的云端恢复副本。")
        elif args.task == "check":
            print(json.dumps(preflight(home, host), ensure_ascii=False))
        elif args.task == "bilibili-login":
            bili_scan(home, host)
        elif not linked(home):
            print("已预部署，本机仍负责接收消息。" if (home / CANDIDATE).exists() else "当前使用本地模式。")
        elif read_link(home, host).get("returning"):
            print("回迁还未完成。核对网络后，重新执行 return-local。")
        else:
            data = request(home, host, "state")
            print(json.dumps({"cloud_healthy": data["healthy"], "qq_connected": bool(data["healthy"] and data["status"].get("qq_connected")),
                              "qq_link": data["status"].get("qq_link"), "models": data["models"],
                              "bilibili_session_saved": data["bilibili_session_saved"],
                              "audio_ready": data["audio_ready"]}, ensure_ascii=False))
        return 0
    except LinkError as exc:
        print(str(exc), file=sys.stderr)
    except Exception as exc:
        print("操作未完成，请检查配置和云端状态。", type(exc).__name__, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
