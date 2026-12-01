"""Fixed-spot automatic fishing state machine for 《星布谷地》(Petit Planet).

Matches the client's dedicated fishing button (`entry: 'MaaPetit_Fishing'`) as well as
the standalone `fishing_spot` task in `tasks/Daily.json`.
"""
from __future__ import annotations

import cv2
import numpy as np
from maa.custom_action import CustomAction

from client_config import parse_custom_param
from daily.runtime import Runtime
from registration import agent_action
from task_control import task_time

# Default central water observation ROI (1280x720) — will be tightened after Day-1 calibration.
DEFAULT_WATER_ROI = (340, 180, 600, 360)
BAG_FULL_KEYWORDS = ("背包已满", "背包空间不足", "背包满了", "鱼竿损坏", "工具耐久")
BITE_OCR_KEYWORDS = ("提竿", "收线", "咬钩", "拉竿")
CATCH_OCR_KEYWORDS = ("新图鉴", "拾光收藏", "点击继续", "点击空白处继续", "放入背包", "确定", "确认")


def _roi_gray(frame, roi: tuple[int, int, int, int]):
    x, y, w, h = roi
    patch = frame[y : y + h, x : x + w]
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    return cv2.GaussianBlur(gray, (5, 5), 0)


def _motion_score(base_gray, curr_gray) -> float:
    diff = cv2.absdiff(base_gray, curr_gray)
    # Use top-percentile pixel delta so a localized splash/ripple triggers reliably
    # even when most of the water ROI is calm.
    return float(np.percentile(diff, 99.2))


@agent_action("maapetit.fishing")
class FishingAction(CustomAction):
    """Loop: cast rod -> monitor bite (template / OCR / splash delta) -> reel -> clear catch UI."""

    def run(self, context, argv):
        runtime = Runtime(context)
        params = parse_custom_param(argv.custom_action_param)
        max_casts = max(1, min(200, int(params.get("max_casts", 20))))
        bite_timeout = max(5.0, min(45.0, float(params.get("bite_timeout", 22.0))))
        diff_threshold = max(8.0, min(80.0, float(params.get("diff_threshold", 24.0))))
        raw_roi = params.get("water_roi", DEFAULT_WATER_ROI)
        water_roi = (
            tuple(int(v) for v in raw_roi)
            if isinstance(raw_roi, (list, tuple)) and len(raw_roi) == 4
            else DEFAULT_WATER_ROI
        )
        bite_template = str(params.get("bite_template") or "fishing/bite.png")

        runtime.log(f"开始定点自动钓鱼（计划抛竿 {max_casts} 次，单次等待上限 {bite_timeout:.0f} 秒）……")
        casts = 0
        catches = 0

        for idx in range(1, max_casts + 1):
            if runtime.stopped:
                runtime.log(f"自动钓鱼已手动停止（共抛竿 {casts} 次，触发收竿 {catches} 次）。")
                return False

            frame = runtime.capture()
            if runtime.find_text(BAG_FULL_KEYWORDS, frame=frame) is not None:
                runtime.log("检测到背包已满或工具提示，自动钓鱼安全停止。")
                break

            # 1. Cast rod (click OCR prompt if visible, else primary tool action).
            if runtime.click_text(("抛竿", "钓鱼"), post_delay=0.3) is None:
                runtime.press_key("primary_action", post_delay=0.3)
            casts += 1
            runtime.sleep(1.3)

            # 2. Capture baseline calm-water patch after float settles.
            base_frame = runtime.capture()
            base_gray = _roi_gray(base_frame, water_roi)
            deadline = task_time.monotonic() + bite_timeout
            bit = False
            ocr_tick = 0

            while task_time.monotonic() < deadline and not runtime.stopped:
                curr_frame = runtime.capture()

                # Priority 1: calibrated bite template if user added resource/image/fishing/bite.png.
                if runtime.find_template(bite_template, roi=water_roi, threshold=0.78, frame=curr_frame) is not None:
                    bit = True
                    break

                # Priority 2: localized water splash / float-bob motion spike.
                curr_gray = _roi_gray(curr_frame, water_roi)
                if _motion_score(base_gray, curr_gray) >= diff_threshold:
                    bit = True
                    break

                # Priority 3: periodic OCR check for explicit reel prompt.
                ocr_tick += 1
                if ocr_tick % 5 == 0:
                    if runtime.find_text(BITE_OCR_KEYWORDS, frame=curr_frame) is not None:
                        bit = True
                        break
                    # Slowly refresh baseline to absorb gentle water wave drift.
                    base_gray = cv2.addWeighted(base_gray, 0.7, curr_gray, 0.3, 0)

                runtime.sleep(0.12)

            if runtime.stopped:
                return False

            # 3. Reel in.
            if bit:
                runtime.press_key("primary_action", post_delay=0.35)
                catches += 1
                # Wait for reel animation and clear catch popup.
                reel_deadline = task_time.monotonic() + 6.0
                while task_time.monotonic() < reel_deadline and not runtime.stopped:
                    if runtime.click_text(CATCH_OCR_KEYWORDS, post_delay=0.55) is not None:
                        runtime.ui.dismiss_popups(max_attempts=2)
                        break
                    runtime.sleep(0.45)
            else:
                runtime.log(f"第 {idx} 竿等待咬钩超时，自动收竿重试。", detail=True)
                runtime.press_key("primary_action", post_delay=0.6)

            runtime.sleep(0.6)

        runtime.log(f"定点自动钓鱼结束：抛竿 {casts} 次，收竿 {catches} 次。")
        return True
