"""3D visual-servoing auto-navigation for 《星布谷地》(Petit Planet).

Uses the game's built-in Map -> 寻找友邻 cyan bullseye beacon (`◎`):
- Proportional closed-loop camera steering (`relative_camera`) keeps the beacon centered.
- Auto-toggles sprint (`LShift`) by watching the bottom-right golden sprint glow.
- Auto-jumps (`Space`) whenever the right-side yellow jump prompt `[␣]` pops up or on low ledges.
- Recovers from trees, fences, and raised pier edges/ramps (e.g. 艾莎莎尼's beach pier) via
  environment optical-motion stall detection + ocean-avoidance flank arcs.
- Stops immediately on `[F] <target>` interaction prompt; supports dialogue teleport to 星空街市.
"""
from __future__ import annotations

from pathlib import Path
import time as wall_time

import cv2
import numpy as np

from daily.runtime import RESOURCE, Runtime
from game_keys import Binding
from navigation.controller import ForegroundInput, relative_camera
from task_control import task_time


# Calibrated 1280x720 ROIs from real 《星布谷地》 screenshots.
MAP_HEADER_ROI = (900, 12, 260, 72)  # "区域负荷显示"
MAP_TABS_ROI = (50, 500, 440, 88)  # "友邻" | "设施" | "房屋"
MAP_PORTRAITS_ROI = (30, 570, 1020, 125)
MAP_PORTRAIT_Y = 628
MAP_PORTRAIT_XS = (107, 211, 315, 418, 521, 625, 729, 833, 937)
MAP_SELECTED_NAME_ROI = (990, 425, 270, 75)
MAP_TRACK_BTN_ROI = (990, 485, 270, 90)
MAP_TRACK_BTN_FALLBACK = (1135, 527)
MAP_CLOSE_PT = (1222, 40)

BEACON_SEARCH_ROI = (20, 40, 1240, 610)  # Covers steeply pitched-down/up cameras while excluding outer HUD strips.
BEACON_THRESHOLD = 0.82
BEACON_MIN_PATCH_STD = 32.0  # Real cyan bullseye has std ~70+; suppresses flat blue sky false positives.
BEACON_PITCH_MIN_Y = 175
BEACON_PITCH_MAX_Y = 310
BEACON_PITCH_TARGET_Y = 235
BEACON_BEHIND_Y = 555

JUMP_PROMPT_ROI = (1170, 420, 100, 110)
SPRINT_GLOW_ROI = (1205, 655, 43, 40)

INTERACT_F_ROI = (830, 340, 50, 180)
INTERACT_F_THRESHOLD = 0.84

DIALOGUE_CHOICE_ROI = (800, 230, 440, 290)
DIALOGUE_BUBBLE_ROI = (360, 535, 560, 145)
BAZAAR_HUD_ROI = (1040, 0, 220, 105)

VK_W = ord("W")
VK_A = ord("A")
VK_S = ord("S")
VK_D = ord("D")
VK_F = ord("F")
VK_M = ord("M")
VK_SPACE = 32
VK_LSHIFT = 160

_NPC_TEMPLATES: dict[str, str] = {
    "艾莎莎尼": "nav/npc_aisashani.png",
}


def _load_bgr(rel_path: str) -> np.ndarray | None:
    path = RESOURCE / "image" / rel_path
    if not path.is_file():
        return None
    raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    return np.ascontiguousarray(raw) if raw is not None and raw.ndim == 3 else None


def _circular_mask(h: int, w: int) -> np.ndarray:
    yy, xx = np.ogrid[:h, :w]
    cy, cx = (h - 1) / 2.0, (w - 1) / 2.0
    r = min(h, w) / 2.0 - 0.8
    return (((xx - cx) ** 2 + (yy - cy) ** 2) <= r ** 2).astype(np.uint8) * 255


def _match_template(
    frame: np.ndarray,
    tpl: np.ndarray | None,
    roi: tuple[int, int, int, int],
    *,
    threshold: float,
    mask: np.ndarray | None = None,
    min_patch_std: float = 0.0,
) -> tuple[int, int, float] | None:
    if tpl is None:
        return None
    rx, ry, rw, rh = roi
    crop = frame[ry : ry + rh, rx : rx + rw]
    th, tw = tpl.shape[:2]
    if crop.shape[0] < th or crop.shape[1] < tw:
        return None
    if mask is not None:
        res = cv2.matchTemplate(crop, tpl, cv2.TM_CCOEFF_NORMED, mask=mask)
    else:
        res = cv2.matchTemplate(crop, tpl, cv2.TM_CCOEFF_NORMED)
    # Masked TM_CCOEFF_NORMED can produce inf or >1.0 on uniform sky patches.
    res = np.where(np.isfinite(res) & (res <= 1.01), res, 0.0)
    for _ in range(4):
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        score = float(max_val)
        if score < threshold:
            return None
        lx, ly = int(max_loc[0]), int(max_loc[1])
        if min_patch_std > 0.0:
            patch = crop[ly : ly + th, lx : lx + tw]
            if float(np.std(patch)) < min_patch_std:
                y0, y1 = max(0, ly - th // 2), min(res.shape[0], ly + th // 2 + 1)
                x0, x1 = max(0, lx - tw // 2), min(res.shape[1], lx + tw // 2 + 1)
                res[y0:y1, x0:x1] = 0.0
                continue
        return (rx + lx + tw // 2, ry + ly + th // 2, score)
    return None


def is_in_bazaar(runtime: Runtime, frame: np.ndarray | None = None) -> bool:
    """True when top-right HUD shows `[F5] 街市导览` (inside 星空街市)."""
    img = runtime.capture() if frame is None else frame
    return runtime.find_text("街市导览", roi=BAZAAR_HUD_ROI, frame=img) is not None


def _is_map_open(runtime: Runtime, frame: np.ndarray) -> bool:
    if runtime.find_text(("区域负荷显示", "区域负荷"), roi=MAP_HEADER_ROI, frame=frame) is not None:
        return True
    return runtime.find_text(("友邻", "设施", "房屋"), roi=MAP_TABS_ROI, frame=frame) is not None


def _slot_has_portrait(frame: np.ndarray, cx: int, cy: int = MAP_PORTRAIT_Y) -> bool:
    """Check whether a map bottom-bar slot contains a portrait instead of flat bar background."""
    bg = frame[675:705, 860:1040].mean(axis=(0, 1))
    patch = frame[cy - 22 : cy + 22, cx - 22 : cx + 22]
    if patch.size == 0:
        return False
    diff = np.linalg.norm(patch.astype(np.float32) - bg, axis=2)
    return float(np.mean(diff > 30.0)) >= 0.25


def open_map(runtime: Runtime) -> bool:
    """Ensure the planet Map overlay is open."""
    for attempt in range(4):
        if runtime.stopped:
            return False
        frame = runtime.capture()
        if _is_map_open(runtime, frame):
            return True
        if attempt < 2:
            runtime.press_key(VK_M, post_delay=0.9)
        else:
            runtime.press_key(27, post_delay=0.8)
            if runtime.click_text("地图", roi=(90, 140, 410, 440), post_delay=0.9) is None:
                runtime.press_key(VK_M, post_delay=0.9)
    return _is_map_open(runtime, runtime.capture())


def _is_already_tracking_on_hud(runtime: Runtime, frame: np.ndarray, target_name: str) -> bool:
    """True when the 3D HUD left banner already shows `正在寻找<target_name>`."""
    if _is_map_open(runtime, frame) or not target_name:
        return False
    banner_roi = (15, 130, 280, 130)
    if runtime.find_text("正在寻找", roi=banner_roi, frame=frame) is None:
        return False
    keywords: list[str] = [target_name]
    if len(target_name) >= 3:
        keywords.append(target_name[:2])
        keywords.append(target_name[-2:])
    return runtime.find_text(tuple(keywords), roi=banner_roi, frame=frame) is not None


def start_map_tracking(runtime: Runtime, target_name: str, *, category: str = "友邻") -> bool:
    """Open Map, select `target_name` under `category`, and click 寻找友邻 / 寻找 (never 取消寻找)."""
    initial = runtime.capture()
    if _is_already_tracking_on_hud(runtime, initial, target_name):
        return True

    if not open_map(runtime):
        runtime.log("未能打开地图界面，无法启动自动寻路。")
        return False

    frame = runtime.capture()
    # Ensure requested bottom category tab (友邻 / 设施 / 房屋) is active.
    if category:
        runtime.click_text(category, roi=MAP_TABS_ROI, post_delay=0.45, frame=frame)
        frame = runtime.capture()

    selected = False
    # Fast template path for known portraits (e.g., 艾莎莎尼).
    tpl_rel = _NPC_TEMPLATES.get(target_name)
    if tpl_rel:
        tpl = _load_bgr(tpl_rel)
        hit = _match_template(frame, tpl, MAP_PORTRAITS_ROI, threshold=0.80)
        if hit is not None:
            runtime.click(hit[0], hit[1], post_delay=0.6)
            check = runtime.capture()
            if (
                runtime.find_text(target_name, roi=MAP_SELECTED_NAME_ROI, frame=check) is not None
                or runtime.find_text(("寻找友邻", "取消寻找", "寻找", "追踪"), roi=MAP_TRACK_BTN_ROI, frame=check) is not None
            ):
                selected = True

    # Universal OCR scan across populated portrait slots for any villager/facility/house.
    if not selected:
        frame = runtime.capture()
        for sx in MAP_PORTRAIT_XS:
            if runtime.stopped:
                return False
            if not _slot_has_portrait(frame, sx):
                continue
            runtime.click(sx, MAP_PORTRAIT_Y, post_delay=0.45)
            check = runtime.capture()
            if runtime.find_text(target_name, roi=MAP_SELECTED_NAME_ROI, frame=check) is not None:
                selected = True
                break

    if not selected:
        runtime.log(f"未在地图「{category}」列表中找到「{target_name}」。")
        runtime.click(MAP_CLOSE_PT[0], MAP_CLOSE_PT[1], post_delay=0.6)
        return False

    # If the target is already being tracked, the button reads "取消寻找" — do NOT click it!
    btn_frame = runtime.capture()
    if runtime.find_text(("取消寻找", "取消追踪", "取消"), roi=MAP_TRACK_BTN_ROI, frame=btn_frame) is None:
        if runtime.click_text(("寻找友邻", "寻找设施", "寻找房屋", "寻找", "追踪"), roi=MAP_TRACK_BTN_ROI, post_delay=0.9, frame=btn_frame) is None:
            runtime.click(MAP_TRACK_BTN_FALLBACK[0], MAP_TRACK_BTN_FALLBACK[1], post_delay=0.9)

    # Close map if it didn't auto-close.
    for _ in range(3):
        if runtime.stopped:
            return False
        frame = runtime.capture()
        if not _is_map_open(runtime, frame):
            return True
        runtime.click(MAP_CLOSE_PT[0], MAP_CLOSE_PT[1], post_delay=0.6)
    return not _is_map_open(runtime, runtime.capture())


def _has_jump_prompt(frame: np.ndarray) -> bool:
    """Detect right-side bright yellow circular `[␣]` obstacle-jump prompt."""
    rx, ry, rw, rh = JUMP_PROMPT_ROI
    hsv = cv2.cvtColor(frame[ry : ry + rh, rx : rx + rw], cv2.COLOR_BGR2HSV)
    yel = (hsv[:, :, 0] >= 18) & (hsv[:, :, 0] <= 32) & (hsv[:, :, 1] >= 130) & (hsv[:, :, 2] >= 170)
    return float(np.mean(yel)) >= 0.15


def _is_sprinting(frame: np.ndarray) -> bool:
    """Detect bottom-right golden radial glow behind the running-person icon."""
    rx, ry, rw, rh = SPRINT_GLOW_ROI
    hsv = cv2.cvtColor(frame[ry : ry + rh, rx : rx + rw], cv2.COLOR_BGR2HSV)
    glow = (hsv[:, :, 0] >= 15) & (hsv[:, :, 0] <= 38) & (hsv[:, :, 1] >= 60) & (hsv[:, :, 2] >= 140)
    return float(np.mean(glow)) >= 0.08


def _ocean_mask(bgr: np.ndarray) -> np.ndarray:
    """Detect saturated ocean water while rejecting night grass and dark plaza tiles."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    return (
        (hsv[:, :, 0] >= 94)
        & (hsv[:, :, 0] <= 114)
        & (hsv[:, :, 1] >= 145)
        & (hsv[:, :, 2] >= 95)
    )


def _shoreline_water_metrics(frame: np.ndarray) -> tuple[float, float, float]:
    """Return `(left_ratio, right_ratio, total_ratio)` of shoreline ocean in the lower screen (`y=360..700`).

    Sampling below the horizon avoids night/day blue sky pollution and cleanly separates
    standing in pier shoreline water (`total >= 0.12`) from dry beach sand (`total ~ 0.01`).
    """
    ocean = _ocean_mask(frame[360:700, :])
    left_w = float(np.mean(ocean[:, 20:540]))
    right_w = float(np.mean(ocean[:, 740:1260]))
    total_w = float(np.mean(ocean[:, 20:1260]))
    return (left_w, right_w, total_w)


def _water_side_bias(frame: np.ndarray) -> int:
    """Return +1 to flank right (water on left), -1 to flank left (water on right), or 0 if inland."""
    left_w, right_w, total_w = _shoreline_water_metrics(frame)
    if total_w >= 0.12:
        return 1 if left_w >= right_w else -1
    if left_w - right_w >= 0.07:
        return 1
    if right_w - left_w >= 0.07:
        return -1
    # Fallback mid-band ocean check when standing on dry beach looking diagonally at pier/water.
    ocean_mid = _ocean_mask(frame[240:440, :])
    ml = float(np.mean(ocean_mid[:, 40:540]))
    mr = float(np.mean(ocean_mid[:, 740:1240]))
    if ml - mr >= 0.10:
        return 1
    if mr - ml >= 0.10:
        return -1
    return 0


def _scene_motion(prev: np.ndarray | None, curr: np.ndarray) -> float:
    """Measure static-world scrolling speed beside the character while ignoring ocean wave shimmer."""
    if prev is None or prev.shape != curr.shape:
        return 99.0
    # Sample mid+lower left/right scenery (pier deck, crates, trees, ground) outside the center player sprite.
    strips = (
        (prev[240:620, 60:450], curr[240:620, 60:450]),
        (prev[240:620, 830:1220], curr[240:620, 830:1220]),
    )
    scores: list[float] = []
    for p_crop, c_crop in strips:
        diff = cv2.absdiff(p_crop, c_crop).mean(axis=2)
        non_ocean = ~_ocean_mask(c_crop)
        if int(np.count_nonzero(non_ocean)) >= 3000:
            scores.append(float(np.mean(diff[non_ocean])))
        else:
            scores.append(float(np.mean(diff)))
    return float(sum(scores) / len(scores)) if scores else 99.0


def _compute_pitch_dy(by: int, err_x: float, pitch_sign: int) -> int:
    """Closed-loop vertical pitch adjustment keeping the beacon in a comfortable horizon band.

    Standard non-inverted third-person PC camera (`pitch_sign = +1`):
    - `dy < 0` (mouse up) tilts camera UP toward horizon -> beacon moves DOWN (`by` increases).
    - `dy > 0` (mouse down) tilts camera DOWN toward ground -> beacon moves UP (`by` decreases).
    """
    if by < BEACON_PITCH_MIN_Y:
        step = int(max(18, min(95, (BEACON_PITCH_TARGET_Y - by) * 0.44)))
        return -step * pitch_sign
    # Only pitch down when target is roughly ahead; side/rear beacons naturally sit lower on the HUD ellipse.
    if BEACON_PITCH_MAX_Y < by <= BEACON_BEHIND_Y and abs(err_x) <= 210:
        step = int(max(18, min(95, (by - BEACON_PITCH_TARGET_Y) * 0.42)))
        return step * pitch_sign
    return 0


def _is_dialogue_open(frame: np.ndarray) -> bool:
    """Fast warm-cream dialogue bubble check matching exploration.py."""
    rx, ry, rw, rh = DIALOGUE_BUBBLE_ROI
    roi = frame[ry : ry + rh, rx : rx + rw]
    b, g, r = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
    cream = (r >= 220) & (g >= 210) & (b >= 175) & (r >= b)
    return float(np.mean(cream)) >= 0.55


class BeaconNavigator:
    """Closed-loop 3D visual-servoing navigator tracking 《星布谷地》's cyan bullseye beacon."""

    def __init__(self, runtime: Runtime):
        self.runtime = runtime
        self._beacon_tpl = _load_bgr("nav/beacon_bullseye.png")
        self._beacon_mask = (
            _circular_mask(*self._beacon_tpl.shape[:2]) if self._beacon_tpl is not None else None
        )
        self._f_tpl = _load_bgr("exploration/interact_f.png")

    def detect_beacon(self, frame: np.ndarray) -> tuple[int, int, float] | None:
        return _match_template(
            frame,
            self._beacon_tpl,
            BEACON_SEARCH_ROI,
            threshold=BEACON_THRESHOLD,
            mask=self._beacon_mask,
            min_patch_std=BEACON_MIN_PATCH_STD,
        )

    def detect_target_interact(self, frame: np.ndarray, target_name: str) -> bool:
        """True when `[F] <target_name>` interaction capsule is visible."""
        f_hit = _match_template(frame, self._f_tpl, INTERACT_F_ROI, threshold=INTERACT_F_THRESHOLD)
        if f_hit is None:
            return False
        _, fy, _ = f_hit
        pill_roi = (862, max(0, fy - 24), 250, 48)
        if not target_name:
            return True
        # Match full name or 2-char slice for mild OCR noise tolerance (e.g. 艾莎莎尼 -> 莎莎尼).
        keywords: list[str] = [target_name]
        if len(target_name) >= 3:
            keywords.append(target_name[:2])
            keywords.append(target_name[-2:])
        return self.runtime.find_text(tuple(keywords), roi=pill_roi, frame=frame) is not None

    def _tap_key(self, adapter: ForegroundInput, vk: int, hold_s: float = 0.05) -> None:
        if self.runtime.stopped or not adapter.foreground():
            return
        self.runtime.controller.post_key_down(vk).wait()
        wall_time.sleep(hold_s)
        self.runtime.controller.post_key_up(vk).wait()

    def _flank_unstick(
        self,
        adapter: ForegroundInput,
        direction: int,
        back_s: float,
        side_s: float,
        target_name: str,
        *,
        pitch_nudge_dy: int = 0,
        clear_shoreline_water: bool = False,
        max_back_s: float = 0.0,
    ) -> bool:
        """Back cleanly inland (`S`), then run strictly 90-deg perpendicular (`D`/`A`, no `W`).

        Using pure `S` followed by pure `D`/`A` (instead of a small camera turn + `W`) prevents
        angling diagonally back into the pier ramp's side curb and reliably carries the character
        6+ meters across dry sand directly in front of the open wooden ramp mouth.
        Returns True early if `[F] <target_name>` appears during the maneuver.
        """
        back_b = Binding("key", VK_S)
        side_b = Binding("key", VK_D if direction >= 0 else VK_A)
        hard_back_limit = max(back_s, max_back_s) if clear_shoreline_water else back_s

        adapter.release()
        try:
            # 1. Back straight out onto dry open ground (long enough to clear the entire 5m pier bridge wall).
            adapter._down(back_b)
            back_start = wall_time.monotonic()
            dry_since: float | None = None
            while True:
                if self.runtime.stopped:
                    return False
                elapsed = wall_time.monotonic() - back_start
                if elapsed >= hard_back_limit:
                    break
                frame = self.runtime.capture()
                if self.detect_target_interact(frame, target_name):
                    return True
                if clear_shoreline_water:
                    _, _, water_tot = _shoreline_water_metrics(frame)
                    if water_tot < 0.05:
                        if dry_since is None:
                            dry_since = wall_time.monotonic()
                        elif elapsed >= back_s and wall_time.monotonic() - dry_since >= 0.75:
                            break
                    else:
                        dry_since = None
                elif elapsed >= back_s:
                    break
                wall_time.sleep(0.10)
            adapter._up(back_b)

            if pitch_nudge_dy != 0:
                relative_camera(self.runtime.controller, 0, pitch_nudge_dy)
                wall_time.sleep(0.06)

            # 2. Pure 90-deg lateral run (`D` or `A`, ZERO `W`) across dry sand in front of the ramp mouth.
            adapter._down(side_b)
            side_start = wall_time.monotonic()
            prev_side_frame = self.runtime.capture()
            prev_side_at = side_start
            side_stall_ticks = 0
            while wall_time.monotonic() - side_start < side_s:
                if self.runtime.stopped:
                    return False
                frame = self.runtime.capture()
                if self.detect_target_interact(frame, target_name):
                    return True
                if _has_jump_prompt(frame):
                    self._tap_key(adapter, VK_SPACE)
                now = wall_time.monotonic()
                if now - prev_side_at >= 0.30:
                    if _scene_motion(prev_side_frame, frame) < 1.8:
                        side_stall_ticks += 1
                        if side_stall_ticks >= 3:
                            break
                    else:
                        side_stall_ticks = 0
                    prev_side_frame = frame
                    prev_side_at = now
                wall_time.sleep(0.10)
            adapter._up(side_b)

            # 3. Gently turn camera back toward the target so the main loop lines up straight up the ramp.
            relative_camera(self.runtime.controller, -200 if direction >= 0 else 200, 0)
            wall_time.sleep(0.08)
        finally:
            adapter.release()
        return False

    def navigate_to(self, target_name: str, *, timeout_s: float = 65.0) -> bool:
        """Steer and sprint toward the active cyan tracking beacon until `[F] <target_name>` appears."""
        if self._beacon_tpl is None:
            self.runtime.log("缺少寻路信标模板（nav/beacon_bullseye.png），无法执行自动寻路。")
            return False

        self.runtime._foreground_guard(require_foreground=True)
        adapter = self.runtime._foreground_input()
        fwd_b = Binding("key", VK_W)

        deadline = task_time.monotonic() + max(15.0, float(timeout_s))
        last_err_x: float = 0.0
        pitch_sign: int = 1
        pending_pitch: tuple[int, int] | None = None  # (dy_sent, prev_by)
        wrong_pitch_streak = 0
        last_sprint_toggle = 0.0
        last_jump_at = 0.0
        last_unstick_at = 0.0
        prev_motion_frame: np.ndarray | None = None
        prev_motion_at = 0.0
        free_motion_since: float | None = None
        stall_ticks = 0
        flank_attempts = 0
        lost_sweeps = 0
        behind_ticks = 0
        walking_forward = False

        try:
            while not self.runtime.stopped and task_time.monotonic() < deadline:
                self.runtime._foreground_guard(require_foreground=True)
                frame = self.runtime.capture()

                # 1. Arrival check: `[F] <target_name>` visible!
                if self.detect_target_interact(frame, target_name):
                    adapter.release()
                    return True

                # 2. Instant jump over bushes/low ledges whenever yellow `[␣]` prompt appears.
                now = wall_time.monotonic()
                if _has_jump_prompt(frame) and now - last_jump_at >= 0.55:
                    self._tap_key(adapter, VK_SPACE)
                    last_jump_at = now

                # 3. Locate cyan bullseye beacon.
                beacon = self.detect_beacon(frame)
                if beacon is None:
                    if walking_forward:
                        adapter._up(fwd_b)
                        walking_forward = False
                    lost_sweeps += 1
                    if lost_sweeps > 12:
                        # If tracking banner vanished, maybe we already arrived right next to NPC.
                        if self.runtime.find_text("正在寻找", roi=(15, 130, 260, 120), frame=frame) is None:
                            return self.detect_target_interact(frame, target_name)
                        lost_sweeps = 0
                    # Combine horizontal sweep with gentle vertical pitch recovery in case camera stared at floor/sky.
                    sweep_dy = 0
                    if lost_sweeps in (1, 2):
                        sweep_dy = -90 * pitch_sign
                    elif lost_sweeps in (4, 5):
                        sweep_dy = 90 * pitch_sign
                    relative_camera(self.runtime.controller, 280, sweep_dy)
                    wall_time.sleep(0.14)
                    prev_motion_frame = None
                    pending_pitch = None
                    continue
                lost_sweeps = 0
                bx, by, _ = beacon
                err_x = float(bx - 640)

                # Auto-verify camera Y-axis polarity (handles inverted vertical mouse settings gracefully).
                if pending_pitch is not None:
                    sent_dy, prev_by = pending_pitch
                    pending_pitch = None
                    if abs(err_x) <= 200 and 110 <= prev_by <= 515:
                        delta_by = by - prev_by
                        expected_dir = -1 if (sent_dy * pitch_sign) > 0 else 1
                        if delta_by * expected_dir <= -18:
                            wrong_pitch_streak += 1
                            if wrong_pitch_streak >= 2:
                                pitch_sign = -pitch_sign
                                wrong_pitch_streak = 0
                        elif delta_by * expected_dir >= 10:
                            wrong_pitch_streak = 0

                # 4. Large heading error or beacon at bottom edge (behind player or camera looking at sky): turn in place.
                if abs(err_x) > 240 or by > BEACON_BEHIND_Y:
                    if walking_forward:
                        adapter._up(fwd_b)
                        walking_forward = False
                    if by > BEACON_BEHIND_Y:
                        behind_ticks += 1
                        # Nudge pitch down once in case camera is staring at sky; keep yawing if target is truly behind.
                        dx = 300 if err_x >= 0 else -300
                        dy = 75 * pitch_sign if behind_ticks == 1 else 0
                    else:
                        behind_ticks = 0
                        dx = int(max(-360, min(360, err_x * 0.45)))
                        if abs(dx) < 90:
                            dx = 120 if err_x >= 0 else -120
                        dy = _compute_pitch_dy(by, err_x, pitch_sign)
                    relative_camera(self.runtime.controller, dx, dy)
                    last_err_x = err_x
                    prev_motion_frame = None
                    free_motion_since = None
                    wall_time.sleep(0.11)
                    continue
                behind_ticks = 0

                # 5. Proportional fine camera yaw + closed-loop vertical pitch while running forward.
                dx = 0
                if abs(err_x) > 34:
                    gain = 0.20 if (last_err_x * err_x < 0 and abs(last_err_x) < 220) else 0.34
                    cand_dx = int(max(-190, min(190, err_x * gain)))
                    if abs(cand_dx) >= 12:
                        dx = cand_dx
                dy = _compute_pitch_dy(by, err_x, pitch_sign)
                if dx != 0 or dy != 0:
                    relative_camera(self.runtime.controller, dx, dy)
                    if abs(dy) >= 24 and abs(dx) <= 90 and 115 <= by <= 510:
                        pending_pitch = (dy, by)
                last_err_x = err_x

                # 6. Hold W to run toward the beacon.
                if not walking_forward:
                    adapter._down(fwd_b)
                    walking_forward = True
                    prev_motion_frame = frame
                    prev_motion_at = now
                    free_motion_since = None
                    stall_ticks = 0

                # 7. Auto-enable sprint via LShift (toggle) on open runs, staying controlled right after pier unsticking.
                if (
                    not _is_sprinting(frame)
                    and now - last_sprint_toggle >= 1.8
                    and now - last_unstick_at >= 3.0
                    and flank_attempts == 0
                    and by < 275
                ):
                    self._tap_key(adapter, VK_LSHIFT, hold_s=0.04)
                    last_sprint_toggle = now

                # 8. Static-world stall detection (no false triggers on open runs; deep inland retreat at pier L-corner).
                if now - prev_motion_at >= 0.30:
                    motion = _scene_motion(prev_motion_frame, frame)
                    prev_motion_frame = frame
                    prev_motion_at = now
                    if motion < 2.2:
                        stall_ticks += 1
                        free_motion_since = None
                    else:
                        stall_ticks = 0
                        if motion > 4.5:
                            if free_motion_since is None:
                                free_motion_since = now
                            elif now - free_motion_since >= 2.0:
                                flank_attempts = 0
                        else:
                            free_motion_since = None

                    _, _, shore_water = _shoreline_water_metrics(frame)
                    water_bias = _water_side_bias(frame)
                    in_pier_water = shore_water >= 0.10
                    near_pier = in_pier_water or water_bias != 0

                    if stall_ticks == 3 and not near_pier:
                        # Inland quick recovery: try jumping over a small bush/ledge before flanking.
                        self._tap_key(adapter, VK_SPACE)
                        last_jump_at = now
                    elif stall_ticks >= (4 if near_pier else 5):
                        # Persistent blocker:
                        # - Near the beach pier (`in_pier_water` or `water_bias != 0`): back well onto dry sand
                        #   and run strictly 90-deg perpendicular (`D`/`A`) past the ramp mouth so we never clip
                        #   the ramp's side curb again!
                        # - Inland obstacle (tree/fence): compact back + lateral bypass.
                        flank_attempts += 1
                        if water_bias != 0:
                            direction = water_bias if flank_attempts in (1, 2, 4) else -water_bias
                        else:
                            direction = 1 if flank_attempts % 2 == 1 else -1

                        speed_scale = 0.65 if _is_sprinting(frame) else 1.0
                        if in_pier_water:
                            back_s = (1.85, 2.35, 2.65, 2.80)[min(flank_attempts - 1, 3)] * speed_scale
                            max_back_s = (3.00, 3.50, 3.80, 4.00)[min(flank_attempts - 1, 3)] * speed_scale
                            side_s = (2.35, 3.10, 2.75, 3.60)[min(flank_attempts - 1, 3)] * speed_scale
                        elif near_pier:
                            back_s = (1.25, 1.75, 2.15, 2.25)[min(flank_attempts - 1, 3)] * speed_scale
                            max_back_s = back_s
                            side_s = (2.15, 2.95, 2.60, 3.50)[min(flank_attempts - 1, 3)] * speed_scale
                        else:
                            back_s = (0.70, 1.05, 1.30, 1.15)[min(flank_attempts - 1, 3)] * speed_scale
                            max_back_s = back_s
                            side_s = (1.35, 2.00, 1.80, 2.45)[min(flank_attempts - 1, 3)] * speed_scale

                        pitch_nudge = -45 * pitch_sign if by < 150 else 0
                        walking_forward = False
                        if self._flank_unstick(
                            adapter,
                            direction,
                            back_s,
                            side_s,
                            target_name,
                            pitch_nudge_dy=pitch_nudge,
                            clear_shoreline_water=in_pier_water,
                            max_back_s=max_back_s,
                        ):
                            return True
                        last_unstick_at = wall_time.monotonic()
                        stall_ticks = 0
                        prev_motion_frame = None
                        free_motion_since = None
                        continue

                wall_time.sleep(0.10)
        finally:
            adapter.release()
        return False


def travel_to_bazaar(runtime: Runtime, *, timeout_s: float = 70.0) -> bool:
    """Navigate to 艾莎莎尼 via Map beacon tracking, talk to her, and teleport to 星空街市."""
    frame = runtime.capture()
    if is_in_bazaar(runtime, frame):
        runtime.log("当前已在星空街市，无需重复传送。")
        return True

    runtime.log("开始自动寻路前往星空街市（地图追踪 → 艾莎莎尼 → 对话传送）……")
    if not start_map_tracking(runtime, "艾莎莎尼", category="友邻"):
        return False

    nav = BeaconNavigator(runtime)
    if not nav.navigate_to("艾莎莎尼", timeout_s=timeout_s):
        runtime.log("自动寻路未能靠近艾莎莎尼，请检查是否被复杂地形阻挡。")
        return False

    # Interact with 艾莎莎尼 and choose option 1 ("去星空街市，逛街！"), then advance dialogue to depart.
    runtime.press_key(VK_F, post_delay=0.95)
    selected_bazaar = False
    for _ in range(16):
        if runtime.stopped:
            return False
        frame = runtime.capture()
        if is_in_bazaar(runtime, frame):
            runtime.log("已到达星空街市。")
            return True

        # Look for the top bazaar teleport option first.
        opt = runtime.find_text(("去星空街市", "星空街市", "逛街"), roi=DIALOGUE_CHOICE_ROI, frame=frame)
        if opt is not None:
            runtime.click_box(opt.box, post_delay=0.95)
            selected_bazaar = True
            continue
        if (
            not selected_bazaar
            and runtime.find_text(("有其他的事", "没什么事", "再见"), roi=DIALOGUE_CHOICE_ROI, frame=frame) is not None
        ):
            # Fallback to the top option capsule center if OCR missed its text.
            runtime.click(980, 326, post_delay=0.95)
            selected_bazaar = True
            continue

        if _is_dialogue_open(frame):
            runtime.press_key(VK_F, post_delay=0.7)
            continue

        if selected_bazaar:
            # Waiting for teleport cutscene / loading screen to finish.
            if runtime.wait_for_text("街市导览", roi=BAZAAR_HUD_ROI, timeout=22.0) is not None:
                runtime.log("已成功传送到达星空街市。")
                return True
            break

        # Dialogue didn't open yet: try F once more if prompt is still present.
        if nav.detect_target_interact(frame, "艾莎莎尼"):
            runtime.press_key(VK_F, post_delay=0.9)
        else:
            runtime.sleep(0.5)

    arrived = is_in_bazaar(runtime, runtime.capture())
    if arrived:
        runtime.log("已成功传送到达星空街市。")
    else:
        runtime.log("与艾莎莎尼对话后未检测到到达星空街市，请检查画面状态。")
    return arrived
