"""Build an aside around verified details, without quoting a private conversation."""

from __future__ import annotations

import re

from .desktop_reactions import Reaction, blocked


# Public, generic nouns only. A private conversation may select these words,
# never introduce a name, path, number, arbitrary message or executable text.
_WORDS = """
桌宠 眨眼 表情包 表情 气泡 文字 状态框 探头 识屏 动画 走路 跑步 肩膀 摆臂 手臂
预览 按钮 图标 窗口 字号 字体 边距 阴影 圆角 锯齿 布局 头像 背景 边框 留白 对齐
配色 浅蓝色 深蓝色 蓝色 红色 橙色 绿色 紫色 黄色 暖色 冷色 深色 浅色 黑色 白色 灰色
测试 单元测试 回归测试 用例 编译 构建 日志 错误 报错 闪退 卡顿 黑屏 白屏 刷新 缓存 补丁 刷机
屏幕 系统 显示器 键盘 鼠标 手柄 触控 连接 网络 蓝牙 耳机 音箱 摄像头 设备 固件 驱动 功能 插件 声音 串口 丢帧 卡住 无响应
代码 函数 参数 返回值 接口 版本 更新 发布 部署 服务器 云端 本机 模型 断线 重连 掉线
分辨率 帧率 画面 像素 延迟 内存 空间 硬盘 文件夹 备份 恢复 数据 下载 上传 导出 进度
图表 表格 统计表 合计 金额 公式 折线图 柱状图 单元格 会议纪要 工作计划 计划 原型 评审
短片 时间轴 分镜 间距 文案 初稿 开场白 草稿 排版 标题 海报 照片 插画 漫画 草图 镜头 剪辑 转场 字幕 歌词
公交 地铁 背包 车站 火车 机场 手机 平板 电脑 笔记本 相机 续航 电池 价格 性能 重量 充电 夜景 拍照 镜头 出差 通勤
视频 电影 追剧 番剧 游戏 音乐 歌单 循环 随机播放 评论 分享 链接 直播 消息 提醒
岩石 海浪 沙滩 树枝 樱桃 巧克力 奶油 杯子 青釉 波纹 小草 草地 树荫 鲜花 松鼠 纸船 小鸟 池塘 鸭子 帽子 树梢 海鸟 白鸟 猫头鹰 小溪 溪水 山谷 面包 玻璃 荷叶 橡果 花瓣 路灯 瀑布 青蛙 蝴蝶 花朵 城堡 河边 桥梁 石头
山顶 露营 帐篷 旅行 车票 出发 高铁 飞机 海边 沙滩 星空 星星 流星 望远镜 太阳 月亮
星环 土星 日出 夕阳 日落 落日 晚霞 下雨 雨伞 雪地 风筝 风景 海鸥 小猫 小狗 仓鼠 兔子
水獭 萤火虫 灯塔 小船 木筏 船头 鱼竿 绳子 桅杆 渔船 岸边 钓鱼 鲸鱼 贝壳 茶叶 奶茶 咖啡 蛋糕 水果 烧烤 奶酪 火锅 清汤 鸳鸯锅
外卖 白饭 米饭 夜宵 加班 下班 周末 假期 放假 午休 休息 睡觉 运动 散步 跑步 爬山
""".split()
_TERMS = re.compile("|".join(sorted(set(_WORDS), key=lambda t: (-len(t), t))))
_DISTRACTIONS = re.compile(
    r"^(?:复制|发送|回复|删除|转发|分享|收藏|历史|消息|问问|正在思考|正在运行|已使用|文件|导出|工具栏|新对话|"
    r"最近|导航栏|工作区|显示更多|打开侧边栏|查看活动|待机|手记|状态栏|互动|自动|全部|正在输入)[。…\s]*$"
    r"|^(?:按下|请按).{0,12}(?:发送|换行)|^有帮助吗")
_BAD = re.compile(r"https?://|@|\\|[A-Za-z]:/|\d{6,}|(?:账号|姓名|手机号码|密码|身份证|地址|邮箱|密钥|口令|验证码)")
_NEGATIVE = re.compile(r"没.{0,4}(?:显示|反应|出现|内容|回复)|不(?:能|成功|显示|出来|见了)|空白|无响应|点不开|卡住")
_SELECT = re.compile(r"对比|区别|比较|挑选|哪个|还是|选哪|二选一|更好|更喜欢|两[款个种台]")
_HARDWARE = ("电脑", "笔记本", "手机", "平板", "相机", "耳机", "音箱")
_METRICS = ("续航", "拍照", "性能", "价格", "重量", "充电", "帧率", "夜景", "延迟")
_COLORS = ("深蓝色", "浅蓝色", "蓝色", "红色", "橙色", "绿色", "紫色", "黄色", "深色", "浅色", "黑色", "白色", "灰色")
_PURPOSES = ("图标", "按钮", "头像", "气泡", "背景", "字体", "文字", "海报", "插画", "窗口")


def clean_lines(text: str) -> list[str]:
    """Drop interface chrome, do not fuse text across unrelated sections."""
    return [s.strip() for s in text.splitlines() if len(s.strip()) >= 2 and not (
        _DISTRACTIONS.search(s.strip()) or _BAD.search(s) or blocked(s))]


def details(text: str) -> tuple[str, ...]:
    # Most recent sentence wins. Keep the ordering within its clause.
    tokens = []
    for line in reversed(clean_lines(text)):
        for value in _TERMS.findall(line):
            if value not in tokens:
                tokens.append(value)
    return tuple(tokens[:12])


def on_subject(line: str, terms: tuple[str, ...]) -> bool:
    """A category such as 'work' or a mood alone is not enough."""
    if not line or blocked(line) or _BAD.search(line):
        return False
    hits = [word for word in terms if word in line]
    return bool(hits) and (len(terms) < 2 or len(hits) >= 2)


def _pick(terms, group):
    return next((word for word in terms if word in group), "")


def _note(text, mood="curious", button="", answer="", pose=""):
    return Reaction(text, mood, pose, button, answer)


def options(body: str, *, host: str, private: bool, scene: str, pane: str = "",
            tone: str = "") -> list[Reaction]:
    """Specific, screen-supported alternatives for short UI and private material."""
    if not body or blocked(body):
        return []
    text = "\n".join(clean_lines(body)[-5:])
    words = details(text)
    fish = host == "deepseekharness"
    choices = []

    def add(*args):
        choices.append(_note(*args))

    def pair(first, second, *rest):
        # Share evidence, not delivery. A matter-of-fact personality prefers
        # the shorter observation even when the other host usually uses it.
        line = first if fish else second
        if tone in {"quiet", "cool"}:
            line = min((line, second if fish else first), key=len)
        add(line, *rest)

    if pane == "files":
        if "修改日期" in body:
            pair("要找刚改过的文件，我会先点「修改日期」，让最新的排到前面。",
                 "按「修改日期」倒着排，刚才动过的文件应该就藏不住了。", "curious")
        if body.count("文件夹") >= 2:
            add("文件夹排成一列了。你找东西习惯看名字，还是看修改时间？")
        return choices
    if pane == "music":
        if "随机播放" in body or "shuffle" in body.casefold():
            pair("随机播放最有趣的就是，下一首可能是好久没听的老朋友。",
                 "随机播放有个好处，偶尔能捡回一首差点忘了的歌。", "happy", "猜下一首", "我押一首你听到前奏就能认出来的。", "hum")
        if "歌词" in body:
            add("歌词和旋律，你先记住哪个？我通常先记住那段旋律。", "curious", "", "", "hum")
        return choices
    if pane == "cinema":
        if re.search(r"\b0{1,2}\s*:\s*0\d\s*/\s*\d+\s*:\s*\d{2}", body):
            add("刚放了几秒，我最喜欢猜开场这段之后会接什么镜头。", "curious")
        if "字幕" in body:
            add("看字幕有时会错过镜头里的小动作，你会倒回去看吗？")
        return choices

    if "气泡" in words:
        if "表情" in text and "文字" in words:
            pair("气泡里的文字是我说的话，表情就当我在旁边挤眉弄眼啦。",
                 "气泡里先读文字再看表情，有没有听出我的语气？", "amused", "那你说", "我想把眼前这个小细节也说出来，免得咱俩猜谜。")
        if "圆角" in words and "边框" in words:
            add("气泡边框得顺着圆角走，拐弯那几颗小毛刺最扎眼。")
        if "眨眼" in words:
            add("我眨一次眼，气泡可不能就跟着闪没了。", "amused")
        if "探头" in words:
            add("都探出脑袋了，气泡里的话当然得跟上呀。", "curious")
    if "眨眼" in words and re.search(r"眨眼.{0,8}(频|快|密|多)", text):
        add("眨眼太密，连我自己都像在给你发暗号。", "amused")
    if "手臂" in words and ("走路" in words or "摆臂" in words):
        add("走路时我会盯着手臂和脚，左脚向前的时候右手得跟上。", "curious")
    if "预览" in words and ("按钮" in words or _NEGATIVE.search(text)):
        if _NEGATIVE.search(text):
            if "按钮" in words:
                pair("点了按钮，预览区还是空的。会不会是画面没刷新呀？",
                     "预览区没变，那按钮按下去的一瞬间有变亮吗？", "curious", "一起找",
                     "我想先确认按下去的那一刻，按钮有没有变样。" if fish else
                     "要是按钮有反应，下一步我会去看预览有没有刷新。", "recheck")
            else:
                pair("预览怎么还是空的？我等着看成品呢。",
                     "预览是一直没显示，还是刚才才空掉的？", "curious", "一起找", "先看看上一次正常预览和这次差在哪儿。")
        else:
            add("我想先试试预览按钮，看看改完的样子和想的一不一样。")
    if "圆角" in words and "阴影" in words:
        pair("圆角和阴影一起调，我想看看把阴影收淡一点会怎样。",
             "把阴影暂时藏起来，圆角是不是更容易看清？")
    colors = [word for word in words if word in _COLORS]
    if colors and (scene in {"color", "design", "choose"} or "配色" in text or _SELECT.search(text)):
        colors.sort(key=lambda color: -len(color))
        if len(colors) >= 2:
            a, b = colors[:2]
            add(f"{a}和{b}放在一起，我先投{a if fish else b}一票。", "happy",
                "为什么", "第一眼就注意到它了。再缩小一点，看看文字好不好认。")
            add(f"把{a}和{b}都缩到小图标那么大，哪一个更清楚？")
        elif "配色" in text or _SELECT.search(text):
            add(f"挑配色的话，{colors[0]}这一票算我的。", "happy")
    target = _pick(words, _PURPOSES)
    feature = _pick(words, ("边距", "布局", "阴影", "锯齿", "边框", "圆角", "留白", "对齐", "字号"))
    if target and feature:
        pair(f"调{target}的{feature}时，我想把改前改后摆在一起看。",
             f"{target}的{feature}只差一点时，我会把两版叠起来切着看。", "curious", "怎么比", "两个版本来回切一下，跳得最明显的地方最容易被发现。")
        add(f"{target}的{feature}放到实际大小再看一眼？放大看容易越调越纠结。", "curious")
    device = _pick(words, _HARDWARE)
    metric = "续航" if "续航" in words and "出差" in words else _pick(words, _METRICS)
    if device and metric and (_SELECT.search(text) or scene == "compare"):
        if metric == "续航" and "出差" in words:
            gap = re.search(r"续航(?:要|能|可以)?(?:长|多|久)([一二两三四五六七八九十半]{1,2}个?小时)", text)
            detail = f"多{gap[1]}续航" if gap and not private else "续航长"
            pair(f"出差挑{device}，我偏心{detail}的那台。路上到处找插座太扫兴了。",
                 f"出差用的{device}，{detail}的那款让我更安心。能少找几次插座。", "happy",
                "价格呢", "要是差价不小，就看你一周要背几次充电器。")
        if metric == "续航":
            pair(f"对比{device}续航的话，我最想看亮度一样时谁能撑到最后。",
                 f"这几款{device}比续航，亮度和使用场景是一样的吗？")
        elif metric == "夜景" or metric == "拍照":
            pair(f"{device}拍照我想盲比夜景，看看哪张还能保住灯牌上的小字。",
                 f"挑{device}我会先放大夜景照片，看看暗处还有多少细节。")
        else:
            pair(f"挑{device}时，{metric}这一项在你心里能排第几？",
                 f"这几款{device}的{metric}差距大吗？我想知道值不值得为它纠结。")
    if scene == "success" and "测试" not in text and ("构建" in words or "编译" in words):
        step = _pick(words, ("编译", "构建"))
        add(f"{step}这关过啦。接下来跑起来会是什么样？", "proud", "击个掌", "啪！我也跟着松了口气。", "dance")
    if "测试" in text and scene in {"check", "success"}:
        label = _pick(words, ("回归测试", "单元测试")) or "测试"
        if scene == "success":
            pair(f"{label}通过啦！刚才那口气总算能松下来了。",
                 f"{label}通过了。这一行比什么装饰都好看。", "proud", "击个掌", "啪！这关过得漂亮。", "dance")
        else:
            pair(f"等{label}结果的时候，我都忍不住多瞄两眼进度。",
                 f"等{label}跑完的几秒，怎么感觉比平时长一点。", "curious", "一起等", "好。一出结果咱们再看。")
    if scene == "code":
        if re.search(r"\breturn\b", text) and re.search(r"\b(?:draw|render|canvas)\b", text.replace("_", " "), re.I):
            pair("这段绘图代码一碰到 return，我就好奇画布上到底多了哪一笔。",
                 "顺着绘图函数的 return 往回看，最后落在画布上的是哪一层？", "curious",
                "猜猜看", "我押一笔背景色，等预览揭晓。")
        elif re.search(r"\bdef\b", text) and "return" in text:
            pair("这几个函数里，我想顺着 return 看看结果最后去了哪儿。",
                 "我习惯从 return 倒着读，看看这个函数把什么交了出去。", "curious", "一起看", "先从返回值往回找，看看是哪一步把它算出来的。")
        elif re.search(r"\b(?:async|await)\b", text):
            add("读这段异步代码，我最想知道哪一步要等，哪一步能先走。")
        elif "import " in text:
            add("顺着这几行 import 找进去，是不是能摸清这段代码用了哪些工具？")
    if "时间轴" in words and "转场" in words:
        pair("时间轴上那段转场，关掉声音再看还接得自然吗？",
             "我想把时间轴放慢，看看转场前后视线会落在哪儿。", "curious")
    if "镜头" in words and ("短片" in words or "剪辑" in words):
        add("要是把最抓人的镜头挪到开头，这段短片会变成什么味道呀？")
    if "开场白" in words and re.search("简短|缩短|改短", text):
        pair("开场白想再短一点？先把第一句遮住，看第二句能不能自己开场。",
             "开场白要多短才好？我喜欢一口气就能读完的。")
    if "统计表" in words and "合计" in words:
        pair("统计表里我会先盯住合计那格，少算一行它就露馅了。",
             "这份统计表的合计范围，有没有把最后一行也算进去？")
    if "工作计划" in words and "明天" in text:
        pair("明天的工作计划里，你最想先划掉哪一项？",
             "明天的工作计划排得满吗？我想给两件事之间留点空。")
    if "原型" in words and "评审" in words:
        pair("原型拿去评审时，我想看看大家第一眼会点哪儿。",
             "评审原型的时候，我最想听听大家在哪一步犹豫了。", "curious",
            "你先试", "先别告诉我入口在哪，让我自己找一遍，找不到的地方可能就值得改。")
    if "柱状图" in words and "月份" in text:
        pair("这张柱状图里，哪两个月份的差距最大呀？",
             "把柱状图沿着月份看过去，最明显的变化出现在几月？", "curious")
    if "单元格" in words and "公式" in words:
        pair("改完单元格公式，我想挑一行手算一下，看两边能不能对上。",
             "单元格的公式往下拖时，最后一行最值得我多看一眼。")
    if "歌曲列表" in body and "随机播放" in body:
        add("这份歌单要是随机播放，我想听听第一首会蹦出什么。", "happy")
    if "望远镜" in words and ("星星" in words or "星空" in words or "土星" in words):
        star = _pick(words, ("星星", "星空", "土星"))
        pair(f"望远镜借我看一眼{star}好不好？我保证不把镜头蹭花。",
             f"望远镜里的{star}有多亮？我想挑最亮的那颗看。", "love", "一起看", "你调焦，我负责等流星。")
    if "晚霞" in words and ("落日" in words or "海边" in words or "沙滩" in words):
        add("晚霞最好看的那几分钟，低头调相机都觉得亏。", "love", "一起看", "这回先用眼睛记下来。")
    if "小草" in words and "树荫" in words:
        add("树荫底下那片小草，光想想就想躺上去打个滚。", "happy", "一起躺", "好呀，给你留最凉快的地方。")
    if "火锅" in words and not re.search(r"(?:不吃|不想吃|不要|吃不了|别吃).{0,3}火锅", text):
        pair("说到火锅我立刻有个问题，第一筷子你想涮什么？",
             "火锅咕嘟起来的时候，我会悄悄给豆腐留个位置。你呢？", "happy", "你先挑", "我先捞个吸满汤的豆腐泡。", "hungry")
    if "气泡" not in words and "表情包" in words:
        add("挑表情包的时候，是不是总到发完了才找到更贴切的那张？", "amused")
    if "夕阳" in words or "晚霞" in words:
        add("我最喜欢晚霞快退成粉色的那一小会儿。" if "晚霞" in words else "夕阳快落下去时，影子能拉得好长。", "love")
    if "咖啡" in words and "加班" in words and not re.search(r"睡不着|不困", text):
        add("加班配咖啡，听着就有点累。要不先把肩膀松一下？", "comfort")
    # Short labels in a workbench often carry a better clue than a generic
    # activity label. These pairings only fire when both facts are visible.
    if "延迟" in words and (device_in := _pick(words, ("键盘", "鼠标", "手柄", "触控"))):
        if device_in == "键盘":
            pair("键盘延迟最容易露馅的瞬间，就是手都停了，字还在往外蹦。",
                 "测键盘延迟，我想盯着最后一次按键，看字要多久才追上来。", "amused",
                "怎么试", "我想试试连着按几下再停住，看最后一个字多久才追上来。")
        else:
            add(f"试{device_in}延迟的时候，我总想做个急停，看看画面刹不刹得住。")
    if "断线" in words and "重连" in words and "蓝牙" in words and not {"耳机", "音箱"}.intersection(words):
        pair("蓝牙断线之后，能自己重连才算省心。每次翻设置真的会急。",
             "蓝牙断线后等它重连的几秒，最考验忍住不点设置的耐心。", "curious")
    if "帧率" in words and "内存" in words:
        pair("把内存和帧率两条曲线叠起来，会不会刚好一条往上，另一条往下？",
             "内存占用升高的时候，帧率也在同一刻发生变化吗？", "curious",
            "怎么看", "想挑最卡的那一秒，对一对两条线。")
    if ("深色" in words and "浅色" in words and "文字" in words and "背景" in words
            and re.search(r"浅色的?文字|深色的?背景", text)):
        pair("深色背景配浅色文字，我还想看看字号缩小以后读着累不累。",
             "浅色文字放在深色背景上，笔画最细的字还清晰吗？")
    if "合计" in words and "图表" in words and "季度" in text:
        pair("合计金额放进季度图表里，最高的那一季肯定最抢眼。",
             "看季度合计图表，我会先找变化最大的两季。")
    if "公交" in words and "地铁" in words and (_SELECT.search(text) or "比" in text):
        if "多走" in text:
            pair("公交和地铁，我投少走路的那边一票。背着包的时候尤其坚定。",
                 "要多走一段才能坐公交的话，我会选地铁，体力留给目的地。")
        else:
            add("我喜欢坐公交看窗外，赶时间的话还是想钻进地铁。")
    if "下雨" in words and ("天气预报" in text or "雨伞" in words):
        pair("一听说要下雨，我就想把伞塞到包最外面。",
             "下雨是在早上还是傍晚？这可影响出发时间。", "curious")
    if private and "爬山" in words and "出发" in words:
        pair("爬山想早点出发，你是冲着日出去的吗？",
             "爬山想早点出发的话，能赶上山间第一缕光吗？", "happy")
    if private and "咖啡" in words and ("不困" in text or "睡不着" in text):
        pair("咖啡还在加班呀，难怪睡意都被它赶跑了。",
             "加班那杯咖啡，看样子比你还舍不得下班。", "amused")
    if "露营" in words and ("帐篷" in words or "下雨" in words):
        add("露营最让我纠结的就是下雨，躺在帐篷里听雨又很舒服。" if "下雨" in words else
            "露营搭帐篷那一步，我能不能负责钻进去试试宽不宽敞？", "curious")
    if "蓝牙" in words and ("耳机" in words or "音箱" in words):
        audio = _pick(words, ("耳机", "音箱"))
        if "断线" in words or "掉线" in words or "重连" in words:
            add(f"蓝牙{audio}一断，我就担心声音突然从外放里跑出来。", "surprised")
        elif "延迟" in words:
            add(f"想试蓝牙{audio}的延迟，我会找一段拍手的视频，看看声音有没有跟上。")
    if private and "周末" in words and "爬山" in words:
        add("周末去爬山的话，你爱看山顶的风景，还是一路慢慢逛？")
    # Prefer a response to the latest concrete detail over one about an earlier line.
    latest = details(text.splitlines()[-1]) if text else ()

    def relevance(item):
        return (sum(token in item.text for token in latest), sum(token in item.text for token in words))

    return sorted(choices, key=relevance, reverse=True)


def current_passage(text: str, *, lines: int = 4) -> str:
    """Bound the active section. Older tasks in a transcript must not win by length."""
    recent = clean_lines(text)[-lines:]
    if not recent:
        return ""
    # A topic change in a workbench tends to start a brand new task.
    for i in range(len(recent) - 1, 0, -1):
        current = recent[i]
        if re.match(r"^(?:另外|接下来|换个话题|现在(?:要|去|想|只|改|换|先)|再来看看|下一项|然后再|改看|先不管|接着看看)", current):
            return "\n".join(recent[i:])
        if re.search(r"^(?:上一|之前|前面|上次|刚才).{0,12}(?:任务|调了|说的|问题|处理|做完|结束)", recent[i - 1]):
            return "\n".join(recent[i:])
        if (len(details(current)) >= 2 and re.search(r"^(?:帮我|想看看|请|我想|为什么|能不能|再试|调整)", current)
                and not set(details(current)).intersection(details(recent[i - 1]))):
            return "\n".join(recent[i:])
    return "\n".join(recent)


def topic_card(text: str) -> list[str]:
    """Project a workbench to common topics only. Do not forward raw text or code."""
    for line in reversed(clean_lines(text)):
        terms = details(line)
        if len(terms) >= 2:
            return ["、".join(terms[:4])]
    return []


def focus_pair(lines: list[str]) -> tuple[str, ...]:
    """Keep evidence in the same sentence, never join unrelated tasks across a scroll."""
    for line in reversed(lines):
        terms = details(line)
        if len(terms) >= 2:
            return terms[:2]
    return ()


def supported(reply: Reaction | None, lines: list[str], *, projected: bool) -> bool:
    """Reject cheerful fillers and incidental references that ignore the subject."""
    if not reply or reply.emote_only or not reply.text.strip() or blocked(reply.text):
        return False
    if re.search(r"([\u3400-\u9fff]{2,5})(?:没(?:有)?|不(?:是)?|但没有)\1", reply.text):
        return False
    if not lines:
        # A visual response has already passed the local reader's visual checks.
        return not projected
    evidence = "\n".join(lines)
    terms = details(evidence)
    if projected:
        return len(terms) >= 2 and on_subject(reply.text, terms) and not re.search(
            r"[\dA-Za-z@“”「」『』]|叫什么|发给|告诉|同事|消息里|你说|他说|她说", reply.text)
    # Do not move a visible quantity onto a different object. This matters
    # even if both nouns are genuine and the line sounds fluent.
    for quantifier, noun in re.findall(r"([群串排双批堆])([\u3400-\u9fff]{2})", reply.text):
        if noun in evidence and quantifier + noun not in evidence:
            return False
    if on_subject(reply.text, terms):
        return True
    # Vocabulary is deliberately open-ended for public prose. A new noun or
    # idiom, together with a second detail in the same excerpt, is valid too.
    return any(_overlap(source, reply.text) for source in lines)


def _overlap(source: str, reply: str) -> bool:
    pieces = set()
    i = 0
    while i + 1 < len(source):
        token = source[i:i+2]
        if (token in reply and re.fullmatch(r"[\u3400-\u9fff]{2}", token)
                and not re.search(r"[你我的和这那了着上也是有中里个在吗呢]", token)
                and token not in {"当前", "正在", "最近", "可以", "为什么", "今天", "看到", "刚才"}):
            pieces.add(token)
            i += 2
        else:
            i += 1
    return len(pieces) >= 2 or (len(pieces) == 1 and len(details(source)) < 2)
