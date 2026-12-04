<div align="center">

<img src="resource/icon.png" alt="MaaPetit" width="160" height="160" />

# MaaPetit

《星布谷地》（Petit Planet）自动化小助手

[![版本](https://img.shields.io/github/v/release/architect9331/MaaPetit?include_prereleases&label=release&color=2f7d57)](https://github.com/architect9331/MaaPetit/releases)
[![平台](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-237483)](https://github.com/architect9331/MaaPetit/releases)
[![许可](https://img.shields.io/badge/license-AGPL--3.0--only-54665e)](LICENSE)

Powered by [MaaFramework](https://github.com/MaaXYZ/MaaFramework) & [MXU](https://github.com/MistEO/MXU)

[下载最新版](https://github.com/architect9331/MaaPetit/releases) · [更新日志](CHANGELOG.md) · [开发构建](BUILDING.md)

</div>

## 当前功能

- **常驻自动对话**
  - 自动加速对白显字、识别推进图标与获得物品提示、跳过三圆点等待、自动点击右侧对话选项（支持 1–6 个选项，优先点击金色任务选项）。
  - 支持自定义推进键（默认 `F`）、选项策略（自动选第一项 / 仅自动选唯一选项 / 遇选项暂停），以及独立全局快捷键开关（默认 `F9`，支持绑定鼠标侧键 1 / 侧键 2 / 中键）。
- **定点自动钓鱼**
  - 作为独立任务加入左侧任务列表，支持自动按住左键抛竿（也支持手动抛竿后直接接管）、多尺度识别咬钩图标、长按收线并在鱼线变红时自动松手防断线，完成后自动关闭新图鉴气泡并继续下一竿。
- **关闭游戏**
  - 独立任务「关闭游戏」，可放在任务列表末尾，钓鱼完成后自动关闭已连接的《星布谷地》窗口（优先正常关闭，超时自动结束进程）。

## 快速开始

1. 前往 [Releases](https://github.com/architect9331/MaaPetit/releases) 下载 `MaaPetit-v*-win-x86_64.zip`，完整解压后运行 `MaaPetit.exe`（若游戏以管理员权限启动，请同样以管理员权限运行）。
2. 将《星布谷地》设为 16:9 窗口模式（推荐 `1920×1080` 或 `1280×720`）。
3. 在客户端首页开启「常驻自动对话」，或在 **设置 → 快捷键** 绑定鼠标侧键并开启「全局快捷键」即可在游戏内随时开关。

## 开源许可

本项目采用多重开源许可，详见 [LICENSE](LICENSE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
