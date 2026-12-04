<div align="center">

<img src="resource/icon.png" alt="MaaPetit" width="200" height="200" />

# MaaPetit

✨ 一款《星布谷地》（Petit Planet）游戏小助手 ✨

[![版本](https://img.shields.io/github/v/release/architect9331/MaaPetit?include_prereleases&label=release&color=2f7d57)](https://github.com/architect9331/MaaPetit/releases)
[![Stars](https://img.shields.io/github/stars/architect9331/MaaPetit?color=d6a24a)](https://github.com/architect9331/MaaPetit/stargazers)
[![下载量](https://img.shields.io/github/downloads/architect9331/MaaPetit/total?color=4a9f76)](https://github.com/architect9331/MaaPetit/releases)
[![平台](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-237483)](https://github.com/architect9331/MaaPetit/releases)
[![QQ群](https://img.shields.io/badge/QQ群-1131051992-4c8bf5)](#交流与反馈)
[![许可](https://img.shields.io/badge/license-AGPL--3.0--only-54665e)](LICENSE)

基于图像识别与 MaaFramework 构建，覆盖《星布谷地》日常领奖、3D 自动寻路、海岸巡逻与定点自动钓鱼、常驻探索辅助与兑换码兑换。

Powered by [MaaFramework](https://github.com/MaaXYZ/MaaFramework) & [MXU](https://github.com/MistEO/MXU)

[下载最新版](https://github.com/architect9331/MaaPetit/releases) · [更新日志](CHANGELOG.md) · [构建指南](BUILDING.md)

</div>

## 下载与安装

前往 [Releases](https://github.com/architect9331/MaaPetit/releases) 下载 **Windows x64 运行包**（`MaaPetit-v*-win-x86_64.zip`），完整解压后启动 `MaaPetit.exe`。

- 若游戏以管理员权限运行，请同样以管理员权限启动客户端。
- 推荐将《星布谷地》设为 16:9 窗口模式（`1920×1080` 或 `1280×720`）。

## 功能一览

- 📅 **日常与福利**：覆盖飞件箱、活动中心签到与领奖、络米足迹、万象收藏、星空街市每日交游以及批量兑换码兑换；支持游戏自动启停、按需勾选组合运行，纯界面领奖任务支持后台运行。
- 🗺️ **3D 自动寻路**：结合地图追踪信标自动转向、冲刺、翻越低矮障碍并绕上栈桥台阶，可从本星一键自动寻路找艾莎莎尼传送至星空街市，或自动寻找任意指定友邻。
- 🎣 **自动钓鱼（海岸巡逻 & 定点）**：
  - **海岸巡逻自动钓鱼**：压低至最俯视视角沿海岸深水分界线往返巡逻，多视角确认鱼影、预瞄游动目标并待落点由虚线变实线时命中抛竿，鱼游走提前收竿、遇栈桥或礁石尽头自动掉头续跑。
  - **定点自动钓鱼**：支持抛竿自动瞄准鱼影防抛偏、咬钩识别、单轮鱼线锁定与红线点按防断线（支持后台无干扰收线）、新图鉴气泡自动推进、零饥饿自动吃食物与本轮渔获名称统计。
- 🧭 **常驻辅助**：收拢为「统一总开关 + 二级配置菜单」（默认 `F9` 一键启停，支持自定义快捷键与鼠标侧键），内置**自动对话、自动拾取（支持雪球屏蔽与黑白名单）、自动提竿、自动吃食物、自动跳跃、自动赶海、自动捕虫**七项随身辅助。
- ⏱️ **状态看板与更新**：实时显示 06:00 日切与格连菜市 12:00 / 20:00 刷价倒计时，提供 8 套多色系主题，支持 Mirror酱 与 GitHub 在线增量更新。

## 参与开发

欢迎提交代码、分享实机截图与使用反馈。开发环境与打包流程见 [构建指南](BUILDING.md)。

## 交流与反馈

**QQ 交流群：1131051992**

使用问题、功能建议，欢迎在群里交流，也可以提交 [Issue](https://github.com/architect9331/MaaPetit/issues)。

如果 MaaPetit 帮你省下了时间，欢迎点个 [⭐ Star](https://github.com/architect9331/MaaPetit) 支持我们！

## 致谢

- [MaaFramework](https://github.com/MaaXYZ/MaaFramework)：自动化框架。
- [MXU](https://github.com/MistEO/MXU)：桌面客户端基础。
- [XXB](https://github.com/mywen35-beep/XXB)：钓鱼咬钩图标与红线张力检测思路参考。
- [MaaCommonAssets](https://github.com/MaaXYZ/MaaCommonAssets) / [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)：OCR 模型。

## Star History

<a href="https://www.star-history.com/#architect9331/MaaPetit&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=architect9331/MaaPetit&type=Date&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=architect9331/MaaPetit&type=Date" />
   <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=architect9331/MaaPetit&type=Date" />
 </picture>
</a>

## 开源许可

本项目代码采用 **[AGPL-3.0-only](LICENSE)**。第三方组件及素材的许可与来源见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 和 [licenses/](licenses/)。
