"""Shared capture geometry for game recognition and input coordinates."""
from __future__ import annotations

from navigation.models import NavigationError


class GameFrameSizeError(NavigationError):
    pass


ALLOWED_FRAME_SIZES: set[tuple[int, int]] = {(1280, 720)}


def require_game_frame(frame):
    if frame is None or frame.size == 0:
        raise NavigationError("未获取到游戏画面。")
    height, width = frame.shape[:2]
    if (width, height) not in ALLOWED_FRAME_SIZES:
        ratio_hint = "（检测到 16:10 屏幕/窗口）" if width == 1152 and height == 720 else ""
        raise GameFrameSizeError(
            f"当前游戏截图为 {width}×{height}{ratio_hint}，识别与点击需要 1280×720 基准画面。"
            "请在游戏设置中切换为 16:9 窗口分辨率（推荐 1920×1080 或 1280×720），"
            "不要最大化拉伸为 16:10，确认窗口保持 16:9 后重新运行。")
