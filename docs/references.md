# 虚拟助手桌宠版 · GitHub 参考清单

[打开可搜索的网页版](https://loler001.github.io/virtual-assistant-desktop-pet/) · [Virtual Assistant - Desktop Pet Version](https://github.com/LOLer001/virtual-assistant-desktop-pet) · [核对版本 c46095a](https://github.com/LOLer001/virtual-assistant-desktop-pet/commit/c46095a96ad5cb23470fb00dd350631537955acd) · 2026-12-21

现版素材、交互和配套工具 16 项，早期接入与明确参考 8 项，选型调研 42 项。GitHub 核验到 65 个公开仓库，其中 1 个已归档。另有 1 个历史地址返回 404。

根据项目源码、素材署名、早期桥接脚本和调研记录整理。仅在搜索结果中出现、没有进一步查阅记录的项目未计入。表中地址指向上游仓库，具体采用范围见用途说明。

[项目说明](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/README.md) · [素材与授权](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/desktop_pet/assets/NOTICE.md)

## 现版素材与代码（5）

素材来源、算法移植和本机启动逻辑。

| 序号 | 项目地址 | 用途 | 核验 |
| ---: | --- | --- | --- |
| 1 | <https://github.com/YunYueSama/codex-deepseek-pet> | 大肥鱼原生透明图集、动作顺序和时长。桌面移动参考 walk.cjs，步行和跑步帧另有调整。 [图集与动作说明](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/desktop_pet/assets/NOTICE.md#L5-L11) | 公开 |
| 2 | <https://github.com/weit0529/gpt-pet> | 白龙的原始帧图、双向移动和视线表现。 [白龙图集说明](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/desktop_pet/assets/NOTICE.md#L13-L15) | 公开 |
| 3 | <https://github.com/Loping151/dsh-nekowhale-stickers> | 桌面气泡使用的 6 个原版 GIF 的授权出处，原作者为雾雪。 [表情授权说明](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/desktop_pet/assets/NOTICE.md#L17-L21) | 公开 |
| 4 | <https://github.com/marx-otto/dafeiyu-dsh-plugins> | 移植屏幕画面变化检测，帮助判断何时重新观察当前窗口。 [移植说明](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/desktop_pet/desktop_screensense.py#L104-L109) | 公开 |
| 5 | <https://github.com/microsoft/UFO> | 改编应用启动逻辑。启动范围由桌宠的本机权限设置控制。 [启动器说明](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/desktop_pet/desktop_ufo.py#L1-L9) | 公开 |

## 现版互动设计（5）

项目说明或代码明确列出的行为参考。

| 序号 | 项目地址 | 用途 | 核验 |
| ---: | --- | --- | --- |
| 6 | <https://github.com/CactusIsland/dafeiyu> | 近期对话与活动如何衔接、主动互动和 QQ 表情抽帧思路。 [代码注释](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/desktop_pet/core.py#L133-L139) | 公开 |
| 7 | <https://github.com/Yuuyuko-uu/dsh-speak-up> | 空闲时机和主动开口的触发条件。 [代码注释](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/desktop_pet/core.py#L133-L139) | 公开 |
| 8 | <https://github.com/SIiOC/astrbot-plugin-humanizer> | 聊天频率、气氛与口语表达。早期 AstrBot 环境还启用过文字版。 [项目说明](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/README.md#L131) | 公开 |
| 9 | <https://github.com/Sids15/desktop-sprite> | 悬浮窗口、气泡和拖动的交互参考。 [项目说明](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/README.md#L177-L180) | 公开 |
| 10 | <https://github.com/PhantatP/desktop-pet-studio> | 桌面状态展示、拖拽与气泡设计参考。 [项目说明](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/README.md#L177-L180) | 公开 |

## 宿主、协议与配套工具（6）

包含运行宿主、接口规范和选装工具。

| 序号 | 项目地址 | 用途 | 核验 |
| ---: | --- | --- | --- |
| 11 | <https://github.com/deepseek-ai/deepseek-harness> | 大肥鱼的运行宿主及桌面插件接入资料。 [项目说明](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/README.md#L177-L180) | 公开 |
| 12 | <https://github.com/NapNeko/NapCatQQ> | 本机 QQ 后台消息桥接，通过 OneBot 接收私聊和发送回复。 [QQ 连接器](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/desktop_pet/connectors.py#L1-L8) | 公开 |
| 13 | <https://github.com/botuniverse/onebot-11> | QQ 的消息段、事件和动作协议。 [协议引用](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/README.md#L145) | 公开 |
| 14 | <https://github.com/ggml-org/llama.cpp> | 选配的本机视觉模型运行服务，供窗口内容识别。 [本地识屏说明](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/README.md#L125) | 公开 |
| 15 | <https://github.com/ggml-org/whisper.cpp> | 视频缺少可用字幕时的可选本机语音转录。 [语音转录说明](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/README.md#L155) | 公开 |
| 16 | <https://github.com/FFmpeg/FFmpeg> | 选配的本机音频解码工具。原说明链接到 FFmpeg 官网，此处补列官方 GitHub 镜像。 [语音转录说明](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/c46095a96ad5cb23470fb00dd350631537955acd/README.md#L155) | 公开 |

## 早期接入与功能参考（8）

用于原型、迁移或方案研究。保留早期调用与当今实现的区别。

| 序号 | 项目地址 | 用途 | 核验 |
| ---: | --- | --- | --- |
| 17 | <https://github.com/Jack-Cherish/DSQQ> | 早期 QQ 接入和部署参考，早期部署使用其发行包中的 NapCat。 | 公开 |
| 18 | <https://github.com/AstrBotDevs/AstrBot> | 早期私聊、模型及人格插件的运行框架。 | 公开 |
| 19 | <https://github.com/zhouwu97/AstrQQBridge> | 早期接入桌面 QQ 私聊窗口的桥接方案，后来转向 NapCat。 | 公开 |
| 20 | <https://github.com/yuanstarstar/dafeiyu-hub> | 早期脚本实际调用过它的扫码登录和评论模块。现版 B 站能力在插件自身的连接器中实现。 [早期调用版本](https://github.com/yuanstarstar/dafeiyu-hub/commit/5f90bf0781882d142abc72b1562dcda1e8aa71cc) | 公开 |
| 21 | <https://github.com/zexuanw958-svg/dafeiyu-config-pack> | 早期人设、插件搭配与部署配置参考。 | 公开 |
| 22 | <https://github.com/whyever77/dafeiyu-astrbot> | 早期短句、接梗和角色语气参考。 | 公开 |
| 23 | <https://github.com/Vegra85/astrbot_plugin_fatfish_alive> | 消息合并、拟人化表达和上下文衔接参考。 | 公开 |
| 24 | <https://github.com/Alterssss/dsh-bili-whale> | 研究根据简介、字幕和作息挑选内容、决定是否分享。 | 公开 |

## B 站、人格与记忆调研（12）

核对过功能说明、源码或教程关联仓库，未据此认定当前在加载相应插件。

| 序号 | 项目地址 | 用途 | 核验 |
| ---: | --- | --- | --- |
| 25 | <https://github.com/YOYOLnFu/dsh-bili-pond> | 比较主动浏览、评论及互动权限设置。 | 公开 |
| 26 | <https://github.com/c1overzz/dsh-bili-scroll> | 比较定时浏览、观看历史、摘要及私信互动方案。 | 公开 |
| 27 | <https://github.com/Yuuyuko-uu/dsh-bili-subagent> | 研究选片与主角色评论、提及和私信之间如何分工。 | 公开 |
| 28 | <https://github.com/AuraKaliya/dsh-dafeiyu> | B 站账号接入与互动功能调研。 | 公开 |
| 29 | <https://github.com/baishuyue/dsh-feiyu> | B 站评论、接梗与回复方式参考。 | 公开 |
| 30 | <https://github.com/Yuuyuko-uu/dsh-fish-memory> | 会话记忆及上下文管理调研。 | 公开 |
| 31 | <https://github.com/LINYT1416/dsh-feiyu-companion> | 跨渠道情绪、分层记忆、日记和主动想法的机制比较。 | 公开 |
| 32 | <https://github.com/MX3a48c5/dsh-fish-tone> | 聊天语气和表达风格调研。 | 公开 |
| 33 | <https://github.com/a251231/whale_persona_plugin> | 人设与陪伴行为候选。 | 公开 |
| 34 | <https://github.com/aureth-labs/dsh-aurabot><br>原地址 <https://github.com/aureth-labs/dsh-aurabot-qq> | 早期一体化大肥鱼与 QQ 互动方案，仓库已更名。 | 地址变更 |
| 35 | <https://github.com/acceleratorcxy/astrbot_plugin_dafeiyu_core> | 人格插件方案比较。 | 公开 |
| 36 | <https://github.com/lazytsuki/dafeiyu> | 早期大肥鱼方案选型时查过仓库资料。 | 公开 |

## QQ 接入方案调研（7）

适配器、客户端、官方机器人和备用部署方案。

| 序号 | 项目地址 | 用途 | 核验 |
| ---: | --- | --- | --- |
| 37 | <https://github.com/AstrBotDevs/AstrBot-desktop> | 早期 Windows 发行包和部署方式。 | 公开 |
| 38 | <https://github.com/tencent-connect/bot-docs> | 官方机器人身份、权限与私聊接入路线比较。 | 公开 |
| 39 | <https://github.com/tencent-connect/botgo> | 官方 QQ 机器人 Go SDK 方案。 | 公开 |
| 40 | <https://github.com/DandanLLab/SnowCatQQ> | 早期 QQ 桥接候选。 | 已归档 |
| 41 | <https://github.com/LuckyLilliaDev/LuckyLilliaBot> | 比较个人 QQ 接入方案。 | 公开 |
| 42 | <https://github.com/LuckyLilliaDev/LuckyLillia.CLI> | 比较 QQ 接入端的命令行部署方式。 | 公开 |
| 43 | <https://github.com/LuckyLilliaDev/LuckyLillia.Desktop> | 比较 Windows 客户端与桌面启动方案。 | 公开 |

## 大肥鱼与桌宠动作调研（10）

比较角色造型、动作、图集、桌面显示和素材授权。

| 序号 | 项目地址 | 用途 | 核验 |
| ---: | --- | --- | --- |
| 44 | <https://github.com/fywdy/chatgpt-chibi-pets> | 早期 Q 版造型与素材声明。 | 公开 |
| 45 | <https://github.com/PC2005-cloud/dsh-pet> | DeepSeek 桌宠实现候选。 | 公开 |
| 46 | <https://github.com/MerZlin/dsh-pet-indesktop> | 在桌面显示角色的方案候选。 | 公开 |
| 47 | <https://github.com/xiaoweigen/deepseek-dafeiyu-assets> | 大肥鱼素材及使用条件调研。 | 公开 |
| 48 | <https://github.com/Buds-2025/DeepSeek-pet> | DeepSeek 桌宠图集候选。 | 公开 |
| 49 | <https://github.com/bauerelizabeth07139/dsh-pet-dafeiyu> | 大肥鱼桌宠美术方案候选。 | 公开 |
| 50 | <https://github.com/bianbian-666/Codex-dafeiyu> | Codex 版大肥鱼形象参考候选。 | 公开 |
| 51 | <https://github.com/gmskywalker/deepseek-fat-fish-codex-pet> | 对比双向八帧小跑、手臂和裙摆的运动。 | 公开 |
| 52 | <https://github.com/lilulj/dsh-dafeiyu-pet> | 角色动作与素材授权对比。 | 公开 |
| 53 | <https://github.com/minedalang/dafeiyu> | 桌宠形象、动作及桌面功能比较。 | 公开 |

## 白龙与 Codex 桌宠调研（10）

白龙形象、移动动画、视线和 Codex 适配的候选方案。

| 序号 | 项目地址 | 用途 | 核验 |
| ---: | --- | --- | --- |
| 54 | <https://github.com/jingh12312-rgb/bailong-desktop-pet> | 白紫色 Q 版形象与透明动画对比。 | 公开 |
| 55 | <https://github.com/xiamoqingliang/bailong-codex-pet> | Codex 适配、角色外观和状态展示。 | 公开 |
| 56 | <https://github.com/oy-hellohi/codex-dragon-pet><br>原地址 <https://github.com/ouyang070125-cmyk/codex-dragon-pet> | 白龙九组动作和多方向视线的候选，仓库地址有变动。 | 地址变更 |
| 57 | <https://github.com/caritivememory-ops/chatgpt-longniang-pet> | 白龙造型及图集候选。 | 公开 |
| 58 | <https://github.com/yy20040412yy/gpt-dragon-girl-pet> | 龙娘动作与图集比较。 | 公开 |
| 59 | <https://github.com/AcidHCL/codex-companion> | Codex 桌宠交互与素材方案调研。 | 公开 |
| 60 | <https://github.com/chenyi380/baili-codex> | 角色造型选型。 | 公开 |
| 61 | <https://github.com/Wunsch2048/codex-bailong-desktop-pet> | 白龙桌面版参考候选。 | 公开 |
| 62 | <https://github.com/bittercandy/qingyu-gpt-dragon> | 白龙角色素材比较。 | 公开 |
| 63 | <https://github.com/Zheng-baiting/gpt-dragon-pet> | 白龙图集候选。 | 公开 |

## 识屏与桌面控制调研（3）

Windows 窗口和视觉交互方案的比较。

| 序号 | 项目地址 | 用途 | 核验 |
| ---: | --- | --- | --- |
| 64 | <https://github.com/pywinauto/pywinauto> | Windows 控件读取及桌面交互路线调研。 | 公开 |
| 65 | <https://github.com/microsoft/WindowsAgentArena> | Windows 桌面智能体交互方案及测试环境参考。 | 公开 |
| 66 | <https://github.com/obscurid/visionagent> | 当时尝试查阅的视觉交互项目。此次 GitHub API 返回 404，保留原地址供辨认。 | 404 |
