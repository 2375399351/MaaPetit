"""H-shaped 4-spot Galactic Bazaar bridge patrol auto-fishing for 《星布谷地》(Petit Planet).

Workflow (symmetric half-cycles forming an H-shaped loop around the arched canal bridge):
1. Startup & camera lock:
   - Auto-equip fishing rod via Tab tool wheel if needed.
   - Push camera pitch all the way down to maximum top-down angle (`最低视角`) so part of
     the arched purple-blue bridge deck stays visible in frame as a geometric reference.
   - Detect initial pose (bridge center, left corner spot, or right corner spot) so the user
     can start cleanly from the bridge entrance or any of the 4 corner spots.
2. Symmetric bank half-cycle (repeats identically on South bank and North bank):
   - Left Corner Spot (bridge deck anchored on right edge, `bridge_left_x ~ 875..960`):
     Walk flush to the white stone curb (`curb_water_y ~ 372+`), scan the canal with
     `detect_bazaar_canal_fish`, micro-slide along the curb if a fish sits near the far side,
     closed-loop aim the cast reticle until solid `hit` (`aim_and_cast_reticle`), reel in
     with red-line guard, and keep catching until all reachable fish at the spot are cleared.
   - Lateral Bank Crossing -> Right Corner Spot:
     Step back cleanly past the curved bridge railing & corner planter (`curb_water_y <= 300`),
     strafe right across the bridge entrance until the bridge deck anchors on the left edge
     (`bridge_right_x ~ 290..385`), walk flush to the stone curb, and clear all visible fish.
   - Bridge Crossing (the H crossbar) -> Opposite Bank:
     Step back from curb, center on the bridge entrance (`bridge_cx ~ 635`), align camera yaw
     perpendicular to the bridge axis, walk straight across the arched bridge deck while
     keeping centered, detect bridge exit (`bridge_bottom_only`), execute a visual-locked
     180-degree camera turn back onto the bridge entrance, and begin the mirror half-cycle.
3. Safety & stamina guards:
   - Reuse `FoodVision` zero-hunger auto-eat (`[Z]`), bag-full OCR stop guard, catch harvest
     OCR summary, and obstacle-dodge backsteps if multiplayer avatars/NPCs block the path.
"""
from __future__ import annotations

from collections import Counter
import math

from maa.custom_action import CustomAction

from bazaar_fishing_vision import (
    BAZAAR_RED_LINE_ROI,
    BazaarBridgeState,
    analyze_bazaar_bridge,
    bazaar_cast_ellipse_ratio,
    bazaar_scene_motion,
    detect_bazaar_bobber,
    detect_bazaar_canal_fish,
    segment_bazaar_canal,
)
from client_config import parse_custom_param
from coastal_vision import CoastalVision, FishShadow, aim_and_cast_reticle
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
    ensure_fishing_rod_equipped,
    extract_catch_name,
    format_harvest_summary,
    run_reel_loop,
)
from food_vision import FoodVision, VK_Z
from game_keys import Binding
from navigation.beacon_nav import VK_LSHIFT, _is_sprinting
from navigation.controller import ForegroundInput, relative_camera
from registration import agent_action
from task_control import task_time


_MAX_CATCHES_PER_SPOT = 8
_LSHIFT_BINDING = Binding("key", VK_LSHIFT)


@agent_action("maapetit.bazaar_bridge_fishing")
class BazaarBridgeFishingAction(CustomAction):
    """Autonomous H-shaped 4-spot fishing patrol around the Galactic Bazaar canal bridge."""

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
        if not food_vision.ready:
            return (True, 0, frame)
        food_st = food_vision.inspect(frame)
        if not (food_st.hud_visible and food_st.hunger_zero):
            return (True, 0, frame)

        adapter.release()
        if not auto_eat:
            runtime.log("检测到饥饿值为 0 且未开启自动吃食物，街市绕桥钓鱼安全停止。")
            return (False, 0, frame)
        if not food_st.food_configured:
            runtime.log("检测到饥饿值为 0，但快捷栏未配置食物，街市绕桥钓鱼安全停止。")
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
                runtime.log("连续 2 次按 Z 后饥饿值仍为 0（餐食已耗尽或处于冷却），街市绕桥钓鱼安全停止。")
        return (False, 0, latest)

    def _try_fallback_eat(
        self,
        runtime: Runtime,
        food_vision: FoodVision,
        ref_frame,
        *,
        auto_eat: bool,
        reason: str,
    ) -> tuple[bool, bool]:
        if not auto_eat:
            runtime.log(f"{reason}，街市绕桥钓鱼安全停止。")
            return (False, False)
        st_now = food_vision.inspect(ref_frame) if food_vision.ready else None
        if st_now is not None and st_now.hud_visible and not st_now.food_configured:
            runtime.log("检测到角色没有力气且快捷栏未配置食物，街市绕桥钓鱼安全停止。")
            return (False, False)
        runtime.press_key(VK_Z, post_delay=1.45)
        after_eat = runtime.capture()
        ate_ok = not self._is_zero_hunger(food_vision, after_eat)
        return (True, ate_ok)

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
        runtime.sleep(0.10)

    def _hold_key_timed(
        self,
        adapter: ForegroundInput,
        binding_name: str,
        seconds: float,
    ) -> None:
        if seconds <= 0.0:
            return
        adapter.check()
        b = adapter.bindings.get(binding_name)
        adapter._down(b)
        try:
            adapter.wait(seconds, restore=False)
        finally:
            adapter._up(b)

    def _set_sprint(
        self,
        adapter: ForegroundInput,
        frame,
        now_t: float,
        last_sprint_tap: float,
        *,
        want_sprint: bool,
    ) -> float:
        """Toggle LShift sprint on or off to match `want_sprint` using the bottom-right glow."""
        if (now_t - last_sprint_tap) < 1.2:
            return last_sprint_tap
        currently = _is_sprinting(frame)
        if currently == want_sprint:
            return last_sprint_tap
        adapter.check()
        adapter._down(_LSHIFT_BINDING)
        try:
            adapter.wait(0.04, restore=False)
        finally:
            adapter._up(_LSHIFT_BINDING)
        return now_t

    def _step_back_from_curb(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        *,
        target_curb_y: float = 300.0,
        target_bridge_by: int = 415,
        max_seconds: float = 1.05,
    ) -> BazaarBridgeState:
        """Back slightly away from the stone curb to clear curved bridge railings & corner planters."""
        adapter.release()
        back_b = adapter.bindings.get("backward")
        start = task_time.monotonic()
        prev_frame = runtime.capture()
        st = analyze_bazaar_bridge(prev_frame)
        if (st.curb_water_y is not None and st.curb_water_y <= target_curb_y) or (
            st.curb_water_y is None
            and st.bridge_bottom_y is not None
            and st.bridge_bottom_y <= target_bridge_by
        ):
            return st

        stall_ticks = 0
        adapter._down(back_b)
        try:
            while (task_time.monotonic() - start) < max_seconds and not runtime.stopped:
                adapter.check()
                runtime.sleep(0.08)
                frame = runtime.capture()
                st = analyze_bazaar_bridge(frame)
                elapsed = task_time.monotonic() - start
                if st.curb_water_y is not None and st.curb_water_y <= target_curb_y:
                    break
                if (
                    st.curb_water_y is None
                    and st.bridge_bottom_y is not None
                    and st.bridge_bottom_y <= target_bridge_by
                ):
                    break
                if elapsed >= 0.30:
                    motion = bazaar_scene_motion(prev_frame, frame)
                    if motion < 1.25:
                        stall_ticks += 1
                        if stall_ticks >= 4:
                            break
                    else:
                        stall_ticks = 0
                prev_frame = frame
        finally:
            adapter._up(back_b)
        runtime.sleep(0.08)
        return analyze_bazaar_bridge(runtime.capture())

    def _approach_curb(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        *,
        target_curb_y: float = 372.0,
        max_seconds: float = 1.35,
    ) -> BazaarBridgeState:
        """Walk gently forward up to the white stone curb so the character faces into the canal."""
        adapter.release()
        fwd_b = adapter.bindings.get("forward")
        start = task_time.monotonic()
        prev_frame = runtime.capture()
        st = analyze_bazaar_bridge(prev_frame)
        if st.curb_water_y is not None and st.curb_water_y >= target_curb_y:
            # Brief tap forward so character body turns squarely toward the canal after strafing.
            self._hold_key_timed(adapter, "forward", 0.14)
            runtime.sleep(0.08)
            return analyze_bazaar_bridge(runtime.capture())

        stall_ticks = 0
        adapter._down(fwd_b)
        try:
            while (task_time.monotonic() - start) < max_seconds and not runtime.stopped:
                adapter.check()
                runtime.sleep(0.08)
                frame = runtime.capture()
                st = analyze_bazaar_bridge(frame)
                elapsed = task_time.monotonic() - start
                if st.curb_water_y is not None and st.curb_water_y >= target_curb_y:
                    break
                if elapsed >= 0.28:
                    motion = bazaar_scene_motion(prev_frame, frame)
                    if motion < 1.15:
                        stall_ticks += 1
                        if stall_ticks >= 3:
                            break
                    else:
                        stall_ticks = 0
                prev_frame = frame
        finally:
            adapter._up(fwd_b)
        runtime.sleep(0.10)
        return analyze_bazaar_bridge(runtime.capture())

    def _align_yaw_to_bridge(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        *,
        center_bridge: bool = True,
        max_steps: int = 8,
    ) -> BazaarBridgeState:
        """Square up camera yaw using bridge stairs / canal pose across any position on the H-loop.

        When `center_bridge=True` (bridge entrance), squares both heading angle and bridge center.
        When `center_bridge=False` (left/right corner spots), squares only camera yaw (`pose_yaw_deg`)
        so lateral strafing and casting stay cleanly perpendicular to the canal & bridge.
        """
        adapter.release()
        st = analyze_bazaar_bridge(runtime.capture())
        for _ in range(max_steps):
            if runtime.stopped or not st.bridge_visible:
                break
            yaw_err = st.pose_yaw_deg
            err_cx = (st.bridge_cx - 635.0) if (center_bridge and st.bridge_cx is not None) else 0.0
            if abs(yaw_err) <= 4.5 and (not center_bridge or abs(err_cx) <= 50.0):
                break
            # Calm gain (~7.5 counts/deg, ~9.5 counts/deg actual camera scale) prevents overshoot.
            yaw_dx = int(max(-180, min(180, round(yaw_err * 7.5 + err_cx * 0.25))))
            if abs(yaw_dx) < 18:
                break
            adapter.check()
            relative_camera(runtime.controller, yaw_dx, 0)
            runtime.sleep(0.11)
            st = analyze_bazaar_bridge(runtime.capture())
        self._pitch_to_top_down(runtime, adapter, steps=2, dy_step=160)
        return analyze_bazaar_bridge(runtime.capture())

    def _acquire_bridge_startup(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
    ) -> tuple[bool, str]:
        """Locate the arched bridge at startup and infer initial pose (`center | left | right`)."""
        st = analyze_bazaar_bridge(runtime.capture())
        if not st.bridge_visible or st.bridge_area < 32000:
            # User may be facing slightly away from the bridge; sweep up to 360 deg to find it.
            for _ in range(18):
                if runtime.stopped:
                    return (False, "center")
                adapter.check()
                relative_camera(runtime.controller, 210, 0)
                runtime.sleep(0.10)
                st = analyze_bazaar_bridge(runtime.capture())
                if st.bridge_visible and st.bridge_area >= 40000 and st.bridge_cx is not None:
                    if 220 <= st.bridge_cx <= 1060:
                        break
            self._pitch_to_top_down(runtime, adapter, steps=3, dy_step=180)
            st = analyze_bazaar_bridge(runtime.capture())

        if not st.bridge_visible or st.bridge_area < 28000:
            return (False, "center")

        # Recognize if the user already started directly at one of the corner fishing spots.
        if (
            st.bridge_left_x is not None
            and st.bridge_left_x >= 760
            and st.water_left_ratio >= 0.35
        ):
            return (True, "left")
        if (
            st.bridge_right_x is not None
            and st.bridge_right_x <= 460
            and st.water_right_ratio >= 0.35
        ):
            return (True, "right")
        return (True, "center")

    def _strafe_to_bridge_anchor(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        target: str,
        *,
        max_seconds: float = 7.5,
    ) -> bool:
        """Closed-loop horizontal strafe using the visible bridge deck as geometric reference.

        Uses two-speed approach (LShift sprint while far, automatic brake to walk speed within
        180 px of the target band) and strictly consistent band bounds so it never oscillates
        left-right around the destination.

        Targets:
        - `"left"`: Left corner spot (`bridge_left_x in [820, 1040]`, bridge on right ~28%).
        - `"right"`: Right corner spot (`bridge_right_x in [220, 450]`, bridge on left ~28%).
        - `"center"`: Bridge entrance center (`bridge_cx in [545, 725]`).
        """
        adapter.release()
        st = analyze_bazaar_bridge(runtime.capture())

        def _is_reached(s: BazaarBridgeState) -> bool:
            if not s.bridge_visible:
                return False
            if target == "left":
                return s.bridge_left_x is not None and 820 <= s.bridge_left_x <= 1040
            if target == "right":
                return s.bridge_right_x is not None and 220 <= s.bridge_right_x <= 450
            return s.bridge_cx is not None and 545.0 <= s.bridge_cx <= 725.0

        def _dist_to_band(s: BazaarBridgeState) -> float:
            if not s.bridge_visible:
                return 400.0
            if target == "left" and s.bridge_left_x is not None:
                if s.bridge_left_x < 820:
                    return float(820 - s.bridge_left_x)
                if s.bridge_left_x > 1040:
                    return float(s.bridge_left_x - 1040)
                return 0.0
            if target == "right" and s.bridge_right_x is not None:
                if s.bridge_right_x > 450:
                    return float(s.bridge_right_x - 450)
                if s.bridge_right_x < 220:
                    return float(220 - s.bridge_right_x)
                return 0.0
            if s.bridge_cx is not None:
                if s.bridge_cx > 725.0:
                    return float(s.bridge_cx - 725.0)
                if s.bridge_cx < 545.0:
                    return float(545.0 - s.bridge_cx)
                return 0.0
            return 400.0

        def _choose_dir(s: BazaarBridgeState) -> str | None:
            if _is_reached(s):
                return None
            if target == "left":
                if s.bridge_visible and s.bridge_left_x is not None:
                    return "left" if s.bridge_left_x < 820 else "right"
                return "right"
            if target == "right":
                if s.bridge_visible and s.bridge_right_x is not None:
                    return "right" if s.bridge_right_x > 450 else "left"
                return "left"
            if s.bridge_visible and s.bridge_cx is not None:
                return "right" if s.bridge_cx > 725.0 else "left"
            return "right" if s.water_left_ratio > s.water_right_ratio else "left"

        if _is_reached(st):
            return True

        start = task_time.monotonic()
        active_dir: str | None = None
        active_b = None
        prev_frame = runtime.capture()
        stall_ticks = 0
        lost_bridge_ticks = 0
        dodges = 0
        dir_flips = 0
        last_yaw_corr_at = start
        last_sprint_tap = 0.0

        try:
            while (task_time.monotonic() - start) < max_seconds and not runtime.stopped:
                adapter.check()
                frame = runtime.capture()
                st = analyze_bazaar_bridge(frame)
                now_s = task_time.monotonic()
                if not st.bridge_visible:
                    lost_bridge_ticks += 1
                    if lost_bridge_ticks >= 7:
                        break
                else:
                    lost_bridge_ticks = 0

                # Continuous gentle yaw calibration during strafing so camera stays parallel
                # to the bridge/curb and lateral movement never runs crooked into obstacles.
                if (
                    st.bridge_visible
                    and abs(st.pose_yaw_deg) > 6.5
                    and (now_s - last_yaw_corr_at) >= 0.30
                ):
                    yaw_nudge = int(max(-110, min(110, round(st.pose_yaw_deg * 6.5))))
                    if abs(yaw_nudge) >= 18:
                        relative_camera(runtime.controller, yaw_nudge, 0)
                        last_yaw_corr_at = now_s

                desired = _choose_dir(st)
                if desired is None:
                    return True

                dist = _dist_to_band(st)
                if desired != active_dir:
                    if active_b is not None:
                        adapter._up(active_b)
                        active_b = None
                        dir_flips += 1
                    # After overshooting once, disable sprint and step cleanly with short walk taps.
                    if dir_flips >= 1:
                        last_sprint_tap = self._set_sprint(
                            adapter, frame, now_s, last_sprint_tap, want_sprint=False
                        )
                        self._hold_key_timed(adapter, desired, 0.12)
                        active_dir = None
                        runtime.sleep(0.06)
                        continue
                    active_dir = desired
                    active_b = adapter.bindings.get(active_dir)
                    adapter._down(active_b)
                    stall_ticks = 0
                    prev_frame = frame
                    runtime.sleep(0.06)
                    continue

                # Two-speed control: sprint while far (>220 px), brake to walk speed when near (<=180 px).
                if (now_s - start) >= 0.14:
                    if dist > 220.0 and dir_flips == 0:
                        last_sprint_tap = self._set_sprint(
                            adapter, frame, now_s, last_sprint_tap, want_sprint=True
                        )
                    elif dist <= 180.0:
                        last_sprint_tap = self._set_sprint(
                            adapter, frame, now_s, last_sprint_tap, want_sprint=False
                        )

                runtime.sleep(0.045 if dist <= 200.0 else 0.08)
                motion = bazaar_scene_motion(prev_frame, frame)
                prev_frame = frame
                if motion < 1.30:
                    stall_ticks += 1
                    if stall_ticks >= 4:
                        if active_b is not None:
                            adapter._up(active_b)
                            active_b = None
                            active_dir = None
                        stall_ticks = 0
                        dodges += 1
                        if dodges > 2:
                            break
                        # Back away slightly to clear bridge railing, corner planter, or NPC.
                        self._hold_key_timed(adapter, "backward", 0.36)
                else:
                    stall_ticks = 0
        finally:
            if active_b is not None:
                adapter._up(active_b)

        runtime.sleep(0.08)
        return _is_reached(analyze_bazaar_bridge(runtime.capture()))

    def _move_to_corner_spot(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        side: str,
    ) -> bool:
        """Move cleanly to `"left"` or `"right"` canal corner spot with bridge in view."""
        self._step_back_from_curb(runtime, adapter)
        if runtime.stopped:
            return False
        ok = self._strafe_to_bridge_anchor(runtime, adapter, side)
        if runtime.stopped:
            return False
        if not ok:
            # If the bridge is still visible (e.g. spent time squaring yaw during strafe),
            # square yaw once and give one brief finish-up strafe before giving up.
            st_retry = analyze_bazaar_bridge(runtime.capture())
            if st_retry.bridge_visible:
                self._align_yaw_to_bridge(runtime, adapter, center_bridge=False, max_steps=5)
                if runtime.stopped:
                    return False
                ok = self._strafe_to_bridge_anchor(runtime, adapter, side, max_seconds=3.0)
                if runtime.stopped:
                    return False
            if not ok:
                return False
        self._approach_curb(runtime, adapter)
        if runtime.stopped:
            return False
        # Square camera yaw cleanly to the canal/bridge pose at the corner spot.
        self._align_yaw_to_bridge(runtime, adapter, center_bridge=False, max_steps=5)
        if runtime.stopped:
            return False
        # Minor post-approach correction if walking to the curved curb nudged us slightly sideways.
        st = analyze_bazaar_bridge(runtime.capture())
        if side == "left" and st.bridge_visible and st.bridge_left_x is not None and st.bridge_left_x < 810:
            self._hold_key_timed(adapter, "left", 0.22)
            self._hold_key_timed(adapter, "forward", 0.16)
        elif side == "right" and st.bridge_visible and st.bridge_right_x is not None and st.bridge_right_x > 450:
            self._hold_key_timed(adapter, "right", 0.22)
            self._hold_key_timed(adapter, "forward", 0.16)
        self._pitch_to_top_down(runtime, adapter, steps=2, dy_step=160)
        return True

    def _micro_slide_for_fish(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        side: str,
        fish: FishShadow,
    ) -> None:
        """Take a tiny curb-side slide to center a far-lateral canal fish while preserving bridge anchor."""
        offset_x = fish.cx - 640.0
        if abs(offset_x) <= 165.0:
            return
        st = analyze_bazaar_bridge(runtime.capture())
        if not st.bridge_visible:
            return

        if offset_x < -165.0:
            # Fish is far left -> slide left only if bridge won't leave the right reference band.
            if side == "left" and st.bridge_left_x is not None and st.bridge_left_x >= 1030:
                return
            if side == "right" and st.bridge_right_x is not None and st.bridge_right_x >= 445:
                return
            dur = min(0.48, max(0.18, abs(offset_x) / 860.0))
            self._hold_key_timed(adapter, "left", dur)
        else:
            # Fish is far right -> slide right only if bridge won't leave the left reference band.
            if side == "right" and st.bridge_right_x is not None and st.bridge_right_x <= 215:
                return
            if side == "left" and st.bridge_left_x is not None and st.bridge_left_x <= 820:
                return
            dur = min(0.48, max(0.18, abs(offset_x) / 860.0))
            self._hold_key_timed(adapter, "right", dur)

        # Tap forward against the curb so the character squares back up facing the canal.
        self._hold_key_timed(adapter, "forward", 0.16)
        runtime.sleep(0.10)

    def _cross_bridge_and_turn_180(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
    ) -> bool:
        """Return to bridge center, walk straight across the arched bridge, and turn 180 deg."""
        self._step_back_from_curb(runtime, adapter)
        if runtime.stopped:
            return False
        self._strafe_to_bridge_anchor(runtime, adapter, "center")
        if runtime.stopped:
            return False
        self._align_yaw_to_bridge(runtime, adapter)
        if runtime.stopped:
            return False

        # Walk straight across the arched bridge deck with LShift sprint + damped lateral centering.
        fwd_b = adapter.bindings.get("forward")
        start = task_time.monotonic()
        max_cross_s = 3.8
        saw_on_bridge = False
        stall_ticks = 0
        dodge_side = "left"
        last_corr_at = start
        last_sprint_tap = 0.0
        prev_frame = runtime.capture()

        adapter._down(fwd_b)
        try:
            while (task_time.monotonic() - start) < max_cross_s and not runtime.stopped:
                adapter.check()
                runtime.sleep(0.08)
                frame = runtime.capture()
                st = analyze_bazaar_bridge(frame)
                now_c = task_time.monotonic()
                elapsed = now_c - start

                # Sprint on the first half of the bridge, then brake to walk speed before the
                # exit stairs so sprint inertia never slides us too far out toward the cafe.
                if elapsed >= 0.14:
                    want_sp = not (saw_on_bridge and elapsed >= 1.15)
                    last_sprint_tap = self._set_sprint(
                        adapter, frame, now_c, last_sprint_tap, want_sprint=want_sp
                    )

                if st.on_bridge:
                    saw_on_bridge = True

                # Stop as soon as the bridge deck drops behind the player (top_y >= 370 or
                # bridge_visible=False) and upper canal water vanishes so we halt cleanly on the
                # flat terrace right off the exit stairs without marching into the cafe building.
                bridge_behind = (
                    st.bridge_bottom_only
                    or (not st.bridge_visible)
                    or (st.bridge_top_y is not None and st.bridge_top_y >= 370)
                )
                no_upper_water = st.water_left_ratio < 0.04 and st.water_right_ratio < 0.04
                if (saw_on_bridge or elapsed >= 1.0) and bridge_behind and no_upper_water:
                    break

                # Gentle rate-limited lateral centering while on the bridge (never over-steers).
                if (
                    st.bridge_visible
                    and st.bridge_cx is not None
                    and (now_c - last_corr_at) >= 0.28
                ):
                    err_x = st.bridge_cx - 640.0
                    if abs(err_x) > 55.0:
                        yaw_corr = int(max(-85, min(85, round(err_x * 0.22))))
                        if abs(yaw_corr) >= 16:
                            relative_camera(runtime.controller, yaw_corr, 0)
                            last_corr_at = now_c

                # Stall guard for NPCs / players standing on the bridge steps (e.g. plaza rabbit NPC).
                if elapsed >= 0.45:
                    motion = bazaar_scene_motion(prev_frame, frame)
                    if motion < 1.35:
                        stall_ticks += 1
                        if stall_ticks >= 4:
                            adapter._up(fwd_b)
                            self._hold_key_timed(adapter, dodge_side, 0.30)
                            dodge_side = "right" if dodge_side == "left" else "left"
                            stall_ticks = 0
                            adapter._down(fwd_b)
                    else:
                        stall_ticks = 0
                prev_frame = frame
        finally:
            adapter._up(fwd_b)

        if runtime.stopped:
            return False

        # Phase 1: Pure in-place 180-deg camera turn (NEVER press W/A/S/D while rotating!).
        # Lock ONLY once the bridge sweeps all the way into screen center (`460 <= cx <= 710`)
        # with canal water visible on BOTH sides (`>= 0.05`) and near-level pose (`|yaw| <= 20`).
        def _is_true_bridge_front(s: BazaarBridgeState) -> bool:
            return (
                s.bridge_visible
                and s.bridge_area >= 30000
                and s.bridge_cx is not None
                and 460.0 <= s.bridge_cx <= 710.0
                and s.water_left_ratio >= 0.05
                and s.water_right_ratio >= 0.05
                and abs(s.pose_yaw_deg) <= 20.0
            )

        runtime.sleep(0.08)
        # Sweep past the first ~110-130 deg rapidly before scanning for the 180-deg bridge front.
        for _ in range(7):
            if runtime.stopped:
                return False
            adapter.check()
            relative_camera(runtime.controller, 210, 0)
            runtime.sleep(0.045)

        locked = False
        squish_angle_seen = False
        for _ in range(36):
            if runtime.stopped:
                return False
            adapter.check()
            frame = runtime.capture()
            st = analyze_bazaar_bridge(frame)
            if _is_true_bridge_front(st):
                locked = True
                break
            # Track ONLY genuine building-squished camera frames (zero bridge/water visible below
            # y=85, with purple bridge rail peeking strictly at the very top edge). Never move
            # forward mid-turn when the normal bridge is already visible!
            if (
                not squish_angle_seen
                and not st.bridge_visible
                and st.water_left_ratio < 0.03
                and st.water_right_ratio < 0.03
                and st.top_edge_bridge_px >= 2500
                and st.top_edge_bridge_cx is not None
                and 460.0 <= st.top_edge_bridge_cx <= 780.0
            ):
                squish_angle_seen = True
                err_top = st.top_edge_bridge_cx - 640.0
                if abs(err_top) > 55.0:
                    relative_camera(
                        runtime.controller,
                        int(max(-150, min(150, round(err_top * 0.25)))),
                        0,
                    )
                    runtime.sleep(0.08)
                self._hold_key_timed(adapter, "forward", 0.55)
                self._pitch_to_top_down(runtime, adapter, steps=3, dy_step=180)
                st_after = analyze_bazaar_bridge(runtime.capture())
                if _is_true_bridge_front(st_after):
                    locked = True
                    break
            relative_camera(runtime.controller, 95, 0)
            runtime.sleep(0.06)

        # Phase 2: After completing the 180-deg turn, square yaw and adjust distance to entrance.
        self._pitch_to_top_down(runtime, adapter, steps=3, dy_step=180)
        if locked:
            st = self._align_yaw_to_bridge(runtime, adapter, center_bridge=True)
            if st.bridge_visible and st.bridge_bottom_y is not None:
                if st.bridge_bottom_y < 355:
                    # Slightly far out on the plaza -> walk gently forward to entrance range.
                    fwd_start = task_time.monotonic()
                    adapter._down(fwd_b)
                    try:
                        while (task_time.monotonic() - fwd_start) < 1.6 and not runtime.stopped:
                            runtime.sleep(0.08)
                            st = analyze_bazaar_bridge(runtime.capture())
                            if not st.bridge_visible or (
                                st.bridge_bottom_y is not None and st.bridge_bottom_y >= 380
                            ):
                                break
                    finally:
                        adapter._up(fwd_b)
                    self._align_yaw_to_bridge(runtime, adapter, center_bridge=True)
                elif st.bridge_bottom_y > 490:
                    # Slightly too close to the stairs -> back cleanly to standard entrance range.
                    self._step_back_from_curb(runtime, adapter, target_bridge_by=425, max_seconds=0.9)
                    self._align_yaw_to_bridge(runtime, adapter, center_bridge=True)
        return locked

    def _finish_cast_and_reel(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        vision: FishingVision,
        detector: DialogueDetector,
        food_vision: FoodVision,
        *,
        active_side: str,
        bite_timeout: float,
        reel_timeout: float,
        auto_eat: bool,
        record_harvest: bool,
        harvest_counts: Counter[str],
        cast_idx: int,
        drop_xy: tuple[int, int] | None = None,
    ) -> tuple[str, int]:
        """Confirm cast, wait for golden hook bite, reel in, and dismiss catch dialogue."""
        eats_added = 0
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
            cont, ate_ok = self._try_fallback_eat(
                runtime,
                food_vision,
                check_frame,
                auto_eat=auto_eat,
                reason="检测到角色没有力气无法抛竿",
            )
            if not cont:
                return ("stop", eats_added)
            if ate_ok:
                eats_added += 1
            return ("miss", eats_added)

        if not cast_confirmed:
            if runtime.find_text(REJECT_CAST_KEYWORDS, roi=CENTER_TOAST_ROI, frame=check_frame) is not None:
                runtime.log("本次抛竿提示距离水面过远，重新扫描运河鱼影。", detail=True)
            else:
                runtime.log(f"第 {cast_idx} 次抛竿未确认入水，继续巡逻。", detail=True)
            runtime.sleep(0.45)
            return ("miss", eats_added)

        bite_deadline = task_time.monotonic() + bite_timeout
        bite_start = task_time.monotonic()
        bite_hit: BiteHit | None = None
        early_dialogue = False
        cast_cancelled = False
        cancelled_by_stamina = False
        escaped_retract = False
        tab_return_streak = 0
        never_close_streak = 0
        swimming_away_streak = 0
        late_empty_streak = 0
        min_fish_bobber_dist = 999.0
        prev_nearest_d: float | None = None
        last_escape_check_at = bite_start
        frame = check_frame

        while task_time.monotonic() < bite_deadline and not runtime.stopped:
            frame = runtime.capture()
            now_b = task_time.monotonic()
            hit = vision.detect_bite(frame)
            if hit is not None:
                bite_hit = hit
                break
            if detector.detect(frame) is not None:
                early_dialogue = True
                break
            if vision.tool_tab_ready and (now_b - bite_start) >= 1.8:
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

            # Real-time fish escape detection anchored to the actual floating red-white bobber
            # on the post-cast normal top-down frame (avoids 1.7x aim-zoom coordinate mismatch).
            # Crucially distinguishes a fish diving under the bobber's white nibble splash
            # (sudden disappearance from < 105 px) from a genuinely missed or escaped fish:
            # 1. Missed cast (fish never came within 110 px): retract fast at ~4.5s once 5 checks
            #    confirm nearest fish stays > 130 px away from the calm floating bobber.
            # 2. Tracked escape (fish smoothly swims away from < 115 px past 135 px without
            #    vanishing under splash): retract after 4 consecutive outward ticks (~1.0s).
            # 3. Late empty fallback (>= 8.5s): retract if no fish remains within 135 px.
            elapsed_b = now_b - bite_start
            if elapsed_b >= 2.8 and (now_b - last_escape_check_at) >= 0.25:
                last_escape_check_at = now_b
                water_b = segment_bazaar_canal(frame)
                bobber_xy = detect_bazaar_bobber(frame, water_mask=water_b)
                if bobber_xy is not None:
                    bx, by = bobber_xy
                    live_fish = [
                        f
                        for f in detect_bazaar_canal_fish(
                            frame, water_mask=water_b, active_side=active_side
                        )
                        if f.area_px >= 140
                    ]
                    nearest_d = (
                        min(math.hypot(f.cx - bx, f.cy - by) for f in live_fish)
                        if live_fish
                        else 999.0
                    )
                    if nearest_d < min_fish_bobber_dist:
                        min_fish_bobber_dist = nearest_d

                    # Case 1: cast landed far from all fish (never attracted within 110 px).
                    if min_fish_bobber_dist > 110.0 and nearest_d > 130.0:
                        never_close_streak += 1
                    else:
                        never_close_streak = 0

                    # Case 2: fish was close and visibly swam outward (ignore sudden splash vanish).
                    smooth_outward = (
                        nearest_d < 500.0
                        and prev_nearest_d is not None
                        and abs(nearest_d - prev_nearest_d) <= 75.0
                        and min_fish_bobber_dist <= 115.0
                        and nearest_d > 135.0
                        and (nearest_d - min_fish_bobber_dist) >= 32.0
                    )
                    if smooth_outward:
                        swimming_away_streak += 1
                    else:
                        swimming_away_streak = 0

                    # Case 3: late fallback after normal bite window (~8.5s).
                    if elapsed_b >= 8.5 and nearest_d > 135.0:
                        late_empty_streak += 1
                    else:
                        late_empty_streak = 0

                    if nearest_d < 500.0:
                        prev_nearest_d = nearest_d

                    if (
                        never_close_streak >= 5
                        or swimming_away_streak >= 4
                        or late_empty_streak >= 4
                    ):
                        escaped_retract = True
                        break

            runtime.sleep(0.06)

        if runtime.stopped:
            return ("stopped", eats_added)

        if cast_cancelled:
            if cancelled_by_stamina:
                cont, ate_ok = self._try_fallback_eat(
                    runtime,
                    food_vision,
                    frame,
                    auto_eat=auto_eat,
                    reason="检测到角色没有力气导致抛竿中断",
                )
                if not cont:
                    return ("stop", eats_added)
                if ate_ok:
                    eats_added += 1
            return ("miss", eats_added)

        if bite_hit is None and not early_dialogue:
            if escaped_retract:
                runtime.log(f"第 {cast_idx} 竿落点附近鱼影已游走，提前收竿重寻。", detail=True)
            else:
                runtime.log(f"第 {cast_idx} 竿等待 {bite_timeout:.0f}s 未咬钩，收竿重寻。", detail=True)
            adapter.click_mouse(0, seconds=0.08)
            runtime.sleep(0.95)
            return ("escaped" if escaped_retract else "miss", eats_added)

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
                red_line_bounds=BAZAAR_RED_LINE_ROI,
            )
            reel_outcome = reel_result.outcome
            red_pauses = reel_result.red_events
            if reel_result.dialogue_frame is not None:
                dialogue_catch_frame = reel_result.dialogue_frame

        if runtime.stopped or reel_outcome == "stopped":
            return ("stopped", eats_added)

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

        runtime.log(f"第 {cast_idx} 竿收线未完成（{reel_outcome}），继续扫描。", detail=True)
        return ("miss", eats_added)

    def _fish_current_spot(
        self,
        runtime: Runtime,
        adapter: ForegroundInput,
        coastal_vision: CoastalVision,
        fishing_vision: FishingVision,
        detector: DialogueDetector,
        food_vision: FoodVision,
        *,
        side: str,
        spot_label: str,
        max_catches: int,
        catches: int,
        casts: int,
        bite_timeout: float,
        reel_timeout: float,
        auto_eat: bool,
        record_harvest: bool,
        harvest_counts: Counter[str],
    ) -> tuple[str, int, int, int]:
        """Clear all reachable fish at the current bridge corner spot.

        Returns `(status, catches_added, casts_added, eats_added)` where status is
        `"done" | "stop" | "stopped"`.
        """
        catches_added = 0
        casts_added = 0
        eats_added = 0
        skip_zones: list[tuple[float, float, float]] = []
        consecutive_misses = 0

        while not runtime.stopped:
            if max_catches > 0 and (catches + catches_added) >= max_catches:
                return ("stop", catches_added, casts_added, eats_added)
            if catches_added >= _MAX_CATCHES_PER_SPOT:
                runtime.log(f"{spot_label}已连钓 {catches_added} 条，前往下一个桥角点位。", detail=True)
                return ("done", catches_added, casts_added, eats_added)

            adapter.check()
            frame = runtime.capture()
            if runtime.find_text(BAG_FULL_KEYWORDS, frame=frame) is not None:
                runtime.log("检测到背包已满或钓具状态提示，街市绕桥钓鱼安全停止。")
                return ("stop", catches_added, casts_added, eats_added)

            if detector.detect(frame) is not None:
                runtime.press_key("skip", post_delay=0.45)
                continue

            can_cont, eat_inc, frame = self._ensure_stamina(
                runtime, adapter, food_vision, frame, auto_eat=auto_eat
            )
            eats_added += eat_inc
            if not can_cont:
                return ("stop", catches_added, casts_added, eats_added)

            # Confirm fish persistence across two short frames to ignore transient water ripples.
            now_t = task_time.monotonic()
            skip_zones = [(sx, sy, exp) for sx, sy, exp in skip_zones if exp > now_t]
            fishes1 = detect_bazaar_canal_fish(frame, active_side=side)
            if not fishes1:
                runtime.sleep(0.22)
                fishes1 = detect_bazaar_canal_fish(runtime.capture(), active_side=side)

            # Only target fish in the reachable near half of the canal (skip far-half fish whose
            # vertical distance alone exceeds the calibrated cast arc — crossing the bridge puts
            # them right in front of our feet on the opposite bank).
            def _depth_reachable(fish: FishShadow) -> bool:
                return bazaar_cast_ellipse_ratio(640.0, fish.cy) <= 1.12

            candidates = [
                f
                for f in fishes1
                if _depth_reachable(f)
                and f.dist_to_player <= 540.0
                and not any(math.hypot(f.cx - sx, f.cy - sy) <= 75.0 for sx, sy, _ in skip_zones)
            ]
            # Sort inside-arc fish first, then laterally reachable fish closest to cast center.
            candidates.sort(
                key=lambda f: (
                    0 if f.is_gold else 1,
                    0 if bazaar_cast_ellipse_ratio(f.cx, f.cy) <= 1.05 else 1,
                    bazaar_cast_ellipse_ratio(f.cx, f.cy),
                )
            )
            if not candidates:
                runtime.log(f"{spot_label}当前近半河道无可抛竿鱼影，切换下一个点位。", detail=True)
                return ("done", catches_added, casts_added, eats_added)

            target = candidates[0]
            # Micro-slide along the stone curb if the fish lies near/outside the lateral edge of
            # the cast ellipse, then refresh target coordinates before holding LMB.
            if bazaar_cast_ellipse_ratio(target.cx, target.cy) > 0.95 and abs(target.cx - 640.0) > 165.0:
                self._micro_slide_for_fish(runtime, adapter, side, target)
                if runtime.stopped:
                    return ("stopped", catches_added, casts_added, eats_added)
                refreshed = detect_bazaar_canal_fish(runtime.capture(), active_side=side)
                refreshed = [
                    f
                    for f in refreshed
                    if _depth_reachable(f)
                    and bazaar_cast_ellipse_ratio(f.cx, f.cy) <= 1.14
                    and not any(math.hypot(f.cx - sx, f.cy - sy) <= 75.0 for sx, sy, _ in skip_zones)
                ]
                if not refreshed:
                    continue
                target = refreshed[0]
            elif bazaar_cast_ellipse_ratio(target.cx, target.cy) > 1.14:
                # Still outside the calibrated cast arc -> leave for opposite bank.
                skip_zones.append((target.cx, target.cy, task_time.monotonic() + 10.0))
                continue

            gold_tag = "金边高品质" if target.is_gold else ""
            runtime.log(
                f"{spot_label}锁定{gold_tag}运河鱼影（{int(target.cx)},{int(target.cy)}，面积 {target.area_px}），精准抛竿瞄准中……",
                detail=True,
            )
            aim_res = aim_and_cast_reticle(
                runtime,
                adapter,
                coastal_vision,
                fishing_vision,
                mode="strict",
                initial_target=target,
                ocean_side=side,
                fish_detector=lambda f, s=side: detect_bazaar_canal_fish(f, active_side=s),
                cancel_direction="down",
            )
            if aim_res.status == "stopped" or runtime.stopped:
                return ("stopped", catches_added, casts_added, eats_added)
            if aim_res.status == "stamina":
                cont, ate_ok = self._try_fallback_eat(
                    runtime,
                    food_vision,
                    aim_res.frame,
                    auto_eat=auto_eat,
                    reason="抛竿时检测到角色没有力气",
                )
                if not cont:
                    return ("stop", catches_added, casts_added, eats_added)
                if ate_ok:
                    eats_added += 1
                continue
            if aim_res.status == "cancelled":
                skip_zones.append((target.cx, target.cy, task_time.monotonic() + 7.5))
                consecutive_misses += 1
                runtime.sleep(0.35)
                if consecutive_misses >= 3:
                    return ("done", catches_added, casts_added, eats_added)
                continue

            casts_added += 1
            outcome, eat_inc = self._finish_cast_and_reel(
                runtime,
                adapter,
                fishing_vision,
                detector,
                food_vision,
                active_side=side,
                bite_timeout=bite_timeout,
                reel_timeout=reel_timeout,
                auto_eat=auto_eat,
                record_harvest=record_harvest,
                harvest_counts=harvest_counts,
                cast_idx=casts + casts_added,
                drop_xy=aim_res.drop_xy,
            )
            eats_added += eat_inc
            if outcome == "stopped" or runtime.stopped:
                return ("stopped", catches_added, casts_added, eats_added)
            if outcome == "stop":
                return ("stop", catches_added, casts_added, eats_added)
            if outcome == "caught":
                catches_added += 1
                consecutive_misses = 0
            else:
                consecutive_misses += 1
                if consecutive_misses >= 3:
                    return ("done", catches_added, casts_added, eats_added)

            # Restore top-down pitch after catch animation before scanning for the next fish.
            runtime.sleep(0.35)
            self._pitch_to_top_down(runtime, adapter, steps=3, dy_step=160)

        return ("stopped", catches_added, casts_added, eats_added)

    def run(self, context, argv):
        runtime = Runtime(context)
        fishing_vision = FishingVision()
        coastal_vision = CoastalVision()
        detector = DialogueDetector()
        food_vision = FoodVision()
        adapter = runtime._foreground_input()

        params = parse_custom_param(argv.custom_action_param)
        max_catches = max(0, min(500, int(params.get("max_catches", 0))))
        bite_timeout = max(8.0, min(40.0, float(params.get("bite_timeout", 18.0))))
        reel_timeout = max(15.0, min(60.0, float(params.get("reel_timeout", 45.0))))
        auto_eat = bool(params.get("auto_eat", True))
        record_harvest = bool(params.get("record_harvest", True))

        if not fishing_vision.bite_ready:
            runtime.log("缺少咬钩图标模板 resource/image/fishing/bite_icon.png，无法启动街市绕桥钓鱼。")
            return False
        if not coastal_vision.reticle_ready:
            runtime.log("缺少抛竿落点模板 resource/image/fishing/cast_bobber_*.png，无法启动街市绕桥钓鱼。")
            return False

        target_note = "无限循环" if max_catches == 0 else f"目标 {max_catches} 条"
        eat_note = " + 零饥饿自动吃食物" if (auto_eat and food_vision.ready) else ""
        runtime.log(f"开始星空街市绕桥自动钓鱼（{target_note}，最低视角 H 形四点位循环 + 运河专属精准抛竿{eat_note}）……")

        casts = 0
        catches = 0
        eats = 0
        crossings = 0
        harvest_counts: Counter[str] = Counter()
        bank_idx = 0

        try:
            if not ensure_fishing_rod_equipped(runtime, adapter, fishing_vision):
                return False
            if runtime.stopped:
                return False

            self._pitch_to_top_down(runtime, adapter, steps=7, dy_step=200)
            if runtime.stopped:
                return False

            found_bridge, start_pose = self._acquire_bridge_startup(runtime, adapter)
            if runtime.stopped:
                return False
            if not found_bridge:
                runtime.log("未在视野中识别到星空街市蓝金色拱桥，请站在拱桥入口或桥角石沿附近后重试。")
                return False

            pose_cn = {"center": "桥口正中", "left": "左桥角点位", "right": "右桥角点位"}.get(start_pose, "桥口")
            runtime.log(f"已锁定最低俯视视角与拱桥参照（初始位置：{pose_cn}），开始 H 形四点位循环钓鱼。", detail=True)
            # Align initial camera yaw cleanly to the bridge/canal before moving.
            self._align_yaw_to_bridge(
                runtime, adapter, center_bridge=(start_pose == "center"), max_steps=6
            )

            first_bank = True
            while not runtime.stopped:
                if max_catches > 0 and catches >= max_catches:
                    break

                bank_tag = "A 岸" if (bank_idx % 2 == 0) else "B 岸"
                skip_left = first_bank and start_pose == "right"
                already_at_left = first_bank and start_pose == "left"
                already_at_right = first_bank and start_pose == "right"
                first_bank = False

                # 1. Left corner spot on current bank.
                if not skip_left:
                    if not already_at_left:
                        runtime.log(f"前往 {bank_tag}左桥角钓点（保留右侧桥面参照）……", detail=True)
                        moved_l = self._move_to_corner_spot(runtime, adapter, "left")
                        if runtime.stopped:
                            return False
                        if not moved_l:
                            runtime.log(f"前往 {bank_tag}左桥角时丢失拱桥参照，街市绕桥钓鱼安全停止。")
                            break
                    else:
                        self._approach_curb(runtime, adapter)
                    status, c_add, cast_add, eat_add = self._fish_current_spot(
                        runtime,
                        adapter,
                        coastal_vision,
                        fishing_vision,
                        detector,
                        food_vision,
                        side="left",
                        spot_label=f"{bank_tag}左角",
                        max_catches=max_catches,
                        catches=catches,
                        casts=casts,
                        bite_timeout=bite_timeout,
                        reel_timeout=reel_timeout,
                        auto_eat=auto_eat,
                        record_harvest=record_harvest,
                        harvest_counts=harvest_counts,
                    )
                    catches += c_add
                    casts += cast_add
                    eats += eat_add
                    if status == "stopped":
                        return False
                    if status == "stop":
                        break

                # 2. Right corner spot on current bank.
                if not already_at_right:
                    runtime.log(f"前往 {bank_tag}右桥角钓点（保留左侧桥面参照）……", detail=True)
                    moved_r = self._move_to_corner_spot(runtime, adapter, "right")
                    if runtime.stopped:
                        return False
                    if not moved_r:
                        runtime.log(f"前往 {bank_tag}右桥角时丢失拱桥参照，街市绕桥钓鱼安全停止。")
                        break
                else:
                    self._approach_curb(runtime, adapter)
                status, c_add, cast_add, eat_add = self._fish_current_spot(
                    runtime,
                    adapter,
                    coastal_vision,
                    fishing_vision,
                    detector,
                    food_vision,
                    side="right",
                    spot_label=f"{bank_tag}右角",
                    max_catches=max_catches,
                    catches=catches,
                    casts=casts,
                    bite_timeout=bite_timeout,
                    reel_timeout=reel_timeout,
                    auto_eat=auto_eat,
                    record_harvest=record_harvest,
                    harvest_counts=harvest_counts,
                )
                catches += c_add
                casts += cast_add
                eats += eat_add
                if status == "stopped":
                    return False
                if status == "stop":
                    break

                # 3. Cross arched bridge (H crossbar) & 180-deg turn to mirror bank.
                runtime.log(f"{bank_tag}两侧已巡检完毕，回桥口过桥前往对岸……", detail=True)
                crossed_ok = self._cross_bridge_and_turn_180(runtime, adapter)
                if runtime.stopped:
                    return False
                if not crossed_ok:
                    runtime.log("过桥掉头后未重新锁定拱桥参照，街市绕桥钓鱼安全停止。")
                    break
                crossings += 1
                bank_idx += 1
        finally:
            adapter.release()

        eat_summary = f"，自动进食 {eats} 次" if eats > 0 else ""
        cross_summary = f"，过桥切换 {crossings} 次" if crossings > 0 else ""
        harvest_summary = format_harvest_summary(harvest_counts, catches) if record_harvest else ""
        harvest_note = f"；渔获统计：{harvest_summary}" if harvest_summary else ""
        runtime.log(
            f"星空街市绕桥钓鱼结束：共抛竿 {casts} 次，成功钓获 {catches} 条{cross_summary}{eat_summary}{harvest_note}。"
        )
        return True
