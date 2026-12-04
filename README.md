<div align="center">

<img src="resource/icon.svg" alt="MaaPetit" width="220" height="220" />

# MaaPetit

🌿 一款《星布谷地》（Petit Planet）桌面自动化小助手 ✨

[![版本](https://img.shields.io/github/v/release/architect9331/MaaPetit?include_prereleases&label=release&color=2f7d57)](https://github.com/architect9331/MaaPetit/releases)
[![Stars](https://img.shields.io/github/stars/architect9331/MaaPetit?color=c88a24)](https://github.com/architect9331/MaaPetit/stargazers)
[![平台](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-237483)](https://github.com/architect9331/MaaPetit/releases)
[![许可](https://img.shields.io/badge/license-AGPL--3.0--only-54665e)](LICENSE)

面向《星布谷地》PC 端的轻量化自动化与常驻辅助工具，覆盖常驻自动对话、日常一条龙打卡、定点自动钓鱼与游戏日进度看板。

Powered by [MaaFramework](https://github.com/MaaXYZ/MaaFramework) & [MXU](https://github.com/MistEO/MXU)

[下载最新版](https://github.com/architect9331/MaaPetit/releases) · [用户手册](docs/manual.md) · [更新日志](CHANGELOG.md) · [开发构建](BUILDING.md)

</div>

## 下载与快速开始

1. 前往 [Releases](https://github.com/architect9331/MaaPetit/releases) 下载最新的 **Windows x64 运行包**（`MaaPetit-v*-win-x86_64.zip`）。
2. 完整解压到非系统受保护目录，双击 `MaaPetit.exe` 启动（若游戏以管理员权限运行，请同样以管理员身份运行 `MaaPetit.exe`）。
3. 建议将《星布谷地》设为 **16:9 窗口模式**（如 `1920×1080` 或 `1280×720`），工具会自动连接窗口并归一化到 `1280×720` 坐标。
4. 在首页右侧「星布谷地 · 今日概览」卡片中开启 **常驻自动对话**，或按需勾选日常任务后点击开始。

## 功能一览

- 💬 **常驻自动对话**：
  - 首页一键开启常驻辅助，日常任务或自动钓鱼运行时自动让出窗口，结束后自动恢复；
  - 自动识别《星布谷地》米白对话气泡与右上角水印、底部水滴推进图标与浅色「获得物品」提示，支持打字显现中按 `F` 加速、底部三圆点 `○ ○ ○` 自动等待；
  - 自动识别右侧 1–6 个对话选项胶囊，优先点击金色任务完成选项，并可在 **设置 → 游戏键位与对话辅助** 中切换「自动选第一项 / 仅自动选唯一选项 / 遇到选项暂停」及推进键（`F` / `Space` / 鼠标左键）；
  - 内置水滴推进冷却与对白文字指纹防重触发机制，避免对话结束瞬间误按 `[F]` 再次与 NPC 交谈。
- ⌨️ **独立快捷键与鼠标侧键支持**：
  - 支持在 **设置 → 快捷键** 自定义任务启停与 **开关自动对话** 快捷键（默认 `F9`），兼容键盘组合键及 **鼠标侧键 1 / 侧键 2 / 鼠标中键**，开启「全局快捷键」后在游戏内随时一键暂停或恢复。
- 📊 **今日概览与刷价看板**：
  - 按游戏 **06:00 日切**追踪当日各日常模块完成状态，实时显示距下次 06:00 日切与 **格连菜市 12:00 / 20:00 刷价**倒计时。
- 📅 **日常一条龙与定点钓鱼**：
  - 涵盖 T0 纯 UI 打卡（月卡、活动签到、免费券、小街角、飞件箱、络米足迹）、T1 生产采集模块，以及首页「当前位置自动钓鱼」一键入口。
- 🎨 **专属视觉与主题色板**：
  - 暖米白 / 星夜松青双昼夜模式，内置「星野苔绿」「星屿海蓝」「络米星金」「飞件暖橙」「星夜靛蓝」「谷地石青」6 套《星布谷地》专属主题强调色。

> **说明**：目前项目处于 `v0.1.0` 早期公测适配阶段，常驻自动对话与桌面客户端已实机验证，部分日常子模块的 UI 坐标与模板仍在随游戏版本持续校准中，欢迎在 Issues 中反馈实机截图与建议。

## 文档与开发

- [用户手册](docs/manual.md) — 安装、窗口设置、日常与常驻辅助使用说明
- [架构说明](docs/architecture.md) — MaaFramework Pipeline、Python Agent 与 Tauri 桌面端架构
- [开发与构建](BUILDING.md) — 本地源码校验（`python scripts/release.py check`）与打包流程
- [更新日志](CHANGELOG.md) — 各版本变更记录

## 致谢与开源许可

- 感谢 [MaaFramework](https://github.com/MaaXYZ/MaaFramework) 提供底层图像识别与自动化执行框架。
- 感谢 [MXU](https://github.com/MistEO/MXU) 提供跨平台 Tauri 桌面端基础架构。
- 本项目采用多重开源许可，详见 [LICENSE](LICENSE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
