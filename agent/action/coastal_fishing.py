"""Top-down coastal patrol auto-fishing state machine for 《星布谷地》(Petit Planet).

Workflow:
1. Camera pitch lock (`最俯视视角`): Push camera pitch down to full top-down view and
   detect which side of the screen holds the deep ocean (`"left"` or `"right"`).
2. Coastline visual-servoing patrol (`沿海岸分界线巡逻`): Walk forward along the beach /
   shallow coral shoal while pure-pursuit camera yaw keeps the deep-water drop-off
   boundary aligned at a steady offset from screen center.
3. Fish spotting & closed-loop aiming (`鱼影发现与抛竿点闭环瞄准`):
   - Continuously scan open deep ocean for dark fish silhouettes and fish schools.
   - When a castable fish enters the mid-screen zone, stop walking and hold Left Mouse
     Button to reveal the 2D cast reticle (camera locks while aiming).
   - Steer the reticle onto the fish with self-calibrating proportional mouse deltas
     until the reticle transitions from dashed (`miss`) to solid glowing ring (`hit`),
     then release immediately to cast.
   - If the fish is out of cast range, drag the reticle onto land (`red`) to cancel
     cleanly (or retract immediately if cast), then continue patrolling.
4. Fishing takeover (`自动咬钩与红线防断线收线`): Hand off to shared `FishingVision` +
   `run_reel_loop` (using top-down water-band bounds), auto-dismiss new-catch dialogue,
   record OCR harvest counts, restore top-down pitch, and resume patrolling.
5. Stall turnaround & stamina guard (`卡阻自动掉头往返 + 零饥饿自动吃食物`):
   - Measure static-shore scrolling motion while walking; clear minor beach rocks with a
     short inland sidestep, and execute a clean 180-degree coastline turnaround (flipping
     `ocean_side`) when blocked by piers, cliffs, or beach ends for infinite patrol.
   - Reuse `FoodVision` zero-hunger auto-eat (`[Z]`) and stop safely on bag full or
     exhausted food.
"""
from __future__ import annotations

from collections import Counter
import math

from maa.custom_action import CustomAction

from client_config import parse_custom_param
from coastal_vision import (
    COAST_RED_LINE_ROI,
    CastReticle,
    CoastalVision,
    FishShadow,
    analyze_coastline,
    coastal_scene_motion,
    detect_fish_shadows,
    detect_ocean_side,
    segment_open_ocean,
    sky_visible_ratio,
)
from daily.exploration import DialogueDetector
from daily.runtime import Runtime
from fishing_vision import (
    BAG_FULL_KEYWORDS,
    BiteHit,
    CATCH_TOAST_ROI,
    CENTER_TOAST_ROI,
    DIALOGUE_TEXT_ROI,
    FishingVision,
    MAX_EAT_ATTEMPTS,
    NO_STAMINA_KEYWORDS,
    REJECT_CAST_KEYWORDS,
    extract_catch_name,
    format_harvest_summary,
    run_reel_loop,
    set_left_hold as _set_left_hold,
)
from food_vision import FoodVision, VK_Z
from navigation.controller import ForegroundInput, relative_camera
from registration import agent_action
from task_control import task_time


_MICRO_SWEEP_OFFSETS: tuple[tuple[int, int], ...] = (
    (36, 0),
    (0, -32),
    (-36, 0),
    (0, 32),
    (52, -26),
    (-52, 26),
)


@agent_action("maapetit.coastal_fishing")
class CoastalFishingAction(CustomAction):
    """Autonomous top-down coastal patrol fishing loop for 《星布谷地》."""

    @staticmethod
    def _is_zero_hunger(food_vision: FoodVision, frame) -> bool:
        if not food_vision.ready:
            return False
        st = food_vision.inspect(frame)
        return st.hud_visible and st.hunger_zero

    def _record_catch_ocr(
        self,
        runtime: Runtime,
        counts: Counter[str],
        *,
        dialogue_frame=None,
    ) -> str | None:
        if dialogue_frame is not None:
            d_hits = runtime.ocr(roi=DIALOGUE_TEXT_ROI, frame=dialogue_frame)
            name = extract_catch_name((h.text for h in d_hits), dialogue_only=True)
            if name:
                counts[name] += 1
                return name
        toast_frame = runtime.capture()
        t_hits = runtime.ocr(roi=CATCH_TOAST_ROI, frame=toast_frame)
        name = extract_catch_name(h.text for h in t_hits)
        if name:
            counts[name] += 1
            return name
        return None

    def _ensure_stamina(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        food_vision: FoodVision,
        frame,
        *,
        auto_eat: bool,
    ) -> tuple[bool, int, object]:
        """Ensure character is not at 0 hunger before continuing.

        Returns `(can_continue, eats_added, latest_frame)`.
        """
        if not food_vision.ready:
            return (True, 0, frame)
        food_st = food_vision.inspect(frame)
        if not (food_st.hud_visible and food_st.hunger_zero):
            return (True, 0, frame)

        adapter.release()
        if not auto_eat:
            runtime.log("检测到饥饿值为 0 且未开启自动吃食物，海岸巡逻钓鱼安全停止。")
            return (False, 0, frame)
        if not food_st.food_configured:
            runtime.log("检测到饥饿值为 0，但快捷栏未配置食物，海岸巡逻钓鱼安全停止。")
            return (False, 0, frame)

        latest = frame
        for attempt in range(1, MAX_EAT_ATTEMPTS + 1):
            if runtime.stopped:
                return (False, 0, latest)
            runtime.press_key(VK_Z, post_delay=1.45)
            latest = runtime.capture()
            if not self._is_zero_hunger(food_vision, latest):
                runtime.log("检测到饥饿值为 0，已自动按 Z 补充食物。", detail=True)
                return (True, 1, latest)
            if attempt >= MAX_EAT_ATTEMPTS:
                runtime.log("连续 2 次按 Z 后饥饿值仍为 0（餐食已耗尽或处于冷却），海岸巡逻钓鱼安全停止。")
        return (False, 0, latest)

    def _try_fallback_eat(
        self,
        runtime: Runtime,
        food_vision: FoodVision,
        ref_frame,
        *,
        auto_eat: bool,
        exhausted_recoveries: int,
        reason: str,
    ) -> tuple[bool, bool, int]:
        if not auto_eat or exhausted_recoveries >= MAX_EAT_ATTEMPTS:
            runtime.log(f"{reason}，海岸巡逻钓鱼安全停止。")
            return (False, False, exhausted_recoveries)
        st_now = food_vision.inspect(ref_frame) if food_vision.ready else None
        if st_now is not None and st_now.hud_visible and not st_now.food_configured:
            runtime.log("检测到角色没有力气且快捷栏未配置食物，海岸巡逻钓鱼安全停止。")
            return (False, False, exhausted_recoveries)
        next_recoveries = exhausted_recoveries + 1
        runtime.press_key(VK_Z, post_delay=1.45)
        after_eat = runtime.capture()
        ate_ok = not self._is_zero_hunger(food_vision, after_eat)
        return (True, ate_ok, next_recoveries)

    def _pitch_to_top_down(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        *,
        steps: int = 7,
        dy_step: int = 200,
    ) -> None:
        """Push third-person camera pitch smoothly down to the maximum top-down angle."""
        adapter.check()
        for _ in range(steps):
            if runtime.stopped:
                return
            relative_camera(runtime.controller, 0, dy_step)
            runtime.sleep(0.03)
        runtime.sleep(0.12)

    def _verify_fish_multi_angle(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        ocean_side: str,
    ) -> tuple[FishShadow | None, int]:
        """Confirm a fish shadow from a shifted camera angle before committing to cast.

        Briefly yaws slightly toward the ocean (which shifts specular reflections and wave
        shadows differently from a real submerged fish silhouette), checks that a real
        fish shadow persists in open deep ocean, and returns `(verified_fish, yaw_applied)`.
        """
        adapter.check()
        # 1. Confirm after walking momentum settles.
        runtime.sleep(0.15)
        frame1 = runtime.capture()
        f1 = [
            f
            for f in detect_fish_shadows(frame1)
            if 135.0 <= f.cy <= 545.0 and f.dist_to_player <= 480.0
        ]
        if not f1:
            return (None, 0)

        # 2. Shift viewing angle slightly toward the ocean side to confirm from a second angle.
        yaw_dx = -85 if ocean_side == "left" else 85
        relative_camera(runtime.controller, yaw_dx, 0)
        runtime.sleep(0.12)
        if runtime.stopped:
            return (None, yaw_dx)
        frame2 = runtime.capture()
        f2 = [
            f
            for f in detect_fish_shadows(frame2)
            if 135.0 <= f.cy <= 545.0 and f.dist_to_player <= 490.0
        ]
        if f2:
            return (f2[0], yaw_dx)

        # No fish confirmed at second angle -> restore original coastline yaw and keep patrolling.
        relative_camera(runtime.controller, -yaw_dx, 0)
        runtime.sleep(0.08)
        return (None, 0)

    def _aim_and_cast(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        coastal: CoastalVision,
        fishing_vision: FishingVision,
        initial_target: FishShadow,
        ocean_side: str,
    ) -> tuple[str, object]:
        """Hold LMB and servo the cast reticle onto the fish until solid HIT, then release.

        Returns `(status, frame)` where status is one of:
        - `"cast"`      : solid hit released (or cast active) -> hand off to bite/reel.
        - `"cancelled"` : fish unreachable / timed out -> safely cancelled without waiting.
        - `"stamina"`   : exhausted toast seen during cast attempt.
        - `"stopped"`   : user stopped the task.
        """
        adapter.release()
        adapter.check()

        target_x, target_y = initial_target.cx, initial_target.cy
        gain_x = 0.72
        gain_y = 0.72
        prev_ret: CastReticle | None = None
        prev_move: tuple[int, int] | None = None
        clamped_streak = 0
        missing_ret_streak = 0
        on_target_miss_steps = 0
        hit_cast = False
        last_frame = runtime.capture()

        _set_left_hold(adapter, True, allow_background=False)
        try:
            runtime.sleep(0.20)
            aim_deadline = task_time.monotonic() + 3.4

            while task_time.monotonic() < aim_deadline and not runtime.stopped:
                adapter.check()
                frame = runtime.capture()
                last_frame = frame

                if runtime.find_text(NO_STAMINA_KEYWORDS, roi=CENTER_TOAST_ROI, frame=frame) is not None:
                    return ("stamina", frame)

                ret = coastal.detect_cast_reticle(frame)
                if ret is None:
                    missing_ret_streak += 1
                    if missing_ret_streak >= 6:
                        runtime.log("按住抛竿后未识别到抛竿落点指示器，取消本次瞄准。", detail=True)
                        break
                    runtime.sleep(0.08)
                    continue
                missing_ret_streak = 0

                # Instant lock-on: solid glowing ring confirmed -> release immediately to cast!
                if ret.state == "hit":
                    hit_cast = True
                    runtime.log(
                        f"抛竿点命中鱼影（solid cov={ret.coverage:.2f}, tr={ret.transitions}），立即松手抛竿。",
                        detail=True,
                    )
                    break

                # Self-calibrate mouse-delta -> screen-pixel gain and detect max cast-radius clamping.
                if prev_ret is not None and prev_move is not None:
                    sent_dx, sent_dy = prev_move
                    drx = ret.cx - prev_ret.cx
                    dry = ret.cy - prev_ret.cy
                    if abs(sent_dx) >= 24 and abs(drx) >= 8:
                        obs_gx = float(sent_dx) / float(drx)
                        if 0.20 <= obs_gx <= 2.6:
                            gain_x = 0.65 * gain_x + 0.35 * obs_gx
                    if abs(sent_dy) >= 24 and abs(dry) >= 8:
                        obs_gy = float(sent_dy) / float(dry)
                        if 0.20 <= obs_gy <= 2.6:
                            gain_y = 0.65 * gain_y + 0.35 * obs_gy

                    if math.hypot(sent_dx, sent_dy) >= 35.0 and math.hypot(drx, dry) < 6.5:
                        clamped_streak += 1
                    else:
                        clamped_streak = 0
                    if clamped_streak >= 3:
                        runtime.log("抛竿落点已达最大抛竿半径仍未命中目标鱼影，放弃该目标继续巡逻。", detail=True)
                        break

                # Refresh fish position while camera stays static during held aim.
                ocean = segment_open_ocean(frame)
                fishes = detect_fish_shadows(frame, ocean_mask=ocean)
                if fishes:
                    nearest = min(
                        fishes,
                        key=lambda f: math.hypot(f.cx - target_x, f.cy - target_y),
                    )
                    if math.hypot(nearest.cx - target_x, nearest.cy - target_y) <= 180.0:
                        target_x, target_y = nearest.cx, nearest.cy
                    elif ret.state == "red":
                        # If currently on land and original fish swam away, switch to closest live fish.
                        target_x, target_y = fishes[0].cx, fishes[0].cy

                ex = target_x - ret.cx
                ey = target_y - ret.cy
                dist = math.hypot(ex, ey)

                if dist <= 34.0 and ret.state == "miss":
                    # Reticle is already over the candidate yet stayed dashed (not solid).
                    # Probe two small offsets for a swimming fish; if still dashed, it's not a real fish.
                    on_target_miss_steps += 1
                    if on_target_miss_steps >= 3:
                        runtime.log(
                            "抛竿落点已移至目标处但虚线未变实线，判定并非真鱼影，取消抛竿继续巡逻。",
                            detail=True,
                        )
                        break
                    off_x, off_y = _MICRO_SWEEP_OFFSETS[(on_target_miss_steps - 1) % len(_MICRO_SWEEP_OFFSETS)]
                    dx = int(max(-110, min(110, round(off_x * gain_x))))
                    dy = int(max(-90, min(90, round(off_y * gain_y))))
                else:
                    scale_boost = 1.15 if ret.state == "red" else 0.90
                    dx = int(max(-220, min(220, round(ex * gain_x * scale_boost))))
                    dy = int(max(-180, min(180, round(ey * gain_y * scale_boost))))
                    if dx == 0 and abs(ex) >= 6.0:
                        dx = 12 if ex > 0 else -12
                    if dy == 0 and abs(ey) >= 6.0:
                        dy = 12 if ey > 0 else -12

                prev_ret = ret
                prev_move = (dx, dy)
                relative_camera(runtime.controller, dx, dy)
                runtime.sleep(0.085)

            if runtime.stopped:
                return ("stopped", last_frame)

            # Cleanly abort unreachable casts by dragging reticle onto dry land (RED) before release.
            if not hit_cast:
                land_dir = 1 if ocean_side == "left" else -1
                for _ in range(3):
                    if runtime.stopped:
                        return ("stopped", last_frame)
                    relative_camera(runtime.controller, land_dir * 260, 0)
                    runtime.sleep(0.08)
                    chk = runtime.capture()
                    last_frame = chk
                    r_chk = coastal.detect_cast_reticle(chk)
                    if r_chk is not None and r_chk.state == "red":
                        break
        finally:
            _set_left_hold(adapter, False, allow_background=False)

        if runtime.stopped:
            return ("stopped", last_frame)

        if not hit_cast:
            # If abort happened on a wide coral flat (no dry land), retract immediately if line cast.
            runtime.sleep(0.45)
            chk = runtime.capture()
            if fishing_vision.tool_tab_ready and not fishing_vision.is_tool_visible(chk):
                adapter.click_mouse(0, seconds=0.08)
                runtime.sleep(0.75)
                chk = runtime.capture()
            return ("cancelled", chk)

        return ("cast", last_frame)

    def _finish_cast_and_reel(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        vision: FishingVision,
        detector: DialogueDetector,
        food_vision: FoodVision,
        *,
        bite_timeout: float,
        reel_timeout: float,
        auto_eat: bool,
        record_harvest: bool,
        harvest_counts: Counter[str],
        cast_idx: int,
    ) -> tuple[str, int]:
        """Confirm cast, wait for golden hook bite, reel in, and dismiss catch dialogue.

        Returns `(outcome, eats_added)` where outcome is `"caught" | "miss" | "stop" | "stopped"`.
        """
        eats_added = 0
        # 1. Confirm cast entered fishing state (bottom-right Tab disappears).
        cast_confirm_deadline = task_time.monotonic() + 2.2
        cast_confirmed = not vision.tool_tab_ready
        exhausted_toast = False
        check_frame = runtime.capture()
        while task_time.monotonic() < cast_confirm_deadline and not runtime.stopped:
            runtime.sleep(0.12)
            check_frame = runtime.capture()
            if vision.tool_tab_ready and not vision.is_tool_visible(check_frame):
                if runtime.find_text(NO_STAMINA_KEYWORDS, roi=CENTER_TOAST_ROI, frame=check_frame) is not None:
                    exhausted_toast = True
                else:
                    cast_confirmed = True
                break

        if runtime.stopped:
            return ("stopped", eats_added)

        if not exhausted_toast and not cast_confirmed:
            check_frame = runtime.capture()
            if runtime.find_text(NO_STAMINA_KEYWORDS, roi=CENTER_TOAST_ROI, frame=check_frame) is not None:
                exhausted_toast = True

        if exhausted_toast:
            cont, ate_ok, _ = self._try_fallback_eat(
                runtime,
                food_vision,
                check_frame,
                auto_eat=auto_eat,
                exhausted_recoveries=0,
                reason="检测到角色没有力气无法抛竿",
            )
            if not cont:
                return ("stop", eats_added)
            if ate_ok:
                eats_added += 1
            return ("miss", eats_added)

        if not cast_confirmed:
            if runtime.find_text(REJECT_CAST_KEYWORDS, roi=CENTER_TOAST_ROI, frame=check_frame) is not None:
                runtime.log("本次抛竿提示距离水面过远，恢复巡逻。", detail=True)
            else:
                runtime.log(f"第 {cast_idx} 次抛竿未确认入水，恢复巡逻。", detail=True)
            runtime.sleep(0.45)
            return ("miss", eats_added)

        # 2. Wait for golden hook bite icon.
        bite_deadline = task_time.monotonic() + bite_timeout
        bite_start = task_time.monotonic()
        bite_hit: BiteHit | None = None
        early_dialogue = False
        cast_cancelled = False
        cancelled_by_stamina = False
        tab_return_streak = 0
        frame = check_frame

        while task_time.monotonic() < bite_deadline and not runtime.stopped:
            frame = runtime.capture()
            hit = vision.detect_bite(frame)
            if hit is not None:
                bite_hit = hit
                break
            if detector.detect(frame) is not None:
                early_dialogue = True
                break
            if vision.tool_tab_ready and (task_time.monotonic() - bite_start) >= 1.8:
                if vision.is_tool_visible(frame):
                    tab_return_streak += 1
                    if tab_return_streak >= 3:
                        cast_cancelled = True
                        if (
                            self._is_zero_hunger(food_vision, frame)
                            or runtime.find_text(NO_STAMINA_KEYWORDS, roi=CENTER_TOAST_ROI, frame=frame) is not None
                        ):
                            cancelled_by_stamina = True
                        break
                else:
                    tab_return_streak = 0
            runtime.sleep(0.06)

        if runtime.stopped:
            return ("stopped", eats_added)

        if cast_cancelled:
            if cancelled_by_stamina:
                cont, ate_ok, _ = self._try_fallback_eat(
                    runtime,
                    food_vision,
                    frame,
                    auto_eat=auto_eat,
                    exhausted_recoveries=0,
                    reason="检测到角色没有力气导致抛竿中断",
                )
                if not cont:
                    return ("stop", eats_added)
                if ate_ok:
                    eats_added += 1
            return ("miss", eats_added)

        if bite_hit is None and not early_dialogue:
            runtime.log(f"第 {cast_idx} 竿等待 {bite_timeout:.0f}s 未咬钩，收竿继续巡逻。", detail=True)
            adapter.click_mouse(0, seconds=0.08)
            runtime.sleep(0.95)
            return ("miss", eats_added)

        # 3. Reel in with top-down red-line bounds.
        reel_outcome = "new_catch" if early_dialogue else "timeout"
        red_pauses = 0
        dialogue_catch_frame = frame if early_dialogue else None
        if bite_hit is not None:
            runtime.log(
                f"第 {cast_idx} 竿检测到咬钩图标（scale={bite_hit.scale:.2f}），自动收线。",
                detail=True,
            )
            reel_result = run_reel_loop(
                adapter,
                vision,
                capture_frame=runtime.capture,
                sleep_fn=runtime.sleep,
                is_stopped=lambda: runtime.stopped,
                now_fn=task_time.monotonic,
                detect_dialogue=detector.detect,
                reel_timeout=reel_timeout,
                allow_background=False,
                red_line_bounds=COAST_RED_LINE_ROI,
            )
            reel_outcome = reel_result.outcome
            red_pauses = reel_result.red_events
            if reel_result.dialogue_frame is not None:
                dialogue_catch_frame = reel_result.dialogue_frame

        if runtime.stopped or reel_outcome == "stopped":
            return ("stopped", eats_added)

        # 4. Dismiss new-catch dialogue & record harvest name.
        if reel_outcome == "new_catch":
            caught_name = (
                self._record_catch_ocr(runtime, harvest_counts, dialogue_frame=dialogue_catch_frame)
                if record_harvest
                else None
            )
            name_tag = f"「{caught_name}」" if caught_name else ""
            runtime.log(f"第 {cast_idx} 竿触发新图鉴/渔获气泡{name_tag}（红线控线 {red_pauses} 次）。", detail=True)
            for _ in range(8):
                if runtime.stopped:
                    return ("stopped", eats_added)
                runtime.press_key("skip", post_delay=0.45)
                after = runtime.capture()
                if vision.tool_tab_ready and vision.is_tool_visible(after):
                    break
                if detector.detect(after) is None:
                    runtime.sleep(0.35)
                    break
            if record_harvest and caught_name is None:
                self._record_catch_ocr(runtime, harvest_counts)
            return ("caught", eats_added)

        if reel_outcome == "caught":
            caught_name = None
            if record_harvest:
                runtime.sleep(0.25)
                caught_name = self._record_catch_ocr(runtime, harvest_counts)
            name_tag = f"（{caught_name}）" if caught_name else ""
            runtime.log(f"第 {cast_idx} 竿成功收竿{name_tag}（红线控线 {red_pauses} 次）。", detail=True)
            return ("caught", eats_added)

        runtime.log(f"第 {cast_idx} 竿收线未完成（{reel_outcome}），恢复巡逻。", detail=True)
        return ("miss", eats_added)

    def _turn_around(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        old_ocean_side: str,
        *,
        desired_offset_px: float,
    ) -> str:
        """Back away from pier/obstacle and rotate ~180 deg until the opposite coastline aligns."""
        adapter.release()
        back_b = adapter.bindings.get("backward")
        # Back cleanly away from piers / boulders before spinning around.
        adapter._down(back_b)
        try:
            adapter.wait(0.55, restore=False)
        finally:
            adapter._up(back_b)

        new_side = "right" if old_ocean_side == "left" else "left"
        # Turn away from the old water side (right when old ocean was on left, left when on right).
        turn_sign = 1 if old_ocean_side == "left" else -1

        for step in range(1, 15):
            if runtime.stopped:
                return new_side
            relative_camera(runtime.controller, turn_sign * 210, 0)
            runtime.sleep(0.085)
            # Only check alignment after rotating past ~100 deg so we don't lock onto the old direction.
            if step >= 5:
                frame = runtime.capture()
                ocean = segment_open_ocean(frame)
                coast = analyze_coastline(
                    frame,
                    new_side,
                    desired_offset_px=desired_offset_px,
                    ocean_mask=ocean,
                )
                if coast.has_ahead_coast and coast.steer_err_x is not None and abs(coast.steer_err_x) <= 155.0:
                    break

        self._pitch_to_top_down(runtime, adapter, steps=3, dy_step=160)
        side_cn = "右侧" if new_side == "right" else "左侧"
        runtime.log(f"检测到海岸尽头或障碍，已掉头沿反方向继续巡逻（海面位于{side_cn}）。")
        return new_side

    def run(self, context, argv):
        runtime = Runtime(context)
        fishing_vision = FishingVision()
        coastal_vision = CoastalVision()
        detector = DialogueDetector()
        food_vision = FoodVision()
        adapter = runtime._foreground_input()

        params = parse_custom_param(argv.custom_action_param)
        max_catches = max(0, min(500, int(params.get("max_catches", 50))))
        bite_timeout = max(8.0, min(40.0, float(params.get("bite_timeout", 18.0))))
        reel_timeout = max(15.0, min(60.0, float(params.get("reel_timeout", 45.0))))
        auto_eat = bool(params.get("auto_eat", True))
        record_harvest = bool(params.get("record_harvest", True))
        desired_offset_px = max(80.0, min(260.0, float(params.get("coast_offset_px", 140.0))))

        if not fishing_vision.bite_ready:
            runtime.log("缺少咬钩图标模板 resource/image/fishing/bite_icon.png，无法启动海岸巡逻钓鱼。")
            return False
        if not coastal_vision.reticle_ready:
            runtime.log("缺少抛竿落点模板 resource/image/fishing/cast_bobber_*.png，无法启动海岸巡逻钓鱼。")
            return False

        target_note = "无限巡逻" if max_catches == 0 else f"目标 {max_catches} 条"
        eat_note = " + 零饥饿自动吃食物" if (auto_eat and food_vision.ready) else ""
        runtime.log(f"开始海岸巡逻自动钓鱼（{target_note}，最俯视循海岸线 + 落点闭环瞄准{eat_note}）……")

        fwd_b = adapter.bindings.get("forward")
        left_b = adapter.bindings.get("left")
        right_b = adapter.bindings.get("right")
        jump_b = adapter.bindings.get("jump")

        casts = 0
        catches = 0
        eats = 0
        turnarounds = 0
        harvest_counts: Counter[str] = Counter()

        walking = False
        stall_ticks = 0
        lost_coast_ticks = 0
        fish_confirm_streak = 0
        skip_fish_until = 0.0
        prev_motion_frame = None
        prev_motion_at = 0.0
        last_err_x = 0.0

        try:
            # Lock camera down to full top-down angle and detect initial ocean side.
            self._pitch_to_top_down(runtime, adapter, steps=7, dy_step=200)
            if runtime.stopped:
                return False

            init_frame = runtime.capture()
            init_ocean = segment_open_ocean(init_frame)
            ocean_side = detect_ocean_side(init_frame, ocean_mask=init_ocean)
            if ocean_side is None:
                runtime.log("未在视野中识别到海岸深水区，请站在海边浅滩或沙滩上、手持鱼竿后重试。")
                return False
            side_cn = "左侧" if ocean_side == "left" else "右侧"
            runtime.log(f"已锁定最俯视视角，检测到海面位于画面{side_cn}，开始沿海岸线巡逻。", detail=True)

            while not runtime.stopped:
                if max_catches > 0 and catches >= max_catches:
                    break

                adapter.check()
                frame = runtime.capture()

                # 1. Bag full / rod durability stop guard.
                if runtime.find_text(BAG_FULL_KEYWORDS, frame=frame) is not None:
                    runtime.log("检测到背包已满或钓具状态提示，海岸巡逻钓鱼安全停止。")
                    break

                # 2. Dismiss lingering catch/dialogue bubble.
                if detector.detect(frame) is not None:
                    if walking:
                        adapter._up(fwd_b)
                        walking = False
                    runtime.press_key("skip", post_delay=0.45)
                    prev_motion_frame = None
                    continue

                # 3. Pre-patrol zero-hunger check.
                can_cont, eat_inc, frame = self._ensure_stamina(
                    runtime, adapter, food_vision, frame, auto_eat=auto_eat
                )
                eats += eat_inc
                if not can_cont:
                    break
                if eat_inc > 0:
                    walking = False
                    prev_motion_frame = None

                # 4. Keep camera anchored at top-down pitch if game tilted it up.
                if sky_visible_ratio(frame) >= 0.06:
                    if walking:
                        adapter._up(fwd_b)
                        walking = False
                    self._pitch_to_top_down(runtime, adapter, steps=4, dy_step=180)
                    prev_motion_frame = None
                    continue

                now = task_time.monotonic()
                ocean = segment_open_ocean(frame)

                # 5. Scan open ocean for castable fish shadows.
                fishes = detect_fish_shadows(frame, ocean_mask=ocean) if now >= skip_fish_until else []
                castable = [
                    f
                    for f in fishes
                    if 150.0 <= f.cy <= 535.0 and f.dist_to_player <= 470.0
                ]
                if castable:
                    best_fish = castable[0]
                    # If fish is still far ahead near top of screen, keep walking closer first.
                    if best_fish.cy >= 210.0 or best_fish.dist_to_player <= 360.0:
                        fish_confirm_streak += 1
                        if fish_confirm_streak >= 2:
                            fish_confirm_streak = 0
                            if walking:
                                adapter._up(fwd_b)
                                walking = False

                            verified_fish, verify_yaw = self._verify_fish_multi_angle(
                                runtime, adapter, ocean_side
                            )
                            if runtime.stopped:
                                return False
                            if verified_fish is None:
                                runtime.log("换视角二次确认未见鱼影（疑似水面反光或岸边阴影），继续沿海岸巡逻。", detail=True)
                                skip_fish_until = task_time.monotonic() + 0.9
                                prev_motion_frame = None
                                continue
                            best_fish = verified_fish

                            runtime.log(
                                f"多视角确认鱼影（位置 {int(best_fish.cx)},{int(best_fish.cy)}，面积 {best_fish.area_px}），开始闭环瞄准抛竿。",
                                detail=True,
                            )
                            aim_status, aim_frame = self._aim_and_cast(
                                runtime,
                                adapter,
                                coastal_vision,
                                fishing_vision,
                                best_fish,
                                ocean_side,
                            )
                            prev_motion_frame = None
                            stall_ticks = 0
                            lost_coast_ticks = 0

                            if aim_status == "stopped" or runtime.stopped:
                                return False
                            if aim_status == "stamina":
                                if verify_yaw:
                                    relative_camera(runtime.controller, -verify_yaw, 0)
                                cont, ate_ok, _ = self._try_fallback_eat(
                                    runtime,
                                    food_vision,
                                    aim_frame,
                                    auto_eat=auto_eat,
                                    exhausted_recoveries=0,
                                    reason="抛竿时检测到角色没有力气",
                                )
                                if not cont:
                                    break
                                if ate_ok:
                                    eats += 1
                                continue
                            if aim_status == "cancelled":
                                if verify_yaw:
                                    relative_camera(runtime.controller, -verify_yaw, 0)
                                    runtime.sleep(0.08)
                                # Walk past unreachable fish before re-attempting.
                                skip_fish_until = task_time.monotonic() + 2.4
                                continue

                            casts += 1
                            outcome, eat_inc = self._finish_cast_and_reel(
                                runtime,
                                adapter,
                                fishing_vision,
                                detector,
                                food_vision,
                                bite_timeout=bite_timeout,
                                reel_timeout=reel_timeout,
                                auto_eat=auto_eat,
                                record_harvest=record_harvest,
                                harvest_counts=harvest_counts,
                                cast_idx=casts,
                            )
                            eats += eat_inc
                            if outcome == "stopped" or runtime.stopped:
                                return False
                            if outcome == "stop":
                                break
                            if outcome == "caught":
                                catches += 1
                            else:
                                skip_fish_until = task_time.monotonic() + 1.8

                            # Restore coastline yaw & top-down pitch after catch animation before resuming patrol.
                            runtime.sleep(0.45)
                            if verify_yaw:
                                relative_camera(runtime.controller, -verify_yaw, 0)
                                runtime.sleep(0.08)
                            self._pitch_to_top_down(runtime, adapter, steps=3, dy_step=160)
                            continue
                else:
                    fish_confirm_streak = 0

                # 6. Coastline visual-servoing steering (pure pursuit along deep-water drop-off).
                coast = analyze_coastline(
                    frame,
                    ocean_side,
                    desired_offset_px=desired_offset_px,
                    ocean_mask=ocean,
                )

                if coast.ocean_ratio < 0.03 or coast.steer_err_x is None:
                    lost_coast_ticks += 1
                    if lost_coast_ticks >= 8:
                        walking = False
                        ocean_side = self._turn_around(
                            runtime, adapter, ocean_side, desired_offset_px=desired_offset_px
                        )
                        turnarounds += 1
                        lost_coast_ticks = 0
                        stall_ticks = 0
                        prev_motion_frame = None
                        continue
                    # Gently yaw back toward the expected ocean side to re-acquire shoreline.
                    search_dx = -130 if ocean_side == "left" else 130
                    relative_camera(runtime.controller, search_dx, 0)
                    runtime.sleep(0.10)
                    continue
                lost_coast_ticks = 0

                err_x = coast.steer_err_x
                if abs(err_x) > 215.0:
                    # Sharp bend (cape/bay): turn in place before walking forward.
                    if walking:
                        adapter._up(fwd_b)
                        walking = False
                    dx = int(max(-260, min(260, round(err_x * 0.40))))
                    relative_camera(runtime.controller, dx, 0)
                    last_err_x = err_x
                    prev_motion_frame = None
                    runtime.sleep(0.10)
                    continue

                if abs(err_x) > 28.0:
                    gain = 0.22 if (last_err_x * err_x < 0 and abs(last_err_x) < 180.0) else 0.30
                    dx = int(max(-145, min(145, round(err_x * gain))))
                    if abs(dx) >= 10:
                        relative_camera(runtime.controller, dx, 0)
                last_err_x = err_x

                # 7. Hold forward key to patrol along the shoreline.
                if not walking:
                    adapter._down(fwd_b)
                    walking = True
                    prev_motion_frame = frame
                    prev_motion_at = now
                    stall_ticks = 0

                # 8. Static-shore motion stall detection -> sidestep minor rocks or 180-deg turnaround.
                if now - prev_motion_at >= 0.32:
                    motion = coastal_scene_motion(prev_motion_frame, frame, ocean_mask=ocean)
                    prev_motion_frame = frame
                    prev_motion_at = now
                    if motion < 2.2 or (not coast.has_ahead_coast and motion < 3.4):
                        stall_ticks += 1
                    else:
                        stall_ticks = 0

                    if stall_ticks == 3:
                        # Minor obstacle / pebble: short inland sidestep + hop while continuing forward.
                        inland_b = right_b if ocean_side == "left" else left_b
                        adapter._down(inland_b)
                        try:
                            adapter.wait(0.40, restore=False)
                        finally:
                            adapter._up(inland_b)
                        adapter._down(jump_b)
                        try:
                            adapter.wait(0.06, restore=False)
                        finally:
                            adapter._up(jump_b)
                        prev_motion_frame = None
                    elif stall_ticks >= 6:
                        walking = False
                        ocean_side = self._turn_around(
                            runtime, adapter, ocean_side, desired_offset_px=desired_offset_px
                        )
                        turnarounds += 1
                        stall_ticks = 0
                        prev_motion_frame = None
                        continue

                runtime.sleep(0.08)
        finally:
            adapter.release()

        eat_note_end = f"，自动进食 {eats} 次" if eats > 0 else ""
        turn_note_end = f"，折返 {turnarounds} 次" if turnarounds > 0 else ""
        harvest_summary = format_harvest_summary(harvest_counts, catches)
        harvest_note = f"；渔获统计：{harvest_summary}" if harvest_summary else ""
        runtime.log(
            f"海岸巡逻自动钓鱼结束：共抛竿 {casts} 次，完成收竿 {catches} 次{turn_note_end}{eat_note_end}{harvest_note}。"
        )
        return True
