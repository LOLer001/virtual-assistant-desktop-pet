# 电脑关机后，仍能在手机 QQ 上找到助手

让一台常开的 Linux 主机负责 QQ、B 站、模型调用和定时任务。Windows 桌宠通过 SSH 查看同一位助手的状态，手记也通过这条连接读写云端记录。电脑休眠不会触发后台交接。

默认仍在电脑本地运行。只有完成 `activate` 并核实 QQ 在线后，才适合关闭电脑。整个部署不需要公网 Web 服务、域名或公网 OneBot 端口。

| 功能 | 电脑关机、云主机和所需账号在线时 |
| --- | --- |
| 已配对的好友私聊、上下文、记忆卡、偏好、头像和昵称 | 由云端处理。平台确认、审核和风控仍然生效 |
| B 站浏览、按兴趣推荐、评论、提及和楼内回复 | 沿用授权与开关，需要在服务器上登录助手账号 |
| 国内新闻 Excel、提醒、额度重置跟踪 | 由云端按原时区执行，通过原来的 QQ 私聊发送 |
| 视频理解 | 可用简介、字幕、分镜文字和支持图像的模型，语音转录需要另装本地工具 |
| 桌宠动作、桌面识屏、打开允许的软件 | 电脑开机、桌宠运行时可用。只同步吃饭或打开允许应用的动作类型、编号与时间 |

## 1. 选择服务器

可用你自己管理的 Linux x86-64 或 ARM64 主机。需要非 root 的 SSH 管理账号、Docker Engine、Buildx、Compose v2、tar 和 flock。请给系统、QQ 运行数据、镜像和新闻表留足磁盘空间。Docker 组有接近 root 的权限，请只在可信专机上授予管理员。[Docker 权限说明](https://docs.docker.com/engine/install/linux-postinstall/)

**可选的 Oracle Cloud 路线**

[Always Free 规则](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)按账户和主区域计算。先确认主区域可用容量、剩余免费额度及价格预览。模板固定使用一台 A1 Flex、2 OCPU、12 GB 内存和 50 GB 启动盘，不能判断账户其他资源已占用多少配额。遇到缺货不会自动购买付费型号。云平台可能回收空闲实例，模型 API、超额存储和流量也可能产生费用。

1. 登录 [Oracle Cloud](https://www.oracle.com/cloud/free/)，在主区域打开资源管理器。把 [main.tf](oracle/main.tf) 和 [ubuntu.yaml](oracle/ubuntu.yaml) 放在同一个 ZIP 根目录，按[官方 ZIP 导入步骤](https://docs.oracle.com/en-us/iaas/Content/ResourceManager/Tasks/create-stack-local.htm)创建堆栈。已有这两个文件的部署包可以直接使用。
2. 使用 Terraform 1.5 或以上的受支持版本，选择目标区间和主区域。填入管理员网络出口的单个 IPv4 地址和 SSH 公钥。不要填私钥、模型密钥、QQ 或 B 站凭据。默认可用域为 1，缺货时可以选择主区域内其他可用域。
3. 先检查计划。入站只有指定来源到 TCP 22，未开放 3001、6099、手记或 Docker API。确认价格符合预期再应用。首次启动会通过 cloud-init 安装 Docker 组件。出口 IP 变更后，在堆栈中更新 `operator_ipv4` 并检查计划。
4. 从计算实例详情取得公网地址，通过控制台或串口输出核对主机密钥指纹。首次用 SSH 登录后执行 `cloud-init status --wait`、`docker info` 和 `docker compose version`。若登录早于 Docker 组设置完成，请断开重连。

以下使用已在 Windows OpenSSH 配置中核实过的别名 `pet-vm`。也可以传入 `ubuntu@服务器地址`。应当能在不输入远端密码的情况下执行这条检查，可使用系统 SSH 代理。不要关闭主机密钥检查。

```powershell
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes pet-vm "docker compose version"
```

## 2. 准备 QQ 网关

本项目不捆绑非官方 QQ 客户端。请使用你能核实来源、许可、版本和架构的 Linux NapCat 镜像。账号可能遇到安全验证或登录限制。不要将登录状态或模型密钥发送给镜像供应方。摘要能固定版本，不能证明发布者值得信任。

网关需要支持以下约定。

- 使用 `NAPCAT_UID` 和 `NAPCAT_GID` 访问持久目录。QQ 数据位于 `/app/.config/QQ`，配置和缓存位于 `/app/napcat/config`、`/app/napcat/cache`。首次启动应保留插件写入的 WebUI 和 OneBot 配置。
- OneBot 11 正向 WebSocket 使用 `127.0.0.1:3001`，登录接口使用 `127.0.0.1:6099`。需要支持登录状态、扫码、快速登录与账号核验。两个容器共享网络命名空间，不向主机映射端口。
- 网关只读挂载 `/data/reports`，用于发送新闻表。模型密钥、记忆库和 B 站会话不挂到网关。
- 可提供 `仓库/镜像@sha256:完整摘要`。也可先在服务器上核对并导入可信镜像归档，用 `docker image inspect --format '{{.Id}}' 你的镜像名` 获取完整的 `sha256:…` 镜像 ID。插件不会自动改用第三方镜像，也不接受浮动标签。

## 3. 在 Windows 上迁移

先按[安装说明](../README.md)装好桌宠并完成单个账号配对。在仓库根目录运行下列命令。默认操作大肥鱼。白龙用相同命令加 `-Assistant codex`，需使用另一组配对与模型凭据。两端的账户、数据库、目录和容器项目相互独立。

```powershell
.\scripts\cloud.ps1 check
$gateway = Read-Host '输入已核验的 QQ 网关镜像摘要或镜像 ID'
.\scripts\cloud.ps1 prepare -Target pet-vm -Gateway $gateway
```

`check` 只显示本机就绪情况，不打印密钥和账号。若配对或凭据缺失，请先在本机完成配置。`prepare` 检查 SSH、容器工具和镜像架构，只上传清单列出的程序与资源并构建镜像。它不切换聊天，也不使用模型密钥。构建需要访问镜像仓库、Debian 软件源和 Python 包源。

**以下操作会将指定助手的模型密钥、配对账号、已授权的 B 站设置、记忆卡、收藏、任务、偏好和操作回执发送到该服务器。** 确认它是你信任的主机，尽量选择私聊空闲时切换。

```powershell
.\scripts\cloud.ps1 activate
.\scripts\cloud.ps1 status
```

- 激活先用目标主机测试模型，可能产生少量 API 费用。验证通过后才停止本机收发，取得 SQLite 一致性快照，准备独立登录令牌，再交接后台。过渡期间可能短时收不到消息。
- 默认不迁移历史私聊、旧评论回复正文或完整活动轨迹。若明确想迁移聊天、旧视频上下文和非桌面活动记录，首次激活时使用 `activate -WithHistory`。两种方式都不传桌面截图、识屏记录、QQ 密码、Windows 凭据库、旧 OneBot 令牌或原有登录 Cookie。迁移包上限 32 MiB。
- 切换后新私聊、登录态和任务保存在服务器。Linux 私有文件依靠专用目录和系统权限保护，服务器管理员能读取这些数据。SSH 保护传输。模型仍会收到处理请求所需的上下文，个人聊天不参与公开评论拟稿。不要公开 `private/`、部署目录、SSH 配置或系统备份。
- 若状态要求扫码，执行下面的登录命令。QQ 用助手的手机账号确认。B 站也要用助手账号，不能拿要被 @ 的个人账号扫码。已有助手登录态时会检查新账号与原账号是否匹配。二维码只通过私有 SSH 连接送回本机展示。

```powershell
.\scripts\cloud.ps1 qq-login
.\scripts\cloud.ps1 bilibili-login
.\scripts\cloud.ps1 status
.\scripts\cloud.ps1 journal
```

`cloud_healthy` 表示助手心跳，`qq_connected` 表示指定账号已通过在线核验。`bilibili_session_saved` 表示保存过 B 站会话，实际请求时仍会核验。不要仅凭容器在运行就关机。

## 4. 验收和日常使用

1. 在配对 QQ 中发送「云端状态」。确认回复提到云端独立运行。可再发一条普通私聊和一条短时提醒。
2. 让电脑休眠或断网，手机改用移动网络，继续上一轮话题，核对提醒只收到一次。再让她读一条公开视频，核对返回的作品链接和可取得的证据。
3. 开机后启动原来的桌宠，在手记首页核对运行位置、QQ 状态和模型。专注、记忆、收藏与提醒会直接在云端操作。电脑网络中断时，手记会提示状态可能过期，不会自动重发未确认的写操作。

云端用 Docker 的重启策略处理进程退出，助手会重连 OneBot，并在可用时尝试恢复 QQ 登录。平台要求扫码、设备验证或账号恢复时仍需本人处理。收到同一账号、同一消息编号与发送时间的重复事件会去重，最近 256 个指纹可跨重启保留。平台没有补发的离线消息无法找回。

云端镜像带 FFmpeg 和中英文 Tesseract。识字来自可取得的公开视频分镜，无法保证读出低清小字或完整视频。需要语音转录时，将可信、可执行且与主机架构兼容的 `whisper-cli` 和中文可用的 `ggml-base.bin` 放在服务器对应项目的 `private/models/` 目录。程序运行时必须具备所需共享库，随后重启助手。没有安装时仍可使用字幕和分镜。

## 5. 维护和回迁

| 操作 | 作用 |
| --- | --- |
| `.\scripts\cloud.ps1 status` | 区分本机、待切换、云端和回迁中 |
| `.\scripts\cloud.ps1 resume` | 激活中断后重试启动原来的云端和桌面同步，保留原配对 |
| `.\scripts\cloud.ps1 upgrade` | 从当前受信任的代码构建新版，通过导入检查后仅替换助手。部署结构不兼容时停止更新 |
| `.\scripts\cloud.ps1 rollback` | 恢复上一次更新前的助手镜像。不会回滚数据库 |
| `.\scripts\cloud.ps1 return-local` | 核实云端收发已经停止，取回数据，再恢复本机后台 |
| `.\scripts\cloud.ps1 save-local` | 立即在 Windows 上刷新加密恢复副本 |
| `.\scripts\cloud.ps1 recovery-status` | 离线核对副本与本机数据，无须 SSH |

日常关闭桌宠或执行桌面端 `stop` 只会停掉本机显示或同步，不会关闭云端。云端根目录为服务器用户家目录下的 `.local/share/desktop-pet-cloud/<宿主>`。维护前请对私有数据做访问受限的备份，包含 `private/live` 的数据库和必要的恢复材料。升级失败可尝试回退镜像。涉及数据格式或部署结构变化时，应先回迁再按新版说明部署。

如果 SSH 断开，程序会保留原来的运行端，避免两端抢同一条消息。回迁时若无法核实云端已停，恢复连接后重试 `return-local`。不要删除 `cloud-link.json` 强制接管。回迁会保留原有桌面活动并合并云端对话、提醒和记忆，平台可能要求重新登录。云端副本仍保留在专用目录，下一次部署前会归档。确认回迁、备份和凭据处置完成后，再决定是否清理旧主机。

## 6. 云服务器到期或失联时回到本机

Windows 本地运行始终保留。上云后，电脑上的配置、当前用户加密的凭据、原数据库和本机 QQ 登录组件留在原处。电脑开机且桌面同步正常时，插件先尝试保存一份恢复副本，此后约每 5 分钟刷新一次。关机期间没有新的本地副本。云端不需要等这台电脑在线就能继续运行。

### 到期前可以连接服务器

先执行 `.\scripts\cloud.ps1 return-local`。程序会停止两个云端容器、核对停机结果、取回最新数据，再启动本机后台。等到状态显示本机运行、QQ 也能收发后再释放主机。这种方式可以带回云端新产生的对话。

### 服务器已经释放，无法连接

1. 先在云厂商控制台确认旧主机已释放，或已关机且不会再启动。短暂断网、欠费提示或 SSH 失败都无法证明云端已经停机。两端同时收发会产生重复操作。
2. 执行 `.\scripts\cloud.ps1 recovery-status` 查看本机最近可用副本的时间。此命令只读本机，云端失联时也可用。
3. 已确认旧云端停用后，执行 `.\scripts\cloud.ps1 recover-local -CloudRetired`。若仍能连接原主机，程序会拒绝应急接管，需走正常回迁。
4. 若副本缺失或损坏，只有在接受使用本机原有数据时，才加上 `-OriginalLocal`。这个选项会跳过副本。恢复后不要再开机运行旧云端，如需重新部署请先核实旧服务已经停用。
5. 用 `.\scripts\cloud.ps1 status` 核对运行位置，必要时用 `.\scripts\cloud.ps1 qq-login` 或 `.\scripts\cloud.ps1 bilibili-login` 重新登录。核对提醒、推送偏好与最后一次执行情况，避免重复处理副本保存之后已完成的事项。

应急副本只保存任务、记忆卡、设置、收藏、评论关联与防重复记录，不含原始私聊、活动轨迹、旧回复正文、密码、Cookie 或模型密钥。副本由当前 Windows 用户的 DPAPI 加密，并校验助手、云端节点和 QQ 配对。临时写入、解密验证和替换都在本机完成。副本只覆盖上次同步前的数据，无法补回离线期间新产生的对话或更改。副本更新失败会保留上一份。电脑重装或用户账号改变后，原用户的加密数据可能无法解密。

以上命令默认作用于大肥鱼。白龙使用相同功能，在命令后添加 `-Assistant codex`。
