"""One visible sign-in window per assistant. Never log the login URL or leave a stale viewer open."""
from __future__ import annotations

import os
from pathlib import Path
from queue import Empty, Queue
import threading
import time
from urllib.parse import urlsplit

from .settings import PERSONAS


def checked_url(value: str) -> str:
    if (not isinstance(value, str) or not 10 < len(value) <= 2048
            or not value.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in value)):
        raise ValueError("B 站登录码格式不正确。")
    u = urlsplit(value)
    if ((u.scheme, u.netloc, u.path) != ("https", "account.bilibili.com", "/h5/account-h5/auth/scan-web")
            or not u.query or u.fragment):
        raise ValueError("B 站登录地址不正确。")
    return value


def image(value: str):
    import qrcode
    qr = qrcode.QRCode(border=4, box_size=1)
    qr.add_data(checked_url(value))
    qr.make(fit=True)
    qr.box_size = max(1, 350 // (qr.modules_count + 8))
    return qr.make_image().get_image()


class Attempt:
    """One bounded request. A late result from a closed window cannot update another."""
    def __init__(self):
        self.events = Queue()
        self.cancelled = threading.Event()
        self.process = None

    def attach(self, process):
        self.process = process
        if self.cancelled.is_set():
            self.cancel()
            raise RuntimeError("已取消登录。")

    def cancel(self):
        self.cancelled.set()
        if self.process is not None and self.process.poll() is None:
            try:
                self.process.terminate()
            except OSError:
                pass

    def display(self, url):
        if self.cancelled.is_set():
            raise RuntimeError("已取消登录。")
        self.events.put(("code", image(url)))

    def run(self, action):
        try:
            action(self.display, self)
        except Exception:
            result = "retry"
        else:
            result = "done"
        if not self.cancelled.is_set():
            self.events.put((result, None))


def present(host: str, cloud: bool, action) -> None:
    if os.name != "nt":
        # Keep the original viewer for non-Windows desktops without Tk.
        import tempfile
        import webbrowser
        with tempfile.TemporaryDirectory() as tmp:
            def display(url):
                path = Path(tmp) / "login.png"
                image(url).save(path)
                if not webbrowser.open(path.as_uri()):
                    raise RuntimeError("无法打开 B 站登录窗口。")
            action(display, Attempt())
        return

    import tkinter as tk
    from PIL import ImageTk
    root = tk.Tk()
    name = PERSONAS[host][1]
    mode = "云端" if cloud else "本机"
    root.title(f"{name} · B 站登录")
    root.configure(bg="white")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    font = "Microsoft YaHei UI"
    tk.Label(root, text=f"{name}的 B 站登录 · {mode}", font=(font, 16, "bold"),
             bg="white", fg="#15365d").pack(pady=(18, 6))
    tk.Label(root, text="请用助手号扫码，别用被 @ 的个人号", font=(font, 11),
             bg="white", fg="#354965").pack(padx=28)
    frame = tk.Frame(root, bg="white", width=400, height=360)
    frame.pack()
    frame.pack_propagate(False)
    code = tk.Label(frame, font=(font, 13), fg="#193d63", bg="white")
    code.pack(expand=True)
    note = tk.Label(root, font=(font, 10), bg="white", fg="#315073", wraplength=375)
    note.pack(padx=15)
    current = None
    started = None
    success = False

    def clear(text):
        code.configure(image="", text=text)
        code.image = None

    def begin():
        nonlocal current, started
        if current is not None or success:
            return
        clear("正在获取登录码…")
        note.configure(text="请先在手机 B 站 App 切到助手账号")
        refresh.configure(state="disabled")
        current, started = Attempt(), time.monotonic()
        threading.Thread(target=current.run, args=(action,), daemon=True).start()

    def close():
        if current is not None:
            current.cancel()
        root.destroy()

    def tick():
        nonlocal current, started, success
        if current is not None:
            try:
                kind, picture = current.events.get_nowait()
            except Empty:
                kind = None
            if kind == "code":
                code.image = ImageTk.PhotoImage(picture)
                code.configure(image=code.image, text="")
                note.configure(text="扫码后请在手机上确认，登录码失效后可在此刷新。")
                started = time.monotonic()
            elif kind == "done":
                clear("已核验 B 站登录")
                note.configure(text=f"已将助手账号接入{mode}，窗口即将关闭。")
                success = True
                root.after(1600, close)
                return
            elif kind == "retry" or time.monotonic() - started > 215:
                current.cancel()
                current = None
                clear("本次登录未完成")
                note.configure(text="请确认使用助手号。若二维码过期，点下方按钮重新获取。")
                refresh.configure(state="normal")
        root.after(200, tick)

    refresh = tk.Button(root, text="刷新二维码", command=begin, state="disabled",
                        bg="#dceeff", fg="#12335e", font=(font, 11), padx=18, pady=6, border=0)
    refresh.pack(pady=(12, 18))
    root.protocol("WM_DELETE_WINDOW", close)
    root.after(20, begin)
    root.after(120, tick)
    root.mainloop()
    if not success:
        raise RuntimeError("已关闭 B 站登录窗口，未确认登录。")
