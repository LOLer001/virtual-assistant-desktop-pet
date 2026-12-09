"""Codex's local stdio adapter for the installed desktop pet."""

import json
import os
from pathlib import Path
import subprocess
import sys


PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
ACTIONS = ("status", "doctor", "start", "stop")
TOOL = {
    "name": "desktop_pet",
    "description": "Read the 白龙娘 desktop pet's actual status or run diagnostics. "
    "Start or stop the pet only when the user requests that action.",
    "inputSchema": {
        "type": "object",
        "properties": {"action": {"type": "string", "enum": list(ACTIONS)}},
        "required": ["action"],
        "additionalProperties": False,
    },
}


def run_pet(action):
    if action not in ACTIONS:
        return "Unsupported desktop pet action.", True
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        return "The desktop pet installer requires Windows.", True
    install = Path(base) / "VirtualAssistantDesktopPet"
    python = install / ".venv" / "Scripts" / "python.exe"
    try:
        root = Path(json.loads((install / "installation.json").read_text(encoding="utf-8"))["projectRoot"])
        if not root.is_absolute() or not (root / "desktop_pet" / "__main__.py").is_file():
            raise ValueError("invalid project root")
        child = subprocess.run(
            [str(python), "-m", "desktop_pet", "--home", str(install / "codex"), "--host", "codex", action],
            cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            check=False,
        )
    except (OSError, ValueError, KeyError, TypeError):
        return "Run scripts/install.ps1 -Target codex from the desktop pet checkout first.", True
    except subprocess.TimeoutExpired:
        return "The desktop pet did not answer within 30 seconds.", True
    if child.returncode:
        return "The local desktop-pet command failed. Run doctor in a local terminal.", True
    return child.stdout.strip()[:16000] or "Done.", False


def response(message):
    if not isinstance(message, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request."}}
    if "id" not in message:
        return None
    reply = {"jsonrpc": "2.0", "id": message["id"]}
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return {**reply, "error": {"code": -32602, "message": "Invalid parameters."}}
    method = message.get("method")
    if method == "initialize":
        requested = params.get("protocolVersion")
        negotiated = requested if isinstance(requested, str) and requested in PROTOCOLS else "2025-11-25"
        return {**reply, "result": {
            "protocolVersion": negotiated, "capabilities": {"tools": {}},
            "serverInfo": {"name": "virtual-assistant-desktop-pet", "version": "0.1.0"},
        }}
    if method == "ping":
        return {**reply, "result": {}}
    if method == "tools/list":
        return {**reply, "result": {"tools": [TOOL]}}
    if method == "tools/call" and params.get("name") == TOOL["name"]:
        arguments = params.get("arguments")
        if not isinstance(arguments, dict) or set(arguments) != {"action"}:
            return {**reply, "error": {"code": -32602, "message": "Invalid tool arguments."}}
        result, failed = run_pet(arguments["action"])
        return {**reply, "result": {"content": [{"type": "text", "text": result}], "isError": failed}}
    return {**reply, "error": {"code": -32601, "message": "Unknown MCP method or tool."}}


def main():
    for line in sys.stdin.buffer:
        try:
            reply = response(json.loads(line))
        except (ValueError, RecursionError):
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON."}}
        if reply is not None:
            output = (json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8")
            sys.stdout.buffer.write(output)
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
