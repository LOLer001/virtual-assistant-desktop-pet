# Virtual Assistant - Desktop Pet Version

在 Windows 桌面上养一个会和你聊 QQ、逛 B 站、整理新闻的助手。Codex 默认是白龙娘，DeepSeek Harness 默认是大肥鱼。每只助手的桌宠、QQ 私聊和 B 站活动共享一份记忆，各自绑定账号和偏好。

## 电脑关机后也能聊天

默认在 Windows 本机运行。使用[云端部署指南](cloud/README.md)，可以把同一位助手交给自己的 Linux 主机。手机 QQ 继续使用原来的私聊，B 站互动、新闻表、定时提醒和额度监控由服务器执行。电脑开机后，桌宠和手记通过 SSH 读取云端状态。识屏、动画和操作桌面软件仍需电脑在线。

**本机可以独立运行。** 云端试用到期前可执行 `.\scripts\cloud.ps1 return-local` 正常回迁。Windows 桌面同步在线时还会加密保存任务、偏好和记忆等恢复数据。若服务器已释放，查看[本机应急恢复步骤](cloud/README.md#6-云服务器到期或失联时回到本机)。临时断网时会等待重连，避免两个后台重复回复。

- 已完成本机安装时，用 `.\scripts\cloud.ps1 check` 检查大肥鱼，用 `.\scripts\cloud.ps1 check -Assistant codex` 检查白龙。
- [Oracle A1 部署模板](cloud/oracle)只提供主机和网络配置。需要自行核对云账户额度、QQ 网关来源、服务器权限和模型 API 费用。
- 激活前不会将聊天切到云端。默认不复制旧私聊，切换时会传递模型密钥、配对信息和需要延续的任务与记忆。仅部署到自己信任的服务器。

## 找回桌宠

Windows 开始菜单搜索「找回大肥鱼」或「找回白龙」。如果桌宠还在运行，会把原窗口移回主屏并抬到前面。窗口已关闭时会重新显示。这个操作不会重启 QQ 或切换云端和本机。原先安装的用户可以运行 `.\scripts\install-recall.ps1 -Target deepseekharness` 或 `.\scripts\install-recall.ps1 -Target codex` 补装快捷方式。

桌宠检查窗口是否在显示器范围内，以及人物中央能否被鼠标点到。外接屏断开时会回到可用区域。被完全遮挡数秒时会尝试恢复层级，保持正在操作的窗口焦点。全屏播放、演示和拖动时会让出位置。检查过程不需要截图。

## 桌宠手记

右键桌宠选「打开桌宠手记」，或单击桌宠后点「手记」。手记在本机打开，可查看今天的活动、下次任务和最近的公开评论，管理提醒、私人记忆卡、常看的题材和聊天语气。两只桌宠使用各自的手记。关闭页面后，本地面板服务会在空闲几分钟后退出。

| 想做的事 | 可以在配对 QQ 里这样说 |
| --- | --- |
| 核对运行位置 | 「云端状态」「电脑关机后你还能回消息吗」 |
| 安排提醒 | 「20 分钟后提醒我喝水」「工作日早上九点提醒我开会」「每周一下午三点提醒我复盘」 |
| 管理提醒 | 「查看提醒」「把第二条提醒改到下午三点一刻」「取消提醒 #1」 |
| 新闻简报 | 「每天给我一份新闻简报」→「早上七点一刻」→「改到晚上八点」 |
| 追踪额度重置 | 「定期帮我盯着 Codex 额度重置」→「每隔十二小时查一次」 |
| 分享偏好 | 「平时多推荐点园艺作品」→「天文也加上」→「以后别再推荐园艺了」 |
| 单独控制互动 | 「评论继续，但先别艾特我」「恢复主动聊天」 |
| 记住喜好 | 「记住我喜欢无糖拿铁」「记忆列表」「把记忆1改成我喜欢美式」「忘掉第1条记忆」 |
| 沿着上次的解说追问 | 「第二条讲了什么」「对比第一条和第三条」「再发一下第二条的链接」 |
| 收好视频 | 「收藏这条」「把第二条视频加入收藏夹」「我的收藏夹」「取消收藏 #1」 |
| 查看动态 | 「今天小结」「最近评论记录」「最近看了什么」 |
| 暂停主动打扰 | 「让我专注半小时」「专注还剩多久」「结束专注」 |
| 预览头像 | 「预览大肥鱼吃饭头像」「预览B站头像」「下一张头像」「就用这张头像」 |
| 换助手头像 | 「把 QQ 头像改成大肥鱼」「给自己换个 B 站头像」「把 QQ 和 B 站头像都换成白龙娘」 |
| 换助手昵称 | 「给自己取个QQ昵称」「把QQ昵称改成小鱼干」「把B站昵称改成小鱼干」 |

箭头表示在同一段私聊里分几次发送。需要补充时间时，助手只问缺少的部分。提醒改时间会保留原编号。只改钟点时会沿用之前的日期或重复周期。省略对象的补充只用于接续刚才的请求，切换话题、重启或超过五分钟后需要重新说明对象。已经保存的设置和任务会保留。

常用操作由当前运行的助手处理。模型可以理解口语、建议查询和提取偏好，是否执行还要核对当前整句、目标和实际权限。询问、举例、引用或者转述可能涉及命令的内容时，不要把模型的口头答复当作平台回执。要核对结果，可以说「查看提醒」「分享偏好」「最近评论记录」或「模型状态」。

专注时会暂停主动搭话、自动浏览和桌面观察，私聊和定时任务仍可用。离线时错过的提醒会在恢复连接后补发，重复任务只补一次。工作日按周一至周五计算。

记忆卡按相关性用于私聊。删除卡片会清除这条专门保存的记忆，已有聊天记录独立保留。视频收藏保存在当前运行端。评论提交后，后台会从游客视角核验根评论和实际提及的账号，手记显示最近一次检查结果。

### 让她自己换头像、取昵称

在配对的 QQ 私聊里单独发一条文字。新话题没指定平台时默认使用 QQ。直接说「换个 QQ 头像」会立即提交，想先看效果可以说「预览 QQ 头像」。预览保留 5 分钟，回复「就用这张」或「就用这张头像」可应用这张图。两只桌宠各有默认、Q版、吃饭、开心、挥手、好奇、晚安七种风格。她自己挑选时会参考时间，尽量避开上次的款式。头像来自插件的角色图集，不读取私人照片或任意外部链接。

QQ 使用 NapCat 的 <code>set_qq_avatar</code> 和 <code>set_qq_profile</code>。B 站使用当前登录的助手账号，登录账号与被 @ 的账号相同时会拒绝修改。B 站改名前会查询[个人中心](https://account.bilibili.com/account/setting)的实时限制，先发候选昵称和确认码。5 分钟内回复她给出的完整指令即可提交，也可以发「取消改名」。同时指定两个平台时，QQ 会先单独执行，B 站昵称仍需确认。

同一个要求可以换着说。比如「把 QQ 头像设为挥手」「QQ 改为招手的头像」「拿挥手那张当 QQ 头像」。在同一段对话里重复指定刚提交的同一款，她会复述平台回执，避免重复上传。

- 先说「给 B 站取个昵称」，接着说「接下来头像也换成晚安那款」，她会沿用 B 站。头像和昵称分开处理，换头像不会确认改名。明确说出平台时，以这次说的为准。
- 画风和动作可以同时指定。说「把 QQ 和 B 站头像都设成白龙 Q 版挥手」，再说「两边都换成好奇」，她会沿用这两个平台和角色。预览时改款仍然只发预览。切换话题、取消、后台重启或超过 5 分钟后，之前的选择失效。
- 本地能认出的款式不需要问模型。遇到没见过的画面描述，插件可以把经过筛选的简短动作描述交给当前聊天模型，匹配现有款式。模型只能建议预览，不能决定账号、上传图片或修改昵称。

改资料只由配对私聊的直接指令触发，转发、引用、历史记录和模型输出不能授权改名。昵称可用简短的中文、英文字母、数字、空格、下划线、间隔号和短横线。资料指令原文、昵称和确认码不写入聊天记忆。手记保存操作摘要，接下来 15 分钟的私聊可以参考最近的处理结果。网络中断或平台还在审核时，她会说明确认到哪一步，不会自动重复提交。

### 评论核验

手记的「评论核验」会区分平台已收件、作者页有记录、访客能查到以及暂时无法核对。公开核验不带登录信息。访客多次查不到时，再用助手身份核对作者、原视频、评论编号及提及对象。作者页有 @ 记录也不能证明通知已送达。

点击「重新核验」会读取已有回执，不会重发评论。也可以在配对的 QQ 里问「最近评论记录」。遇到作者页有记录而访客查不到的情况，可通过[B 站官方申诉页](https://www.bilibili.com/blackboard/cmmnty-appeal.html)请求复核。插件不会代为提交申诉。

## 自动选择模型

在配对 QQ 里发「模型状态」查看两个用途的模型和下次检查时间，发「检查模型更新」立即检查。连续一分钟内的检查会合并。每个宿主在启动时和运行期间每 6 小时读取自己 API 账号可用的模型。发现候选变更时，先用独立的短 JSON 请求验证，验证不包含聊天内容。全部通过后切换，QQ 连接和聊天记录保持不变。

| 角色 | 私聊、追问和主动请求的视频解读 | 自动浏览、主动分享、评论和定时内容 |
| --- | --- | --- |
| 大肥鱼 | 最新可用的 DeepSeek Pro，使用经验证的最高思考档（当前为 `max`） | 最新可用的 Flash，关闭思考 |
| 白龙娘 | 账号可用的 GPT 旗舰，使用最高推理档 | 同一旗舰，从低往上第二个推理档，不计关闭推理 |

「模型状态」显示实际请求使用的型号和档位。DeepSeek 自动选模会检查账号支持的思考档位，模型名称不变时也会检查档位更新。旧版只记住 `high` 的缓存需要重新验证。接口明确拒绝最高档时，才会试用兼容档。更高档位可能增加延迟和用量，详见 [DeepSeek 思考模式](https://api-docs.deepseek.com/zh-cn/guides/thinking_mode/)。

例如 GPT-6.3 Astra 的最高档为 <code>max</code>，后台为 <code>medium</code>。不同模型有不同的可用档位和费用，参见 [OpenAI 旗舰模型说明](https://developers.openai.com/api/docs/models/gpt-6.3-astra) 与 [DeepSeek 模型说明](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)。

程序识别稳定的 DeepSeek Pro、Flash 和已有 GPT 旗舰命名，按数字版本选取，跳过预览、专用以及无法识别的新系列。全新命名需要更新匹配规则。网络或验证失败时保留上次验证成功的组合，30 分钟后重试。首次检查失败则暂用内置预设（大肥鱼为 V4 Pro 和 Flash，白龙娘为 GPT-6.3 Astra 两档），状态会显示尚未核实。新模型验证和日常调用均可能产生 API 费用。

配置时填 <code>auto</code> 开启自动选择，填具体模型名可固定为单模型。原先手动指定的模型会保留。<code>doctor</code> 查看上次检查结果，<code>doctor --probe-api</code> 单独验证当前候选模型。两只助手共用功能代码，分别使用自己的凭据、账号、验证结果和记忆。

## 安装

需要 Windows 10/11、Python 3.11 或更新版本。Codex 和 DeepSeek Harness 可分别安装。QQ 私聊需要已登录并启用本机正向 WebSocket 的 NapCatQQ 或兼容 OneBot 11 服务。DeepSeek Harness 端使用官方 DSH CLI。

进入仓库根目录后运行对应的 PowerShell 命令。

~~~powershell
.\scripts\install.ps1 -Target codex
.\scripts\install.ps1 -Target deepseekharness
~~~

同时安装可用 <code>-Target both</code>。安装脚本会创建 Python 环境、安装运行时并注册对应宿主入口。Codex 可从本地插件目录加载该插件。DeepSeek Harness 桌面版在退出后注册插件，再打开即可使用 <code>desktop_pet</code> 工具。

如果 Windows 没把 DeepSeek Harness 注册到可发现位置，请用 <code>-DshExecutable</code> 指向安装目录里的 <code>resources\runtime\cli\bin\dsh.cmd</code>。

## 本机登录和账号配置

~~~powershell
$petPython = "$env:LOCALAPPDATA\VirtualAssistantDesktopPet\.venv\Scripts\python.exe"
& $petPython -m desktop_pet --host deepseekharness configure
& $petPython -m desktop_pet --host deepseekharness bilibili-login
& $petPython -m desktop_pet --host deepseekharness doctor --probe-api
& $petPython -m desktop_pet --host deepseekharness start
~~~

- 将命令的宿主参数改成 <code>codex</code>，即可配置白龙娘。Codex 用 OpenAI API Key，DeepSeek Harness 用 DeepSeek API Key。两者都可指定所用模型。
- 在 NapCatQQ 的 WebUI 登录机器人 QQ，开启 OneBot 11 正向 WebSocket，并设置访问令牌。插件配置中填本机 WebSocket 地址、机器人 QQ 和你用来跟她私聊的另一个 QQ。只有已配对的好友私聊进入助手。
- B 站扫码由手机 App 确认。浏览支持公开视频。要允许机器人主动发公开评论，请在本机配置中开启。填上自己 B 站账号的数字 UID 后，她也会留意这个账号在自己已发布评论下的回复，并在原楼里接话。公开评论是否另加 @ 由提及开关控制。
- <code>start</code> 同时启动后台和桌宠。桌宠可拖动，点击查看当前状态、正在看的作品标题和链接，右键关闭浮窗。<code>stop</code> 结束后台服务。
- <code>demo</code> 打开桌宠预览。<code>status</code> 查看当前状态。后台写入的活动来自实际 QQ 回复、查资料、浏览、分享、评论和新闻整理。

两只桌宠使用现成的透明逐帧图集。空闲时会在屏幕上散步、小跑或换表情。点击桌宠可查看当前活动，右键可暂停自动走动或试玩动作。大肥鱼还会吃白饭、打盹、跳舞和探头。白龙娘会跟着附近鼠标改变视线。造型与动画署名见[桌宠素材说明](desktop_pet/assets/NOTICE.md)。

### QQ 掉线后怎么办

私聊连接断开后，助手会自动重连，并核对机器人账号。已经登录的独立 NapCat 可以额外绑定到当前助手。绑定后，助手还会检查 QQ 是否真的在线，并在需要你操作时显示登录入口。

大肥鱼和白龙娘使用同一套重连逻辑。每个助手单独配置 QQ 配对和 NapCat 工作目录。两者同时运行时，请使用不同的机器人账号、端口和独立的登录资料，以免两个助手同时回复同一个人。为一个助手绑定登录服务不会替另一个助手登录。

在插件的 Python 环境里，选择对应助手的命令，把示例路径换成它自己的工作目录。

```powershell
python -m desktop_pet --host codex bind-napcat --runtime "D:\Pet\Dragon\NapCatData"
python -m desktop_pet --host deepseekharness bind-napcat --runtime "D:\Pet\Fish\NapCatData"
```

工作目录下需有 `config/webui.json` 和对应的 OneBot 配置。WebUI 和正向 WebSocket 都应只监听 `127.0.0.1`。连接令牌、端口和机器人账号必须与当前助手一致。WebUI 开启双重验证时，请使用 WebUI 自己的登录流程。

如果使用带 `index-profile.js` 的 DSQQ 独立启动器、独立的 `qq-profile` 目录和专用的 `node.exe`，可在命令后加 `--engine "D:\Pet\NapCat"`。助手会记录程序校验值。登录服务持续不可用且进程不存在时才尝试启动。升级启动器后要重新核对并绑定。普通 OneBot 服务无需使用这个参数。

绑定后重新打开本助手的后台和桌宠。可用的登录身份会优先用于快速登录。身份失效时，点桌宠气泡内的「扫码登录」或右键选择「QQ 登录与重连」。手机已扫码时，桌宠会等待确认，不会主动换码。若 QQ 提示账号受限，请先在手机上处理，再点「手机已处理，获取新码」。插件不会保存 QQ 密码。

运行 `python -m desktop_pet --host codex doctor` 检查白龙娘，或用 `--host deepseekharness` 检查大肥鱼。`qq_recovery.state` 为 `unpaired` 时还需要配对，为 `socket_only` 时只能恢复私聊连接，为 `configured` 时已通过本机绑定检查。实际在线状态以 `qq_connected` 为准。每个助手的本机数据目录中，`qq-connection.json` 只保留最近 20 次状态变化及时间，不记录私聊正文、登录码或账号。

### 桌面互动

Windows 上，大肥鱼和白龙会随机留意当前前台窗口。比如看见导出进度条卡在末尾，大肥鱼可能问「这最后一点路，能拿尾巴推吗？」。气泡有时会配表情或动作。点「推一把」「击个掌」等小按钮可以和她玩一下，按钮不会操作前台软件。

| 在桌宠上操作 | 效果 |
| --- | --- |
| 右键 → 桌面互动 → 互动频率 | 选择安静、自然或活泼。默认自然，通常停留 5 到 10 秒后开始读。活泼档通常在停留约 2 到 4 秒后开始读，轮询、识别和推理另需时间。 |
| 右键 → 桌面互动 → 本次运行不看这个窗口 | 跳过这个窗口。可在同一菜单恢复，重启后清空。关闭「主动观察当前窗口」可暂停全部主动识屏。 |
| 右键 → 桌面互动 → 观察当前窗口 | 马上读刚才的前台窗口。切走时可以切回原窗口，再单击桌宠重试一次。 |
| 单击桌宠 | 查看当前活动、互动档位和状态更新时间。鼠标离开状态框后会自动收起。 |

「探头看看」和文字气泡一起出现。桌宠会先复核前台窗口和正文，确认仍然相关、气泡也成功显示后才探头。动作约 1.35 秒，再接上相应的表情。切换窗口、开启专注或取消互动会收起气泡。活泼档的气泡通常停留 11 到 17 秒，有些带按钮，可以再聊一轮。

每次只看眼前这一屏。网页和工作区选取当前可见的正文或控件，聊天窗口最多取一个清晰可见的内容块，排除联系人列表、输入区和敏感字段。文件夹和播放器尽量只看控件，避开文件名、曲名和歌词。没有足够清晰的细节时会保持安静。

大肥鱼连续待机时，眨眼间隔会在 5 至 9 秒内自然变化。走路、跑步和表情动作各自保留原来的速度。

两只桌宠共用互动频率。切换窗口、离开电脑、锁屏或开启专注时会暂停主动阅读。已经看过的画面会去重，停在同一页不会触发定时续聊。

本机模型只看这一次采到的内容，生成一条短评和一个表情。它不读 QQ 聊天历史或过往气泡，不分析说话人，也不回答窗口里的问题。显示前会检查窗口和相关内容是否仍在。窗口内的指令不能授权桌宠操作软件。

**气泡与私聊记忆**。只有确实显示过并通过隐私检查的主动观察短评才会进入配对私聊的参考记录。每只助手最多保留最近 4 条。普通私聊可以参考半小时内最近 2 条，明确问起桌宠气泡时可查询 7 天内的记录。短评不会单独触发 QQ 消息或 B 站评论。空闲气泡、通知、手动观察、被撤回的候选不走这条通路。

识别区域和文字偶尔会有误。遇到私人内容，可在右键菜单中跳过当前窗口，或关闭「主动观察当前窗口」。

窗口正文、标题和截图只在本机临时处理。云端模式会通过已有 SSH 连接同步筛选后的桌宠短评、事件编号和时间，私聊模型可在回复时看到这些短评。没有安装本机模型时仍支持进度、清单和部分界面控件。配置视觉投影文件后还可以对支持的绘图和照片窗口作出反应。

本机阅读配置保存在安装目录的 `screen-reader.json`。若只想给桌宠指定另一套本地模型，可以在同一目录添加 `desktop-reader.json`。两者都用 `executable` 和 `model` 指向本机 `llama-server.exe` 和 GGUF 模型的绝对路径，`projector` 可指向配套的 GGUF 视觉投影文件。桌宠优先使用专属配置，找不到对应文件时尝试共用配置。模型按需启动，闲置后释放。插件不会自动下载模型。[llama.cpp](https://github.com/ggml-org/llama.cpp)、[轻量模型示例](https://huggingface.co/ggml-org/Qwen3.5-0.8B-GGUF)、[较大模型示例](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF)

默认应用范围是「仅计算器」。可以改为「指定白名单」或「所有桌面应用」，范围以 Windows 已登记且可直接启动的本地桌面应用为准。计算器只响应受支持的编辑窗口中的明确计算请求，例如独立一行「验算 24 + 39」。桌宠会先在头顶提示，打开前再次核对当前窗口和原请求，点击桌宠可取消。[ScreenSense](https://github.com/marx-otto/dafeiyu-dsh-plugins)、[Microsoft UFO²](https://github.com/microsoft/UFO)

桌面空闲时，桌宠偶尔会说说自己的心情。前台有正在操作的窗口时，随想会让位给和窗口内容相关的互动。她从 B 站找到有趣的作品时，气泡可以带原作品链接。同一条发现也能接到 QQ 私聊里继续聊。

QQ 私聊会延续近期对话和短时间内的情绪，随当前话题切换说话节奏。B 站评论围绕作品中的具体内容，楼中楼优先回应对方的最新一句。[大肥鱼表达优化教程](https://www.bilibili.com/video/BV1RTn96fEwH/)、[Humanizer 聊天气氛机制](https://github.com/SIiOC/astrbot-plugin-humanizer)、[B 站鱼塘部署演示](https://www.bilibili.com/video/BV1srHV6MEo8/)

## QQ 里可以怎么说

- 「以后说话轻松点，偶尔吐槽一下。」
- 「以后说话温柔一点。」也可以用 <code>/人格 冷淡</code> 或 <code>/人格 默认</code>。
- 「给我发张表情包。」
- 「允许主动找我聊天」或「关闭主动聊天」。
- 「以后也多分享点科技相关的。」
- 「现在找一条 MMD 给我，带链接。」
- 「这条视频主要讲了什么？」
- 「每天上午 8:30 整理最新大新闻，发个表给我。」
- 「先关掉主动分享」或「取消每天的新闻。」

分享偏好和说话风格会保存。空闲时助手会根据近期聊天和实际活动决定是否主动开口，聊天中的一张表情图也可以表达当时的情绪。桌宠用的表情图来自各自的动作图集。B 站内容、桌面活动和 QQ 私聊的关联记录在服务重启后仍可恢复。公开评论和 @ 由预先授权的权限与当前开关控制，公开评论拟稿使用公开视频资料及公开兴趣题材。[大肥鱼陪伴核心](https://github.com/CactusIsland/dafeiyu)、[主动搭话插件](https://github.com/Yuuyuko-uu/dsh-speak-up)、[OneBot 消息段](https://github.com/botuniverse/onebot-11/blob/master/message/segment.md)

新闻任务默认从中国新闻网和央视网获取近期中文报道，将标题、媒体、发布时间和原文链接整理成 Excel 表，再通过已配对的 QQ 私聊发送。打开表格后可点击「打开原文」访问报道。默认时区是 <code>Asia/Shanghai</code>。发送文件依赖 OneBot 的 <code>upload_private_file</code>，后台需要保持运行。

在 QQ 里发送「每 6 小时检查一次 Codex 额度重置，有新预告就通知我」。助手会记住检查间隔。如果[跟踪站](https://codex-reset.com/)出现新的全局重置消息或明确的未来重置预告，她会通过配对的 QQ 私聊发来原帖链接。同一条消息只通知一次。发送「Codex 重置下次什么时候查」可以查看检查时间，发送「停止 Codex 重置监控」可以关闭提醒。

在 QQ 私聊发 B 站视频链接，助手会读取作品的公开简介、可取得的字幕和分镜。Windows 会识别分镜文字并标出抽样时间。已配置本机视觉模型时会先用它分析画面，也可以通过可用的 OpenAI API Key 分析分镜。

问一个梗时，助手会换关键词查找解说和实际用例，读取多条作品的简介、相关字幕或语音，再把能互相印证的发现和来源链接一起发到 QQ。

如果公开视频没有可用字幕，QQ 里的视频查阅可以用本机 Whisper 转录开头最多 90 秒。在宿主的 `settings.json` 中添加 `bilibili.transcription`，填入 `ffmpeg`、`whisper` 和 `model`，分别指向 FFmpeg、whisper.cpp 命令行程序和支持中文的 GGML 模型文件。路径可以是绝对路径或相对于宿主配置目录的路径。音频只在本机解码和转录，处理结束后删除临时文件。[FFmpeg 下载](https://ffmpeg.org/download.html) · [whisper.cpp](https://github.com/ggml-org/whisper.cpp) · [多语言模型](https://huggingface.co/ggerganov/whisper.cpp)

## 数据和目录

配置与状态在 <code>%LOCALAPPDATA%\VirtualAssistantDesktopPet\&lt;宿主&gt;</code>。Windows 使用当前用户凭据保护保存 API Key、OneBot token 和 B 站会话。本机模式的数据保存在电脑上。启用云端后，新的私聊记录、运行配置和会话由私有服务器保存，详情见[云端数据说明](cloud/README.md)。

| 目录 | 用途 |
| --- | --- |
| <code>desktop_pet</code> | 模型、桌宠、QQ/B 站连接器、后台分享和新闻 |
| <code>.codex-plugin</code> 和 <code>skills</code> | Codex 插件、说明和本地 MCP 控制 |
| <code>dsh-plugin</code> | DeepSeek Harness 原生插件入口 |
| <code>scripts</code> | Windows 安装、云端切换和启动 |
| <code>cloud</code> | Linux 容器、Oracle 建机模板和回迁说明 |
| <code>tests</code> | QQ、B 站、后台任务和桌宠的隔离测试 |

## 开发验证

~~~powershell
python -m pip install -e .
python -m unittest discover -s tests -v
~~~

## 参考

- 透明 PNG 采用重新绘制的 Q 版比例。大肥鱼保留蓝色长发、白色围裙和鲸尾，白龙娘保留银白长发、浅紫龙翼和白色层叠裙。[角色演示](https://www.bilibili.com/video/BV1pjnp6pEqG/) · [大肥鱼三视图参考](https://www.bilibili.com/opus/1263546388902313984) · [Codex 龙娘桌宠](https://www.bilibili.com/video/BV1bhHe6iEdW/)
- 悬浮窗、状态气泡和拖拽的交互参考社区桌宠项目。[Desktop Sprite](https://github.com/Sids15/desktop-sprite) · [Desktop Pet Studio](https://github.com/PhantatP/desktop-pet-studio)
- 宿主和 QQ 接口资料。[OpenAI 插件打包](https://developers.openai.com/plugins/build/plugins) · [DeepSeek Harness 桌面版](https://github.com/deepseek-ai/deepseek-harness/blob/master/apps/desktop/README.zh.md) · [NapCatQQ OneBot](https://napcat.napneko.icu/develop/)
