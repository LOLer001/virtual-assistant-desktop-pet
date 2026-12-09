# 桌宠素材

## 大肥鱼

蓝色大肥鱼桌宠 V2.0.4 的透明图集及原生动作由 YunYueSama 创作。本项目使用 [`codex-deepseek-pet` 的 `f39d905`](https://github.com/YunYueSama/codex-deepseek-pet/tree/f39d905e356e21362c0584cde59271c67fb40baa)，按原 `manifest.v4.json` 的时长和顺序播放原生动作。桌面移动参考了该项目的 `packages/core/walk.cjs`。

本插件的[散步图集](dafeiyu/walk-cycle.webp)和[小跑图集](dafeiyu/run-cycle.webp)分别包含八个透明帧。使用 ImageGen 按原角色比例修订。提示词要求保留侧脸和服装，画出左右臂反向摆动、近侧手臂向前屈肘、散步时落地换脚和小跑时的腾空帧。向左播放时镜像。[Preston Blair 的走跑动作参考](https://eclass.aegean.gr/modules/document/file.php/511154/Animation%20Books/Animation%20by%20Preston%20Blair.pdf#page=27)

[步态标定](dafeiyu/gait.json)沿用上述帧图姿势，按触地、下沉、经过和蹬离校准帧时长、脚底高度与桌面位移。小跑增加腾空和落地的高度差，走跑都在落地承重时结束。[Richard Williams 的步态参考](https://animation.monmouth.edu/instruct/animation/walk-cycle/)、[Jason Martinsen 的跑步演示](https://www.animationmentor.com/blog/animating-dynamic-run-cycles/)

作者 YunYueSama，仓库 <https://github.com/YunYueSama/codex-deepseek-pet>。新增贡献遵循随附的[大肥鱼项目署名许可 1.0](dafeiyu/LICENSE.txt)及[上游素材使用说明](https://github.com/YunYueSama/codex-deepseek-pet/blob/f39d905e356e21362c0584cde59271c67fb40baa/ASSET_LICENSE.md)。鲸鱼娘角色原型为上善无形，蓝白女仆设计为 ZipZipPipe。相关角色设计按作者声明作非商业使用和同协议共享。 [ZipZipPipe 的角色视频](https://www.bilibili.com/video/BV1tE9XBbErS/)、[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)

## 白龙娘

白龙娘帧图使用 GPT Pet contributors 提供的 *GPT娘 · Codex/ChatGPT 宠物*，取自 [`weit0529/gpt-pet` 的 `125c3da`](https://github.com/weit0529/gpt-pet/tree/125c3da9a5dc040518e791fc3d75282aa993755f)。本项目保留原图集及素材的 [MIT 许可](bailong/LICENSE.txt)。该图集的角色设定参考 B 站 ZipZipPipe 与这个刀子真甜。播放时使用原图集的双向移动帧，桌面散步和小跑分别使用不同位移速度及帧时长。 [作者的动作展示](https://github.com/weit0529/gpt-pet#效果展示)

## 表情图

两只助手的开心、好奇、害羞、难过、得意和困倦表情图，均从各自图集抽取一张透明帧，裁切后居中放入 192 × 192 画布。所用图集和署名见上方。[表情图抽帧方式参考](https://github.com/CactusIsland/dafeiyu)
