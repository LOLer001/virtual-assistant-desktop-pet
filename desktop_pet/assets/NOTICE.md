# 桌宠素材

## 大肥鱼

蓝色大肥鱼桌宠 V2.0.4 的透明图集及原生动作由 YunYueSama 创作。本项目使用 [`codex-deepseek-pet` 的 `f39d905`](https://github.com/YunYueSama/codex-deepseek-pet/tree/f39d905e356e21362c0584cde59271c67fb40baa)，按原 `manifest.v4.json` 的时长和顺序播放原生动作。桌面移动参考了该项目的 `packages/core/walk.cjs`。

本插件的[散步图集](dafeiyu/walk-cycle.webp)和[小跑图集](dafeiyu/run-cycle.webp)分别包含八个透明帧。散步沿用最初载入桌面的 [`3ad01b3` 原始图集](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/3ad01b3f4de28e3230fc1a0da3cbab10bc1a44b7/desktop_pet/assets/dafeiyu/walk-cycle.webp)。内侧摆臂取自 [`4cbdfb8` 版散步图集](https://github.com/LOLer001/virtual-assistant-desktop-pet/blob/4cbdfb831f01dd2108f0894b9c3cc5d5f206e776/desktop_pet/assets/dafeiyu/walk-cycle.webp)，按现行躯干的位置合成。沿用旧版袖口从裙边露出再收回的八帧次序，内侧袖子从衣领下偏后的肩点顺直连到原袖口。外侧摆臂错开四帧，走路时两臂一前一后交替摆动。露出裙边的内侧手掌沿原袖口略放大，外缘收成自然圆弧，上臂与袖口保留原帧。每帧按原来的 110 毫秒播放，身体保持原图高度。小跑时前臂屈肘，后摆的手收在腰旁。向左播放时镜像。动作参考 [Ruberboy 的 Q 版女孩步行循环](https://opengameart.org/content/chibi-girlanimated)、[Spring Spring 的手绘 Q 版图集](https://opengameart.org/content/hand-drawn-chibi-walking-bases)、[noxsucco 的侧面走路循环](https://opengameart.org/content/girl-walking-side)、[NAO 的 Q 版走路教程](https://ameblo.jp/rio-sweets/entry-12062519039.html)、[Meshy 的 Q 版漫步姿势](https://www.meshy.ai/zh/pose-reference/chibi/chibi-casual-walk)和[人走路时的摆臂实验](https://pmc.ncbi.nlm.nih.gov/articles/PMC2817299/)。

[步态标定](dafeiyu/gait.json)沿用上述帧图姿势，按触地、下沉、经过和蹬离校准帧时长、脚底高度与桌面位移。小跑增加腾空和落地的高度差，走跑都在落地承重时结束。[Richard Williams 的步态参考](https://animation.monmouth.edu/instruct/animation/walk-cycle/)、[Jason Martinsen 的跑步演示](https://www.animationmentor.com/blog/animating-dynamic-run-cycles/)

作者 YunYueSama，仓库 <https://github.com/YunYueSama/codex-deepseek-pet>。新增贡献遵循随附的[大肥鱼项目署名许可 1.0](dafeiyu/LICENSE.txt)及[上游素材使用说明](https://github.com/YunYueSama/codex-deepseek-pet/blob/f39d905e356e21362c0584cde59271c67fb40baa/ASSET_LICENSE.md)。鲸鱼娘角色原型为上善无形，蓝白女仆设计为 ZipZipPipe。相关角色设计按作者声明作非商业使用和同协议共享。 [ZipZipPipe 的角色视频](https://www.bilibili.com/video/BV1tE9XBbErS/)、[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)

## 白龙娘

白龙娘帧图使用 GPT Pet contributors 提供的 *GPT娘 · Codex/ChatGPT 宠物*，取自 [`weit0529/gpt-pet` 的 `125c3da`](https://github.com/weit0529/gpt-pet/tree/125c3da9a5dc040518e791fc3d75282aa993755f)。本项目保留原图集及素材的 [MIT 许可](bailong/LICENSE.txt)。该图集的角色设定参考 B 站 ZipZipPipe 与这个刀子真甜。播放时使用原图集的双向移动帧，桌面散步和小跑分别使用不同位移速度及帧时长。 [作者的动作展示](https://github.com/weit0529/gpt-pet#效果展示)

## 表情图

两只助手的 QQ 表情图各有 12 类，每类两张。表情图从各自图集抽透明帧，加上情绪装饰和短句后输出为 192 × 192 PNG。所用图集和署名见上方。[表情图抽帧方式参考](https://github.com/CactusIsland/dafeiyu)

桌面气泡还会轮换播放六个来自大肥鱼和 GPT 娘表情套组的原版 GIF，原文件保留不改，由可以叫我云大人（雾雪）创作。大肥鱼造型参考 ZipZipPipe、上善无形，GPT 娘造型参考 ZipZipPipe。这六个 GIF 按原包说明在保留原作者链接、网站的条件下作非商业分享。 [作者的 B 站主页](https://space.bilibili.com/103739) · [作者网站 kiriyuki.com](https://kiriyuki.com) · [B 站发布视频](https://www.bilibili.com/video/BV13xnt6QE6s/) · [上游表情授权说明](https://github.com/Loping151/dsh-nekowhale-stickers/blob/main/LICENSE-ASSETS)

| 文件 | 原作 |
| --- | --- |
| fish-stamp.gif | 大肥鱼 / 12N01 猫刻章 |
| fish-surprised.gif | 大肥鱼 / 13N07 猫儿这个惊讶 |
| fish-bashful.gif | 大肥鱼 / 12N11 害羞 |
| duo-heart.gif | 大肥鱼和 GPT 娘 / TT02 比心 |
| duo-sparklers.gif | 大肥鱼和 GPT 娘 / TT06 仙女棒 |
| duo-doubt.gif | 大肥鱼和 GPT 娘 / TT12 好人 |
