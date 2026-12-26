"""A user-opened QQ authorization window. QR contents never leave this process."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import time
from urllib.parse import urlsplit

from .qq_recovery import NapCat
from .qq_status import LABELS
from .settings import PERSONAS, qq_token, read_json


def qr_image(url: str):
    import qrcode

    if not isinstance(url, str) or len(url) > 2048:
        raise ValueError("Invalid login code.")
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() != "txz.qq.com" or not parts.query:
        raise ValueError("Unexpected login origin.")
    qr = qrcode.QRCode(border=4, box_size=1)
    qr.add_data(url)
    qr.make(fit=True)
    qr.box_size = max(2, 336 // (qr.modules_count + 8))
    return qr.make_image().get_image()


class LoginSession:
    """Do not change the displayed code during scan confirmation or initialization."""

    def __init__(self, client):
        self.client = client
        self.last_url = ""
        self.seen = 0.0
        self.next_refresh = 0.0
        self.checking_since = None
        self.manual_shown = False

    def poll(self, now, force=False):
        phase, url = self.client.state()
        if phase == "manual":
            if force and self.manual_shown and now >= self.next_refresh:
                self.next_refresh = now + 15
                self.client.refresh(verified=True)
                self.manual_shown = False
                return "refresh", None
            self.manual_shown = True
            return "manual", None
        self.manual_shown = False
        if phase == "checking":
            if self.checking_since is None:
                self.checking_since = now
            try:
                status_file = self.client.home / "status.json"
                if (abs(time.time() - status_file.stat().st_mtime) < 30
                        and read_json(status_file).get("qq_connected") is True):
                    return "online", None
            except (ValueError, OSError):
                pass
            return ("bridge" if now - self.checking_since > 45 else "checking"), None
        self.checking_since = None
        if phase != "scan":
            return phase, None
        if url != self.last_url:
            self.last_url = url
            self.seen = now
        age = now - self.seen
        try:
            # A resumed desktop may have an hours-old code left in NapCat's cache.
            age = max(age, time.time() - (self.client.runtime / "cache/qrcode.png").stat().st_mtime)
        except OSError:
            pass
        if not url or age >= 120 or (force and now >= self.next_refresh):
            if now >= self.next_refresh:
                self.next_refresh = now + 15
                self.client.refresh()
            return "refresh", None
        return "scan", qr_image(url)


def show(home: Path, settings: dict):
    import tkinter as tk
    from PIL import ImageTk

    root = tk.Tk()
    name = PERSONAS[settings["host"]][1]
    suffix = str(settings["qq"]["bot_id"])[-4:]
    root.title(f"{name} · QQ 登录确认")
    root.configure(bg="#ffffff")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    font = "Microsoft YaHei UI"
    tk.Label(root, text=f"{name}的 QQ 登录", font=(font, 17, "bold"), bg="white",
             fg="#172A4C").pack(pady=(18, 5))
    tk.Label(root, text=f"请用手机上尾号 {suffix} 的 QQ 扫码并确认", font=(font, 11),
             bg="white", fg="#354C6B").pack(padx=28)
    viewport = tk.Frame(root, width=352, height=352, bg="white")
    viewport.pack(pady=(6, 0))
    code = tk.Label(viewport, bg="white", fg="#245091", font=(font, 15, "bold"))
    code.place(relx=0.5, rely=0.5, anchor="center")
    note = tk.Label(root, text="正在检查 QQ 登录状态…", wraplength=346, bg="white",
                    fg="#334867", font=(font, 10))
    note.pack(pady=(2, 6))
    pool = ThreadPoolExecutor(max_workers=1)
    current = None
    requested = False
    session = None
    active = True

    def refresh():
        nonlocal requested
        requested = True
        button.configure(state="disabled")
        note.configure(text="正在更新二维码…")

    button = tk.Button(root, text="刷新二维码", command=refresh, state="disabled",
                       font=(font, 10), relief="flat", bg="#EAF1FD", fg="#245091", padx=12, pady=4)
    button.pack(pady=(4, 16))

    def fetch(force):
        nonlocal session
        try:
            if session is None:
                from .cloud_link import RemoteLogin, linked
                client = (RemoteLogin(home, settings["host"]) if linked(home)
                          else NapCat(home, settings["qq"], qq_token(home)))
                session = LoginSession(client)
            return session.poll(time.monotonic(), force)
        except (ValueError, KeyError, TypeError):
            return "config", None
        except Exception:
            return "unavailable", None

    def tick():
        nonlocal current, requested
        if not active:
            return
        if current is None:
            current = pool.submit(fetch, requested)
            requested = False
        if not current.done():
            root.after(150, tick)
            return
        phase, image = current.result()
        current = None
        label, detail = LABELS.get(phase, ("正在刷新", "正在等待 QQ 返回新的登录码…"))
        if image is None:
            code.configure(image="", text=label)
            code.qr = None
            if phase == "manual":
                detail = "请先在手机 QQ 按提示恢复账号，完成后再获取新码。"
                button.configure(text="手机已处理，获取新码", state="normal")
            else:
                button.configure(state="disabled")
        else:
            code.qr = ImageTk.PhotoImage(image)
            code.configure(image=code.qr, text="")
            detail = "二维码会自动更新，扫码后请在手机 QQ 上确认。"
            button.configure(text="刷新二维码", state="normal")
        note.configure(text=detail)
        if phase == "online":
            root.after(1700, close)
        else:
            root.after(1000 if phase in ("confirm", "checking", "refresh") else 1800, tick)

    def close():
        nonlocal active
        active = False
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    root.bind("<Escape>", lambda _event: close())
    root.update_idletasks()
    x = max(10, (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2)
    y = max(10, (root.winfo_screenheight() - root.winfo_reqheight()) // 2)
    root.geometry(f"+{x}+{y}")
    root.after(20, tick)
    try:
        root.mainloop()
    finally:
        if session is not None and hasattr(session.client, "close"):
            pool.submit(session.client.close)
        pool.shutdown(wait=False)
