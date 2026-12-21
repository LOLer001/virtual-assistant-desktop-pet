"""Stable status text for the overlay and the QQ connection monitor."""

# Only these fixed messages cross the process boundary. Never expose WebUI messages,
# URLs, login identifiers, QR data or credentials via the status file or log.
LABELS = {
    "reconnecting": ("正在重连", "QQ 连接断了，我正在重新连接。"),
    "starting": ("启动中", "正在恢复本机 QQ 服务。"),
    "quick": ("快速登录", "正在用这台电脑保存的 QQ 登录状态重新连接。"),
    "scan": ("请扫码", "我需要重新登录 QQ。\n点「扫码登录」，用手机确认就好。"),
    "confirm": ("请确认", "已扫到二维码，请在手机 QQ 上确认登录。"),
    "checking": ("核对中", "QQ 登录已确认，正在核对账号和私聊连接。"),
    "bridge": ("私聊未连上", "QQ 已登录，私聊接口还没连上。我会继续重试。"),
    "different": ("账号不符", "登录的不是这个助手绑定的 QQ，已暂停收发。请切换到绑定账号。"),
    "manual": ("需要验证", "手机 QQ 提示账号需要验证。\n请先按手机提示处理，再点「恢复登录」。"),
    "unavailable": ("连接中断", "本机 QQ 登录服务没有响应。我会继续检查，不会重复启动。"),
    "config": ("检查设置", "QQ 登录服务与本机绑定信息不一致。请检查账号、端口和连接令牌。"),
    "online": ("已连接", "QQ 已恢复，可以继续私聊。"),
}
NEEDS_USER = frozenset({"scan", "manual", "different", "confirm", "config", "unavailable", "bridge"})
BINDING = "qq-recovery.json"
