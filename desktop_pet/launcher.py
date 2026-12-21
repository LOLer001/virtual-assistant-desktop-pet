"""Start a separate desktop-pet process without importing the CLI in a UI callback."""

import os
from pathlib import Path
import subprocess
import sys


def start_child(home: Path, host: str, command: str) -> subprocess.Popen:
    if command not in {"panel", "qq-login", "run", "pet"}:
        raise ValueError("不支持的桌宠操作")
    argv = [sys.executable, "-m", "desktop_pet", "--host", host, "--home", str(home), command]
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with (home / f"{command}.log").open("ab") as output:
        return subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            cwd=Path(__file__).resolve().parent.parent, creationflags=flags, start_new_session=os.name != "nt",
        )
