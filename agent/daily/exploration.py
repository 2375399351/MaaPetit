"""Resident assist loop for 《星布谷地》(Petit Planet), starting with auto-dialogue.

Design follows MaaNikki's resident exploration architecture:
- Uses `ForegroundSession.coalesce_stop_queries()` and `background_observation()` so
  switching away from the game never triggers focus-loss popups or steals focus.
- Runs on a lightweight `PeriodicSchedule` (0.28s foreground / 0.55s background).
- Detects 《星布谷地》's exact dialogue bubble (warm cream interior + text +
  top-right `”` watermark), pauses immediately whenever right-side charcoal
  dialogue choice pills or the bottom 3-dot waiting indicator (`○ ○ ○`) are
  present, and advances both:
  1. Ready lines (bouncing cream/gold teardrop), and
  2. Typing-in-progress lines (no bottom indicator yet) to speed up text reveal.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import time as wall_time

import cv2
import numpy as np

from client_config import node_action_params
from daily.runtime import RESOURCE, Runtime
from game_view import GameFrameSizeError, require_game_frame
from navigation.controller import ForegroundInput
from navigation.models import GameWindowClosed
from scheduling import PeriodicSchedule
from task_control import TaskStopped, active_session


# Normalized 1280x720 ROIs calibrated from launch-day 《星布谷地》 screenshots.
# Dialogue bubble interior: warm cream rounded box.
BUBBLE_INTERIOR_ROI = (360, 535, 560, 145)
# Subtle quotation mark watermark on the top-right shoulder of the dialogue bubble.
QUOTE_ROI = (890, 512, 52, 42)
# Right-side column where dialogue choice capsules appear (supports 1-6+ stacked options).
CHOICE_ROI = (820, 60, 420, 430)
# Bouncing teardrop indicator (cream hollow peak at y=690..705, golden dip at y=696..711).
ARROW_ROI = (615, 682, 50, 36)
# Closing-line 3 golden dots indicator (centered at x=618..664, y=669..685).
DOTS_ROI = (605, 662, 70, 33)

MIN_BUBBLE_CREAM_RATIO = 0.62
MIN_BUBBLE_TEXT_RATIO = 0.003

QUOTE_SQ_THRESHOLD = 0.95
QUOTE_CC_THRESHOLD = 0.88
ARROW_SQ_THRESHOLD = 0.91
ARROW_CC_THRESHOLD = 0.72
DOTS_SQ_THRESHOLD = 0.91
DOTS_CC_THRESHOLD = 0.75


@dataclass(frozen=True)
class DialogueHit:
    kind: str  # "choice" | "teardrop" | "typing"
    template: str
    sq_score: float
    cc_score: float
    box: tuple[int, int, int, int] | None = None
    choice_count: int = 0


class DialogueDetector:
    """Fast (~1ms) background-invariant detector for 《星布谷地》 dialogue states."""

    def __init__(self, image_root: Path = RESOURCE / "image" / "dialogue"):
        self._image_root = image_root
        self._quote_template: tuple[str, np.ndarray, np.ndarray] | None = None
        self._arrow_templates: list[tuple[str, np.ndarray, np.ndarray]] = []
        self._dots_templates: list[tuple[str, np.ndarray, np.ndarray]] = []
        self._load_templates()

    def _load_one(self, filename: str) -> tuple[str, np.ndarray, np.ndarray] | None:
        path = self._image_root / filename
        if not path.is_file():
            return None
        raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        if raw is None or raw.ndim != 3:
            return None
        if raw.shape[2] == 4:
            bgr = np.ascontiguousarray(raw[:, :, :3])
            alpha = np.ascontiguousarray(raw[:, :, 3])
        else:
            bgr = np.ascontiguousarray(raw[:, :, :3])
            alpha = np.full(bgr.shape[:2], 255, dtype=np.uint8)
        return (filename, bgr, alpha)

    def _load_templates(self) -> None:
        self._quote_template = self._load_one("bubble_quote.png")
        for name in ("continue_cream.png", "continue_gold.png"):
            item = self._load_one(name)
            if item is not None:
                self._arrow_templates.append(item)
        item = self._load_one("continue_dots.png")
        if item is not None:
            self._dots_templates.append(item)

    @property
    def ready(self) -> bool:
        return bool(self._quote_template or self._arrow_templates or self._dots_templates)

    @staticmethod
    def _match_masked(crop: np.ndarray, bgr: np.ndarray, alpha: np.ndarray) -> tuple[float, float]:
        if crop.shape[0] < bgr.shape[0] or crop.shape[1] < bgr.shape[1]:
            return (0.0, 0.0)
        sq_res = cv2.matchTemplate(crop, bgr, cv2.TM_SQDIFF_NORMED, mask=alpha)
        sq_score = 1.0 - float(cv2.minMaxLoc(sq_res)[0])
        cc_res = cv2.matchTemplate(crop, bgr, cv2.TM_CCOEFF_NORMED, mask=alpha)
        cc_res = np.nan_to_num(cc_res, nan=0.0, posinf=0.0, neginf=0.0)
        cc_score = float(cv2.minMaxLoc(cc_res)[1])
        return (sq_score, cc_score)

    def _match_bubble_quote(self, frame: np.ndarray) -> tuple[float, float] | None:
        if self._quote_template is None:
            return None
        qx, qy, qw, qh = QUOTE_ROI
        crop = frame[qy : qy + qh, qx : qx + qw]
        _, bgr, alpha = self._quote_template
        sq, cc = self._match_masked(crop, bgr, alpha)
        if sq >= QUOTE_SQ_THRESHOLD and cc >= QUOTE_CC_THRESHOLD:
            return (sq, cc)
        return None

    @staticmethod
    def _has_cream_bubble_body(frame: np.ndarray) -> bool:
        x, y, w, h = BUBBLE_INTERIOR_ROI
        box = frame[y : y + h, x : x + w]
        b = box[:, :, 0].astype(np.int16)
        g = box[:, :, 1].astype(np.int16)
        r = box[:, :, 2].astype(np.int16)
        # Warm cream background (median BGR ~ [212, 234, 236]).
        cream = (
            (b >= 190) & (b <= 238)
            & (g >= 215) & (g <= 252)
            & (r >= 220) & (r <= 254)
            & (r >= b + 10)
        )
        if float(cream.mean()) < MIN_BUBBLE_CREAM_RATIO:
            return False
        # Accept any colored narration/dialogue text (dark brown, warm light brown,
        # green, cyan, gold) by measuring non-cream ink pixels inside the bubble.
        ink = np.maximum(np.maximum(np.abs(b - 212), np.abs(g - 234)), np.abs(r - 236)) > 35
        return float(ink.mean()) >= MIN_BUBBLE_TEXT_RATIO

    @staticmethod
    def _find_choice_pills(frame: np.ndarray) -> list[tuple[int, int, int, int]]:
        """Detect right-side dialogue choice capsules (golden quest pills & charcoal normal pills).

        Golden quest pills (solid BGR ~ [106, 211, 244] with dark text) are prioritized
        ahead of charcoal normal pills (solid BGR ~ [42, 46, 53] with white text).
        """
        cx, cy, cw, ch = CHOICE_ROI
        roi = frame[cy : cy + ch, cx : cx + cw]
        b = roi[:, :, 0].astype(np.int16)
        g = roi[:, :, 1].astype(np.int16)
        r = roi[:, :, 2].astype(np.int16)
        found: list[tuple[int, int, int, int, int]] = []

        # 1. Golden quest / task completion pills (e.g. "家具做好了！", "关于友邻服饰。").
        # Tight tolerance (±4 around flat UI fill [106, 211, 244]) keeps the capsule cleanly
        # separated from shaded yellow 3D scenery (like cottage doors) behind it.
        gold = (np.abs(b - 106) <= 4) & (np.abs(g - 211) <= 4) & (np.abs(r - 244) <= 4)
        count, _, stats, _ = cv2.connectedComponentsWithStats(gold.astype(np.uint8))
        for i in range(1, count):
            x, y, w, h, area = stats[i]
            if w >= 85 and 30 <= h <= 96 and area / float(w * h) >= 0.50:
                patch = roi[y : y + h, x : x + w]
                dark = (patch[:, :, 0] < 120) & (patch[:, :, 1] < 120) & (patch[:, :, 2] < 130)
                if float(dark.mean()) >= 0.015:
                    found.append((0, int(x + cx), int(y + cy), int(w), int(h)))

        # 2. Standard charcoal choice pills (1-line and 2-line).
        charcoal = (np.abs(b - 42) <= 14) & (np.abs(g - 46) <= 14) & (np.abs(r - 53) <= 14)
        count, _, stats, _ = cv2.connectedComponentsWithStats(charcoal.astype(np.uint8))
        for i in range(1, count):
            x, y, w, h, area = stats[i]
            if w >= 85 and 30 <= h <= 96 and area / float(w * h) >= 0.50:
                patch = roi[y : y + h, x : x + w]
                white = (patch[:, :, 0] > 190) & (patch[:, :, 1] > 190) & (patch[:, :, 2] > 190)
                if float(white.mean()) >= 0.015:
                    found.append((1, int(x + cx), int(y + cy), int(w), int(h)))

        found.sort(key=lambda item: (item[0], item[2]))
        return [(x, y, w, h) for _, x, y, w, h in found]

    def _has_waiting_dots(self, frame: np.ndarray) -> bool:
        """Detect the 3-dot waiting wave (`○ ○ ○`) that cannot be sped up with F.

        Uses both animation-invariant blob geometry (3 aligned dots inside the
        blank bottom-center strip of the bubble) and the `continue_dots.png` template.
        """
        crop = frame[666:688, 610:672]
        b = crop[:, :, 0].astype(np.int16)
        g = crop[:, :, 1].astype(np.int16)
        r = crop[:, :, 2].astype(np.int16)
        diff = np.maximum(np.maximum(np.abs(b - 212), np.abs(g - 234)), np.abs(r - 236))
        count, _, stats, _ = cv2.connectedComponentsWithStats((diff > 25).astype(np.uint8))
        dots = [
            (stats[i][0], stats[i][1], stats[i][2], stats[i][3])
            for i in range(1, count)
            if 8 <= stats[i][2] <= 18 and 8 <= stats[i][3] <= 18 and stats[i][4] >= 50
        ]
        if len(dots) >= 3:
            ys = [d[1] for d in dots]
            if max(ys) - min(ys) <= 4:
                return True

        dx, dy, dw, dh = DOTS_ROI
        dots_crop = frame[dy : dy + dh, dx : dx + dw]
        for _, bgr, alpha in self._dots_templates:
            sq, cc = self._match_masked(dots_crop, bgr, alpha)
            if sq >= DOTS_SQ_THRESHOLD and cc >= DOTS_CC_THRESHOLD:
                return True
        return False

    def detect(self, frame: np.ndarray | None) -> DialogueHit | None:
        if frame is None or frame.ndim != 3 or frame.shape[0] < 720 or frame.shape[1] < 1280:
            return None
        if not self._has_cream_bubble_body(frame):
            return None
        quote_scores = self._match_bubble_quote(frame)
        if self._quote_template is not None and quote_scores is None:
            return None
        # Return choice pills first so Exploration can click or pause per user setting.
        pills = self._find_choice_pills(frame)
        if pills:
            return DialogueHit(
                "choice",
                f"choice_{len(pills)}",
                1.0,
                1.0,
                box=pills[0],
                choice_count=len(pills),
            )
        # Pause cleanly on the 3-dot waiting indicator (`○ ○ ○`).
        if self._has_waiting_dots(frame):
            return None

        ax, ay, aw, ah = ARROW_ROI
        arrow_crop = frame[ay : ay + ah, ax : ax + aw]
        best_arrow: DialogueHit | None = None
        for name, bgr, alpha in self._arrow_templates:
            sq, cc = self._match_masked(arrow_crop, bgr, alpha)
            if sq >= ARROW_SQ_THRESHOLD and cc >= ARROW_CC_THRESHOLD:
                hit = DialogueHit("teardrop", name, sq, cc)
                if best_arrow is None or (hit.cc_score, hit.sq_score) > (best_arrow.cc_score, best_arrow.sq_score):
                    best_arrow = hit
        if best_arrow is not None:
            return best_arrow

        # Confirmed dialogue bubble with text, no choice pills, and no 3-dot wait:
        # press advance key to speed up text reveal.
        if quote_scores is not None:
            return DialogueHit("typing", "bubble_quote.png", quote_scores[0], quote_scores[1])
        return None


class Exploration(Runtime):
    """Resident assist runner invoked by `MaaPetit_Exploration`."""

    FOREGROUND_INTERVAL = 0.25
    BACKGROUND_INTERVAL = 0.55
    TYPING_COOLDOWN = 0.30
    TEARDROP_COOLDOWN = 0.48
    CHOICE_COOLDOWN = 0.48

    def __init__(self, context):
        super().__init__(context)
        self._detector = DialogueDetector()

    @staticmethod
    def _bubble_text_sig(frame: np.ndarray | None) -> np.ndarray | None:
        if frame is None or frame.ndim != 3 or frame.shape[0] < 720 or frame.shape[1] < 1280:
            return None
        crop = frame[540:668, 370:900]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        return cv2.resize(gray, (64, 16), interpolation=cv2.INTER_AREA).astype(np.int16)

    @staticmethod
    def _sig_changed(prev: np.ndarray | None, curr: np.ndarray | None) -> bool:
        if prev is None or curr is None:
            return True
        return float(np.abs(prev - curr).mean()) >= 3.5

    def _feature_enabled(self, node: str, default: bool = True) -> bool:
        params = node_action_params(self.context, node)
        return bool(params.get("value", default))

    def _choice_mode(self) -> str:
        params = node_action_params(self.context, "MaaPetit_Assist_DialogueChoice")
        mode = str(params.get("mode", "first")).strip().lower()
        return mode if mode in {"first", "single", "pause"} else "first"

    def _assist_pause(self, seconds: float) -> bool:
        deadline = wall_time.monotonic() + max(0.0, float(seconds))
        while True:
            if self.stopped:
                return False
            if self._input is not None and not self._input.window_alive():
                raise GameWindowClosed("连接的游戏窗口已经关闭，请重新连接。")
            remaining = deadline - wall_time.monotonic()
            if remaining <= 0:
                return True
            wall_time.sleep(min(0.05, remaining))

    def _capture_assist(self):
        job = self.controller.post_screencap()
        job.wait()
        if not job.succeeded:
            return None
        frame = self.controller.cached_image
        if frame is None or getattr(frame, "size", 0) == 0:
            return None
        try:
            require_game_frame(frame)
        except GameFrameSizeError:
            return None
        return frame

    def _advance_dialogue(self, adapter: ForegroundInput, foreground: bool) -> bool:
        binding = self.game_keys.get("skip")
        if binding.kind == "mouse":
            if foreground:
                return adapter.click_mouse(binding.code, seconds=0.04)
            # Background mouse advance clicks the center of the dialogue bubble via PostMessageW.
            if binding.code == 0:
                return adapter.click_window_pos(640, 620, self._assist_pause, seconds=0.04)
            return False
        # Foreground uses Maa's controller input (works with both Legacy and New Unity Input).
        # Background falls back to window-scoped PostMessageW so user focus is never stolen.
        if foreground:
            return bool(self.controller.post_click_key(binding.code).wait().succeeded)
        return adapter.click_window_key(binding.code, self._assist_pause, seconds=0.04)

    def _click_choice(self, adapter: ForegroundInput, box: tuple[int, int, int, int], foreground: bool) -> bool:
        x, y, w, h = box
        cx = max(0, min(1279, x + w // 2))
        cy = max(0, min(719, y + h // 2))
        if foreground:
            return bool(self.controller.post_click(cx, cy).wait().succeeded)
        return adapter.click_window_pos(cx, cy, self._assist_pause, seconds=0.05)

    def run_assist(self) -> bool:
        dialogue_on = self._feature_enabled("MaaPetit_Assist_Dialogue", True)
        if not dialogue_on:
            self.log("未开启任何辅助功能，常驻助手已退出。")
            return True
        if not self._detector.ready:
            self.log("缺少自动对话识别模板（resource/image/dialogue/），无法启动自动对话。")
            return False

        adapter = self._foreground_input()
        binding = self.game_keys.get("skip")
        choice_mode = self._choice_mode()
        choice_labels = {
            "first": "自动选第一项",
            "single": "仅自动选唯一选项",
            "pause": "遇到选项暂停",
        }
        key_hint = "鼠标左键" if binding.kind == "mouse" else (
            "Space" if binding.code == 32 else chr(binding.code) if 32 < binding.code < 127 else f"VK_{binding.code}"
        )
        self.log(
            f"常驻辅助已启动：自动对话（推进键 {key_hint}，选项策略：{choice_labels[choice_mode]}）。"
        )

        session = active_session()
        now = wall_time.monotonic()
        schedule = PeriodicSchedule(
            {"dialogue": self.FOREGROUND_INTERVAL},
            {"dialogue": self.TEARDROP_COOLDOWN},
            now=now,
        )
        advances = 0
        last_teardrop_sig: np.ndarray | None = None
        typing_acted_sig: np.ndarray | None = None

        def _loop() -> bool:
            nonlocal advances, last_teardrop_sig, typing_acted_sig
            while not self.stopped:
                if not adapter.window_alive():
                    raise GameWindowClosed("连接的游戏窗口已经关闭。")
                if adapter.minimized():
                    if not self._assist_pause(0.25):
                        break
                    continue

                foreground = adapter.foreground()
                schedule.intervals["dialogue"] = (
                    self.FOREGROUND_INTERVAL if foreground else self.BACKGROUND_INTERVAL
                )
                now = wall_time.monotonic()
                due = schedule.due(now)
                if not due:
                    wait_for = max(0.02, schedule.deadline() - now)
                    if not self._assist_pause(min(wait_for, 0.15)):
                        break
                    continue

                if adapter.capture_requires_foreground and not foreground:
                    schedule.checked("dialogue", wall_time.monotonic(), acted=False)
                    continue

                frame = self._capture_assist()
                hit = self._detector.detect(frame)
                acted = False
                if hit is None:
                    last_teardrop_sig = None
                    typing_acted_sig = None
                elif not self.stopped and adapter.window_alive():
                    if hit.kind == "choice":
                        last_teardrop_sig = None
                        typing_acted_sig = None
                        should_pick = (
                            choice_mode == "first"
                            or (choice_mode == "single" and hit.choice_count == 1)
                        )
                        if should_pick and hit.box is not None:
                            acted = self._click_choice(adapter, hit.box, adapter.foreground())
                            schedule.cooldowns["dialogue"] = self.CHOICE_COOLDOWN
                    elif hit.kind == "teardrop":
                        # Advancing from teardrop (especially on the final line) starts the
                        # bubble close animation while hiding the teardrop immediately.
                        # Remember the text signature and wait TEARDROP_COOLDOWN so we never
                        # fire a stray F onto the main-HUD `[F] NPC` interact prompt.
                        last_teardrop_sig = self._bubble_text_sig(frame)
                        typing_acted_sig = None
                        acted = self._advance_dialogue(adapter, adapter.foreground())
                        schedule.cooldowns["dialogue"] = self.TEARDROP_COOLDOWN
                    elif hit.kind == "typing":
                        sig = self._bubble_text_sig(frame)
                        # Only speed up typing when the text is genuinely a new line
                        # (not the closing bubble from the teardrop we just pressed,
                        # and not repeating F on a line we already sped up).
                        is_closing_same_line = (
                            last_teardrop_sig is not None
                            and not self._sig_changed(last_teardrop_sig, sig)
                        )
                        already_sped = (
                            typing_acted_sig is not None
                            and not self._sig_changed(typing_acted_sig, sig)
                        )
                        if not is_closing_same_line and not already_sped:
                            acted = self._advance_dialogue(adapter, adapter.foreground())
                            if acted:
                                typing_acted_sig = sig
                                last_teardrop_sig = None
                                schedule.cooldowns["dialogue"] = self.TYPING_COOLDOWN
                    if acted:
                        advances += 1
                        if advances == 1 or advances % 25 == 0:
                            self.log(
                                f"自动对话已触发 {advances} 次（最近状态：{hit.kind} / {hit.template}）。",
                                detail=True,
                            )
                schedule.checked("dialogue", wall_time.monotonic(), acted=acted)
            return True

        try:
            if session is not None:
                with session.coalesce_stop_queries(0.05), session.background_observation():
                    return _loop()
            return _loop()
        except GameWindowClosed:
            self.log("游戏窗口已关闭，自动对话已暂停等待重连。")
            return True
        except TaskStopped:
            return True
        finally:
            try:
                adapter.release()
            except Exception:
                pass
