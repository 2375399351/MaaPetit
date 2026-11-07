# MaaPetit

**《星布谷地》（Petit Planet）自动化小助手** — 基于 [MaaFramework](https://github.com/MaaXYZ/MaaFramework) 与 MXU 桌面端构建。

## 特性

- **标准 MaaFramework 架构**：采用 `interface.json`（v2）+ Pipeline + Python Agent + Tauri (React + Rust) 桌面客户端架构。
- **1280×720 归一化视觉与控制**：基于 Win32 `FramePool` 截图与 `Seize` 键鼠控制，支持 16:9 窗口或无边框全屏。
- **开箱即用的构建与发布流水线**：内置完整的本地构建脚本、资源锁校验与 GitHub Actions 自动打包工作流。

## 快速开始

- 开发与构建说明请参考 [BUILDING.md](BUILDING.md)
- 使用手册请参考 [docs/manual.md](docs/manual.md)
- 架构说明请参考 [docs/architecture.md](docs/architecture.md)

## 开源许可

本项目采用多重开源许可（详见 [LICENSE](LICENSE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）。
