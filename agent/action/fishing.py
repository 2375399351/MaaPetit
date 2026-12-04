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

from maa.custom_action import CustomAction

from client_config import parse_custom_param
from daily.exploration import DialogueDetector
from daily.runtime import Runtime
from fishing_vision import FishingVision, set_left_hold as _set_left_hold
from food_vision import FoodVision, VK_Z
from registration import agent_action
from task_control import task_time


BAG_FULL_KEYWORDS = ("背包已满", "背包空间不足", "背包满了", "鱼竿损坏", "工具耐久", "鱼饵不足", "没有鱼饵")
REJECT_CAST_KEYWORDS = ("离水面近一点", "无法钓鱼", "不可钓鱼", "不能钓鱼", "太远")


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
        auto_eat = bool(params.get("auto_eat", True))
        food_vision = FoodVision() if auto_eat else None

        if not vision.bite_ready:
            runtime.log("缺少咬钩图标模板 resource/image/fishing/bite_icon.png，无法启动自动钓鱼。")
            return False

        eat_note = " + 零饥饿自动吃食物" if (food_vision is not None and food_vision.ready) else ""
        runtime.log(
            f"开始定点自动钓鱼（计划 {max_casts} 竿，抛竿蓄力 {cast_hold:.2f}s，咬钩图标 + 红线防断线{eat_note}）……"
        )
        casts = 0
        catches = 0
        eats = 0
        eat_empty_logged = False
        eat_stalled = 0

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

                # Auto-eat before casting if hunger is 0 and a quick-eat food item is configured on [Z].
                if food_vision is not None and food_vision.ready and eat_stalled < 2:
                    food_st = food_vision.inspect(pre_frame)
                    if food_st.should_eat:
                        runtime.press_key(VK_Z, post_delay=1.45)
                        after_eat = runtime.capture()
                        if food_vision.inspect(after_eat).should_eat:
                            eat_stalled += 1
                            if eat_stalled >= 2:
                                runtime.log("连续 2 次按 Z 后饥饿值仍为 0，本轮暂不再重复尝试吃食物。", detail=True)
                        else:
                            eat_stalled = 0
                            eats += 1
                            runtime.log(f"检测到饥饿值为 0，已自动按 Z 吃食物（累计 {eats} 次）。", detail=True)
                        pre_frame = after_eat
                    elif food_st.hud_visible and food_st.hunger_zero and not food_st.food_configured:
                        if not eat_empty_logged:
                            eat_empty_logged = True
                            runtime.log("检测到饥饿值为 0，但快捷栏未配置食物，已跳过按 Z。", detail=True)
                    else:
                        eat_stalled = 0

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
