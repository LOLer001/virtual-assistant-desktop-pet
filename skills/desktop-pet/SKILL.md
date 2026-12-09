---
name: desktop-pet
description: 启动或停止白龙娘桌宠，查看当前活动，协助本机配置 QQ、B 站和新闻任务。用户提到桌宠或 Virtual Assistant - Desktop Pet Version 时使用。
---

# 管理白龙娘桌宠

用桌宠的本地工具读取状态和诊断。用户明确要求启动或停止自己的桌宠时，调用相应操作。桌宠的活动来自运行时记录。用工具返回的状态说明它正在做什么。

如果 MCP 入口暂时不可用，可在 Windows PowerShell 读取本机安装记录，再调用同一个运行时。

```powershell
$petInstall = Join-Path $env:LOCALAPPDATA 'VirtualAssistantDesktopPet'
$petRecord = Get-Content -Raw -LiteralPath (Join-Path $petInstall 'installation.json') | ConvertFrom-Json
$petPython = Join-Path $petInstall '.venv\Scripts\python.exe'
Push-Location -LiteralPath $petRecord.projectRoot
try { & $petPython -m desktop_pet --home (Join-Path $petInstall 'codex') --host codex status }
finally { Pop-Location }
```

可以使用 `doctor` 诊断，用 `start` 和 `stop` 管理运行。首次在 Windows 安装时，从仓库根在用户自己的终端执行 `.\scripts\install.ps1 -Target codex -Configure -Start`。密钥在本机提示中输入。安装完成后，在 Codex 的插件目录中选择 Virtual Assistant Desktop Pet 来源并安装。若刚注册来源，重启 Codex 后再看目录。

QQ 私聊中的性格与新闻任务设置由运行时处理。需要授权 B 站时，在用户自己的终端运行 `bilibili-login`，在平台页面完成扫码。密钥与登录会话保存在本机。模型回复会通过用户配置的 API 处理对话上下文。
