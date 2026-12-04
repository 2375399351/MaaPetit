"""Fixed-spot automatic fishing state machine for 《星布谷地》(Petit Planet).

Built on verified 《星布谷地》 fishing mechanics (referencing `mywen35-beep/XXB`, GPL-3.0):
1. Cast (`抛竿`): Hold Left Mouse for `cast_hold` seconds and release. Once cast,
   the bottom-right `Tab` tool indicator disappears. (If `Tab` is already hidden
   when the task starts, skip casting and monitor the active line directly.)
2. Wait for bite (`等待咬钩`): Multi-scale template match for 《星布谷地》's golden
   hook bite icon (`resource/image/fishing/bite_icon.png`) with shape + color
   verification. If `bite_timeout` expires, click once to retract and recast.
3. Reel & anti-snap (`拉线与红线松手`): Hold Left Mouse continuously to reel in;
   monitor the water band for a thin red tension line (HSV red mask + HoughLinesP
   + cross-section thickness & vertical continuity). Whenever a red line is
   detected, immediately release Left Mouse until tension clears.
4. Completion (`收竿与新图鉴`): Finish as soon as the bottom-right `Tab` tool
   indicator reappears, or dismiss the bottom cream dialogue bubble if a new
   species catch dialogue pops up.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import math

import cv2
import numpy as np
from maa.custom_action import CustomAction

from client_config import parse_custom_param
from daily.exploration import DialogueDetector
from daily.runtime import RESOURCE, Runtime
from registration import agent_action
from task_control import task_time


# Normalized 1280x720 ROIs (scaled 2/3 from 1920x1080 verified coordinates).
BITE_SEARCH_ROI = (80, 40, 1120, 620)
TOOL_TAB_ROI = (1175, 570, 90, 60)
RED_LINE_ROI = (267, 200, 920, 233)

BITE_SCALES = (0.72, 0.80, 0.88, 0.96, 1.00, 1.08, 1.18, 1.30)
BITE_CC_THRESHOLD = 0.78
BITE_SQ_THRESHOLD = 0.70

TOOL_TAB_CC_THRESHOLD = 0.75
TOOL_TAB_SQ_THRESHOLD = 0.75

BAG_FULL_KEYWORDS = ("背包已满", "背包空间不足", "背包满了", "鱼竿损坏", "工具耐久", "鱼饵不足", "没有鱼饵")
REJECT_CAST_KEYWORDS = ("离水面近一点", "无法钓鱼", "不可钓鱼", "不能钓鱼", "太远")


@dataclass(frozen=True)
class BiteHit:
    scale: float
    cc_score: float
    sq_score: float
    box: tuple[int, int, int, int]


class FishingVision:
    """Fast local OpenCV detectors for 《星布谷地》 fishing cues (1280x720)."""

    def __init__(self, image_root: Path = RESOURCE / "image" / "fishing"):
        self._image_root = image_root
        self._bite_templates: list[tuple[float, np.ndarray]] = []
        self._tool_tab: np.ndarray | None = None
        self._load_templates()

    def _load_bgr(self, filename: str) -> np.ndarray | None:
        path = self._image_root / filename
        if not path.is_file():
            return None
        raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        if raw is None or raw.ndim != 3:
            return None
        return np.ascontiguousarray(raw[:, :, :3])

    def _load_templates(self) -> None:
        bite = self._load_bgr("bite_icon.png")
        if bite is not None:
            bh, bw = bite.shape[:2]
            for scale in BITE_SCALES:
                sw = max(8, int(round(bw * scale)))
                sh = max(8, int(round(bh * scale)))
                interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
                scaled = bite if abs(scale - 1.0) < 1e-6 else cv2.resize(bite, (sw, sh), interpolation=interp)
                self._bite_templates.append((scale, np.ascontiguousarray(scaled)))
        self._tool_tab = self._load_bgr("tool_tab.png")

    @property
    def bite_ready(self) -> bool:
        return bool(self._bite_templates)

    @property
    def tool_tab_ready(self) -> bool:
        return self._tool_tab is not None

    def detect_bite(self, frame: np.ndarray) -> BiteHit | None:
        """Multi-scale shape + color match for the golden hook bite icon."""
        if not self._bite_templates:
            return None
        rx, ry, rw, rh = BITE_SEARCH_ROI
        crop = frame[ry : ry + rh, rx : rx + rw]
        best: BiteHit | None = None

        for scale, tpl in self._bite_templates:
            th, tw = tpl.shape[:2]
            if crop.shape[0] < th or crop.shape[1] < tw:
                continue
            cc_map = cv2.matchTemplate(crop, tpl, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(cc_map)
            cc_score = float(max_val)
            if cc_score < BITE_CC_THRESHOLD:
                continue
            lx, ly = int(max_loc[0]), int(max_loc[1])
            patch = crop[ly : ly + th, lx : lx + tw]
            sq_val = float(cv2.matchTemplate(patch, tpl, cv2.TM_SQDIFF_NORMED)[0, 0])
            sq_score = 1.0 - sq_val
            if sq_score < BITE_SQ_THRESHOLD:
                continue
            if best is None or cc_score > best.cc_score:
                best = BiteHit(
                    scale=scale,
                    cc_score=cc_score,
                    sq_score=sq_score,
                    box=(rx + lx, ry + ly, tw, th),
                )
        return best

    def tool_tab_scores(self, frame: np.ndarray) -> tuple[float, float]:
        if self._tool_tab is None:
            return (0.0, 0.0)
        rx, ry, rw, rh = TOOL_TAB_ROI
        crop = frame[ry : ry + rh, rx : rx + rw]
        th, tw = self._tool_tab.shape[:2]
        if crop.shape[0] < th or crop.shape[1] < tw:
            return (0.0, 0.0)
        cc_map = cv2.matchTemplate(crop, self._tool_tab, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(cc_map)
        cc_score = float(max_val)
        lx, ly = int(max_loc[0]), int(max_loc[1])
        patch = crop[ly : ly + th, lx : lx + tw]
        sq_score = 1.0 - float(cv2.matchTemplate(patch, self._tool_tab, cv2.TM_SQDIFF_NORMED)[0, 0])
        return (cc_score, sq_score)

    def is_tool_visible(self, frame: np.ndarray, runtime: Runtime | None = None, *, allow_ocr: bool = False) -> bool:
        """Return True when the bottom-right `Tab` tool indicator is visible (idle / not fishing)."""
        if self._tool_tab is not None:
            cc_score, sq_score = self.tool_tab_scores(frame)
            if cc_score >= TOOL_TAB_CC_THRESHOLD and sq_score >= TOOL_TAB_SQ_THRESHOLD:
                return True
        if allow_ocr and runtime is not None:
            hits = runtime.ocr(roi=TOOL_TAB_ROI, frame=frame)
            for hit in hits:
                if "tab" in hit.text.lower():
                    return True
        return False

    @staticmethod
    def has_red_line(frame: np.ndarray) -> bool:
        """Detect the taut thin red fishing line (anti-snap signal).

        Ported & scaled 2/3 from `mywen35-beep/XXB` (`FishingVision.HasRedLine`, GPL-3.0).
        """
        rx, ry, rw, rh = RED_LINE_ROI
        roi = frame[ry : ry + rh, rx : rx + rw]
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)

        mask_high = cv2.inRange(hsv, np.array([150, 60, 100], dtype=np.uint8), np.array([179, 255, 255], dtype=np.uint8))
        mask_low = cv2.inRange(hsv, np.array([0, 190, 150], dtype=np.uint8), np.array([8, 255, 255], dtype=np.uint8))
        red_mask = cv2.bitwise_or(mask_high, mask_low)

        # Quick reject when there are too few red pixels to form a >=130px line.
        if int(cv2.countNonZero(red_mask)) < 90:
            return False

        dilated = cv2.dilate(red_mask, np.ones((3, 3), dtype=np.uint8), iterations=1)
        lines = cv2.HoughLinesP(
            dilated,
            rho=1,
            theta=math.pi / 180.0,
            threshold=30,
            minLineLength=130,
            maxLineGap=18,
        )
        if lines is None or len(lines) == 0:
            return False

        # Pick the longest candidate segment.
        best_seg: tuple[int, int, int, int] | None = None
        best_len = 0.0
        for item in lines:
            x1, y1, x2, y2 = (int(v) for v in item[0])
            length = math.hypot(x2 - x1, y2 - y1)
            if length > best_len:
                best_len = length
                best_seg = (x1, y1, x2, y2)

        if best_seg is None or best_len < 130.0:
            return False

        x1, y1, x2, y2 = best_seg
        ux = (x2 - x1) / best_len
        uy = (y2 - y1) / best_len
        nx, ny = -uy, ux

        # 1. Cross-section thickness check (thin fishing line <= 6px, not red scenery/flowers).
        sample_count = 40
        thicknesses: list[int] = []
        hit_samples = 0
        for i in range(sample_count):
            t = (i + 0.5) / sample_count
            cx = x1 + (x2 - x1) * t
            cy = y1 + (y2 - y1) * t
            # Measure contiguous red run across the normal within [-10, +10] px.
            center_x, center_y = int(round(cx)), int(round(cy))
            if not (0 <= center_x < rw and 0 <= center_y < rh):
                continue
            found_center = False
            for d in (0, -1, 1, -2, 2):
                px = int(round(cx + nx * d))
                py = int(round(cy + ny * d))
                if 0 <= px < rw and 0 <= py < rh and red_mask[py, px] > 0:
                    found_center = True
                    break
            if not found_center:
                continue
            hit_samples += 1
            width = 1
            for step in range(1, 11):
                px = int(round(cx + nx * step))
                py = int(round(cy + ny * step))
                if 0 <= px < rw and 0 <= py < rh and red_mask[py, px] > 0:
                    width += 1
                else:
                    break
            for step in range(1, 11):
                px = int(round(cx - nx * step))
                py = int(round(cy - ny * step))
                if 0 <= px < rw and 0 <= py < rh and red_mask[py, px] > 0:
                    width += 1
                else:
                    break
            thicknesses.append(width)

        if hit_samples < 26 or not thicknesses:
            return False
        median_thickness = float(np.median(thicknesses))
        if median_thickness > 6.5:
            return False

        # 2. Segment continuity along 9 equal sub-segments near the line (dist <= 6px).
        ys, xs = np.nonzero(red_mask)
        if xs.size == 0:
            return False
        dx = xs.astype(np.float32) - float(x1)
        dy = ys.astype(np.float32) - float(y1)
        proj = dx * ux + dy * uy
        perp = np.abs(dx * nx + dy * ny)
        near = (perp <= 6.0) & (proj >= 0.0) & (proj <= best_len)
        near_proj = proj[near]
        if near_proj.size < 25:
            return False

        bins = 9
        bin_idx = np.clip((near_proj / best_len * bins).astype(np.int32), 0, bins - 1)
        counts = np.bincount(bin_idx, minlength=bins)
        active_bins = int(np.sum(counts >= 5))
        return active_bins >= 4


def _set_left_hold(adapter, held: bool) -> None:
    """Idempotently hold or release Left Mouse without cursor warping."""
    if held:
        if 0 not in adapter.buttons:
            adapter.mouse_down(0)
    else:
        if 0 in adapter.buttons:
            adapter.release_mouse(0)


@agent_action("maapetit.fishing")
class FishingAction(CustomAction):
    """Fixed-spot auto-fishing loop for 《星布谷地》."""

    def run(self, context, argv):
        runtime = Runtime(context)
        vision = FishingVision()
        detector = DialogueDetector()
        adapter = runtime._foreground_input()

        params = parse_custom_param(argv.custom_action_param)
        max_casts = max(1, min(200, int(params.get("max_casts", 20))))
        cast_hold = max(0.08, min(1.5, float(params.get("cast_hold", 0.35))))
        bite_timeout = max(8.0, min(40.0, float(params.get("bite_timeout", 18.0))))
        reel_timeout = max(15.0, min(60.0, float(params.get("reel_timeout", 45.0))))

        if not vision.bite_ready:
            runtime.log("缺少咬钩图标模板 resource/image/fishing/bite_icon.png，无法启动自动钓鱼。")
            return False

        runtime.log(
            f"开始定点自动钓鱼（计划 {max_casts} 竿，抛竿蓄力 {cast_hold:.2f}s，咬钩图标 + 红线防断线模式）……"
        )
        casts = 0
        catches = 0

        try:
            for idx in range(1, max_casts + 1):
                if runtime.stopped:
                    runtime.log(f"自动钓鱼已手动停止（共抛竿 {casts} 次，完成收竿 {catches} 次）。")
                    return False

                pre_frame = runtime.capture()
                if runtime.find_text(BAG_FULL_KEYWORDS, frame=pre_frame) is not None:
                    runtime.log("检测到背包已满或钓具状态提示，自动钓鱼安全停止。")
                    break

                # Dismiss any lingering catch/dialogue bubble before casting.
                if detector.detect(pre_frame) is not None:
                    runtime.press_key("skip", post_delay=0.5)
                    pre_frame = runtime.capture()

                # ── Stage 1: Cast (or resume if already cast manually) ──────────────
                already_cast = vision.tool_tab_ready and not vision.is_tool_visible(pre_frame, runtime, allow_ocr=True)
                if already_cast:
                    runtime.log(f"第 {idx} 竿检测到已处于抛竿状态，直接等待咬钩。", detail=True)
                    casts += 1
                else:
                    adapter.check()
                    _set_left_hold(adapter, True)
                    try:
                        adapter.wait(cast_hold, restore=False)
                    finally:
                        _set_left_hold(adapter, False)
                    casts += 1

                    # Wait briefly for cast animation to hide the Tab tool badge.
                    cast_confirm_deadline = task_time.monotonic() + 2.2
                    cast_confirmed = not vision.tool_tab_ready
                    while task_time.monotonic() < cast_confirm_deadline and not runtime.stopped:
                        runtime.sleep(0.12)
                        check_frame = runtime.capture()
                        if vision.tool_tab_ready and not vision.is_tool_visible(check_frame):
                            cast_confirmed = True
                            break

                    if runtime.stopped:
                        return False

                    if not cast_confirmed:
                        check_frame = runtime.capture()
                        if runtime.find_text(REJECT_CAST_KEYWORDS, roi=(260, 120, 760, 260), frame=check_frame) is not None:
                            runtime.log("当前位置离水面太远或无法抛竿，请靠近水边面向水面后再试。")
                            break
                        runtime.log(f"第 {idx} 竿未确认进入钓鱼状态，重试抛竿。", detail=True)
                        runtime.sleep(0.6)
                        continue

                # ── Stage 2: Wait for golden hook bite icon ─────────────────────────
                bite_deadline = task_time.monotonic() + bite_timeout
                bite_start = task_time.monotonic()
                bite_hit: BiteHit | None = None
                early_dialogue = False
                cast_cancelled = False
                tab_return_streak = 0

                while task_time.monotonic() < bite_deadline and not runtime.stopped:
                    frame = runtime.capture()

                    hit = vision.detect_bite(frame)
                    if hit is not None:
                        bite_hit = hit
                        break

                    if detector.detect(frame) is not None:
                        early_dialogue = True
                        break

                    # If Tab stays visible after cast settled, line was retracted/cancelled.
                    if vision.tool_tab_ready and (task_time.monotonic() - bite_start) >= 1.8:
                        if vision.is_tool_visible(frame):
                            tab_return_streak += 1
                            if tab_return_streak >= 3:
                                cast_cancelled = True
                                break
                        else:
                            tab_return_streak = 0

                    runtime.sleep(0.06)

                if runtime.stopped:
                    return False

                if cast_cancelled:
                    runtime.log(f"第 {idx} 竿状态回到主界面，准备下一竿。", detail=True)
                    runtime.sleep(0.5)
                    continue

                if bite_hit is None and not early_dialogue:
                    runtime.log(f"第 {idx} 竿等待 {bite_timeout:.0f}s 未检测到咬钩图标，收竿重抛。", detail=True)
                    runtime.diagnostic("fishing_bite_timeout", f"第 {idx} 竿等待咬钩超时")
                    adapter.click_mouse(0, seconds=0.08)
                    runtime.sleep(1.0)
                    continue

                # ── Stage 3: Hold Left Mouse to reel + release on red tension line ─
                reel_outcome = "new_catch" if early_dialogue else "timeout"
                red_pauses = 0
                if bite_hit is not None:
                    runtime.log(
                        f"第 {idx} 竿检测到咬钩图标（scale={bite_hit.scale:.2f}, cc={bite_hit.cc_score:.2f}, sq={bite_hit.sq_score:.2f}），按住左键收线。",
                        detail=True,
                    )
                    reel_start = task_time.monotonic()
                    reel_deadline = reel_start + reel_timeout
                    tab_visible_streak = 0
                    red_active = False

                    try:
                        _set_left_hold(adapter, True)
                        while task_time.monotonic() < reel_deadline and not runtime.stopped:
                            frame = runtime.capture()
                            elapsed = task_time.monotonic() - reel_start

                            # Priority 1: New species catch dialogue bubble.
                            if detector.detect(frame) is not None:
                                _set_left_hold(adapter, False)
                                reel_outcome = "new_catch"
                                break

                            # Priority 2: Bottom-right Tab icon returns -> fish caught / reel finished.
                            if vision.tool_tab_ready and elapsed >= 1.0:
                                if vision.is_tool_visible(frame):
                                    tab_visible_streak += 1
                                    if tab_visible_streak >= 2:
                                        _set_left_hold(adapter, False)
                                        reel_outcome = "caught"
                                        break
                                else:
                                    tab_visible_streak = 0

                            # Priority 3: Red tension line anti-snap protection.
                            if vision.has_red_line(frame):
                                _set_left_hold(adapter, False)
                                if not red_active:
                                    red_active = True
                                    red_pauses += 1
                                runtime.sleep(0.10)
                            else:
                                red_active = False
                                _set_left_hold(adapter, True)
                                runtime.sleep(0.06)
                    finally:
                        _set_left_hold(adapter, False)

                if runtime.stopped:
                    return False

                # ── Stage 4: Settle / dismiss new-catch dialogue ───────────────────
                if reel_outcome == "new_catch":
                    catches += 1
                    runtime.log(f"第 {idx} 竿触发新图鉴/渔获气泡（红线松手 {red_pauses} 次），自动关闭气泡。", detail=True)
                    for _ in range(8):
                        if runtime.stopped:
                            return False
                        runtime.press_key("skip", post_delay=0.45)
                        after = runtime.capture()
                        if vision.tool_tab_ready and vision.is_tool_visible(after):
                            break
                        if detector.detect(after) is None:
                            runtime.sleep(0.35)
                            break
                elif reel_outcome == "caught":
                    catches += 1
                    runtime.log(f"第 {idx} 竿成功收竿（红线松手 {red_pauses} 次）。", detail=True)
                else:
                    runtime.log(f"第 {idx} 竿收线超过 {reel_timeout:.0f}s，已安全松开左键。", detail=True)
                    runtime.diagnostic("fishing_reel_timeout", f"第 {idx} 竿收线超时（红线松手 {red_pauses} 次）")

                runtime.sleep(0.65)
        finally:
            adapter.release()

        runtime.log(f"定点自动钓鱼结束：共抛竿 {casts} 次，完成收竿 {catches} 次。")
        return True
