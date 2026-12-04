"""Split, calibrated standalone daily UI claim tasks for 《星布谷地》(Petit Planet).

Every coordinate, ROI, and template in this module is calibrated from real
1280x720 launch-day 《星布谷地》 screenshots:
- `maapetit.claim_mail`: 手机(Esc) -> 底部栏飞件箱 -> 日常飞件 / 系统飞件 领取全部 (+可选删除已读)
- `maapetit.claim_events`: 手机(Esc) -> 活动中心 -> 树下七日七盏茶签到 + 其他活动安全领奖
- `maapetit.claim_bazaar_daily`: 街市导览 -> 每日交游 -> 领取可领的街乐果冻
"""
from __future__ import annotations

from pathlib import Path
import re

import cv2
import numpy as np
from maa.custom_action import CustomAction

from client_config import parse_custom_param
from daily.runtime import RESOURCE, Runtime
from registration import agent_action
from task_control import task_time


# Calibrated 1280x720 ROIs & fallback points.
PHONE_APPS_ROI = (90, 140, 410, 440)
PHONE_DOCK_ROI = (100, 570, 390, 90)
PHONE_MAIL_FALLBACK = (368, 615)

CLOSE_X_ROI = (1150, 0, 130, 100)
CLOSE_X_FALLBACK = (1222, 40)

MAIL_TABS_ROI = (20, 55, 470, 75)
MAIL_DAILY_TAB_FALLBACK = (145, 92)
MAIL_SYS_TAB_FALLBACK = (335, 92)
MAIL_CLAIM_ALL_ROI = (210, 620, 240, 80)
MAIL_CLAIM_ALL_FALLBACK = (326, 661)
MAIL_DELETE_READ_ROI = (20, 620, 220, 80)
MAIL_DELETE_READ_FALLBACK = (125, 661)

EVENTS_HEADER_ROI = (30, 15, 240, 85)
EVENTS_PILLS_ROI = (25, 130, 250, 460)
EVENTS_CONTENT_ROI = (280, 100, 980, 600)
EVENTS_CAT_POINTS = ((75, 108), (152, 108))
# 树下七日七盏茶 01..07 card centers (calibrated from 1280x720 launch screenshot).
SEVEN_TEA_CARDS = (
    (826, 488),
    (945, 488),
    (1064, 488),
    (826, 628),
    (945, 628),
    (1064, 628),
    (1182, 558),
)

BAZAAR_HEADER_ROI = (20, 15, 260, 75)
BAZAAR_CAP_ROI = (750, 15, 340, 65)
BAZAAR_CARDS_ROI = (160, 320, 960, 330)
BAZAAR_TAB_DAILY = (145, 215)

FOOTPRINTS_HEADER_ROI = (30, 15, 220, 75)
FOOTPRINTS_SIDEBAR_ROI = (40, 80, 105, 620)
FOOTPRINTS_CARDS_ROI = (140, 140, 1080, 560)
FOOTPRINTS_JUMP_BTN_ROI = (1130, 590, 120, 115)
FOOTPRINTS_JUMP_BTN_PT = (1191, 650)

PHONE_APP_KEYWORDS = ("活动中心", "络米足迹", "奇物商城", "星订单", "万象收藏", "备忘录")
MAIN_HUD_KEYWORDS = ("星湾", "络米足迹", "背包")
REWARD_POPUP_KEYWORDS = ("点击空白处继续", "点击任意位置继续", "点击继续", "获得物品", "恭喜获得")
SAFE_CLAIM_KEYWORDS = ("一键领取", "全部领取", "领取全部", "领取奖励", "领奖", "签到", "领取")
FORBIDDEN_BUTTON_KEYWORDS = ("购买", "充值", "前往", "去完成", "解锁", "兑换", "抽取", "祈愿")


def _load_bgr(rel_path: str) -> np.ndarray | None:
    path = RESOURCE / "image" / rel_path
    if not path.is_file():
        return None
    raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    return np.ascontiguousarray(raw) if raw is not None and raw.ndim == 3 else None


def _match_template_center(
    frame: np.ndarray,
    template: np.ndarray | None,
    roi: tuple[int, int, int, int],
    threshold: float = 0.78,
) -> tuple[int, int] | None:
    if template is None:
        return None
    rx, ry, rw, rh = roi
    crop = frame[ry : ry + rh, rx : rx + rw]
    th, tw = template.shape[:2]
    if crop.shape[0] < th or crop.shape[1] < tw:
        return None
    res = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    if float(max_val) < threshold:
        return None
    return (rx + int(max_loc[0]) + tw // 2, ry + int(max_loc[1]) + th // 2)


def _is_main_hud(runtime: Runtime, frame: np.ndarray) -> bool:
    tool_tpl = _load_bgr("fishing/tool_tab.png")
    if _match_template_center(frame, tool_tpl, (1175, 570, 90, 60), threshold=0.75) is not None:
        return True
    return runtime.find_text(MAIN_HUD_KEYWORDS, roi=(950, 0, 330, 120), frame=frame) is not None


def _is_phone_open(runtime: Runtime, frame: np.ndarray) -> bool:
    mail_tpl = _load_bgr("ui/phone_mail.png")
    if _match_template_center(frame, mail_tpl, PHONE_DOCK_ROI, threshold=0.76) is not None:
        return True
    return runtime.find_text(PHONE_APP_KEYWORDS, roi=PHONE_APPS_ROI, frame=frame) is not None


def _dismiss_reward_popup(runtime: Runtime, screen_anchor: tuple[str, ...], anchor_roi: tuple[int, int, int, int]) -> bool:
    """Safely dismiss reward overlays until the underlying UI screen anchor is visible again."""
    dismissed = False
    for _ in range(4):
        if runtime.stopped:
            return dismissed
        frame = runtime.capture()
        if runtime.find_text(REWARD_POPUP_KEYWORDS, frame=frame) is not None:
            runtime.click(640, 675, post_delay=0.55)
            dismissed = True
            continue
        if runtime.find_text(screen_anchor, roi=anchor_roi, frame=frame) is not None:
            return dismissed
        # Underlying header vanished -> likely a reward popup without standard text; tap neutral bottom edge.
        runtime.click(640, 675, post_delay=0.55)
        dismissed = True
    return dismissed


def _ensure_phone_open(runtime: Runtime) -> bool:
    """Ensure the in-game Phone menu (Esc) is open."""
    for _ in range(4):
        if runtime.stopped:
            return False
        frame = runtime.capture()
        if _is_phone_open(runtime, frame):
            return True
        if _is_main_hud(runtime, frame):
            runtime.press_key(27, post_delay=0.8)  # Esc opens Phone
            continue
        # Some other sub-page is open: close via top-right X or Esc.
        close_tpl = _load_bgr("ui/close_x.png")
        pt = _match_template_center(frame, close_tpl, CLOSE_X_ROI, threshold=0.78)
        if pt is not None:
            runtime.click(pt[0], pt[1], post_delay=0.7)
        else:
            runtime.press_key(27, post_delay=0.7)
    return _is_phone_open(runtime, runtime.capture())


def _return_to_main_hud(runtime: Runtime) -> bool:
    """Close open UI overlays cleanly and return to the main HUD."""
    close_tpl = _load_bgr("ui/close_x.png")
    for _ in range(4):
        if runtime.stopped:
            return False
        frame = runtime.capture()
        if _is_main_hud(runtime, frame):
            return True
        pt = _match_template_center(frame, close_tpl, CLOSE_X_ROI, threshold=0.78)
        if pt is not None:
            runtime.click(pt[0], pt[1], post_delay=0.65)
        else:
            runtime.press_key(27, post_delay=0.65)
    return _is_main_hud(runtime, runtime.capture())


def _is_card_claimed(frame: np.ndarray, cx: int, cy: int) -> bool:
    """On 树下七日七盏茶, claimed cards turn olive-gold (darker V), while unclaimed cards are bright cream."""
    patch = frame[max(0, cy - 42) : min(720, cy - 12), max(0, cx - 35) : min(1280, cx + 35)]
    if patch.size == 0:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    # Claimed card has warm olive-gold background (S >= 65, V <= 200)
    olive_ratio = float(np.mean((hsv[:, :, 1] >= 65) & (hsv[:, :, 2] <= 205)))
    return olive_ratio >= 0.45


def _has_red_dot(frame: np.ndarray, roi: tuple[int, int, int, int]) -> bool:
    rx, ry, rw, rh = roi
    patch = frame[ry : ry + rh, rx : rx + rw]
    if patch.size == 0:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    mask1 = cv2.inRange(hsv, np.array([0, 145, 165], dtype=np.uint8), np.array([15, 255, 255], dtype=np.uint8))
    mask2 = cv2.inRange(hsv, np.array([165, 145, 165], dtype=np.uint8), np.array([179, 255, 255], dtype=np.uint8))
    return int(cv2.countNonZero(cv2.bitwise_or(mask1, mask2))) >= 24


@agent_action("maapetit.claim_mail")
class ClaimMailAction(CustomAction):
    """Open 飞件箱 via Phone dock and claim both 日常飞件 and 系统飞件."""

    def run(self, context, argv):
        runtime = Runtime(context)
        params = parse_custom_param(argv.custom_action_param)
        delete_read = bool(params.get("delete_read_mail", False))
        mail_tpl = _load_bgr("ui/phone_mail.png")

        runtime.log("开始执行【领取飞件箱】……")
        frame = runtime.capture()
        in_mail = runtime.find_text(("飞件箱", "日常飞件", "系统飞件"), roi=(20, 15, 480, 120), frame=frame) is not None

        if not in_mail:
            if not _ensure_phone_open(runtime):
                runtime.log("未能打开手机界面，跳过领取飞件箱。")
                return False
            frame = runtime.capture()
            mail_pt = _match_template_center(frame, mail_tpl, PHONE_DOCK_ROI, threshold=0.74) or PHONE_MAIL_FALLBACK
            runtime.click(mail_pt[0], mail_pt[1], post_delay=0.9)
            if runtime.wait_for_text(("飞件箱", "日常飞件", "系统飞件"), roi=(20, 15, 480, 120), timeout=4.0) is None:
                runtime.log("未检测到飞件箱界面，已安全返回。")
                _return_to_main_hud(runtime)
                return False

        claimed_tabs: list[str] = []
        for tab_name, tab_fallback in (("日常飞件", MAIL_DAILY_TAB_FALLBACK), ("系统飞件", MAIL_SYS_TAB_FALLBACK)):
            if runtime.stopped:
                return False
            if runtime.click_text(tab_name, roi=MAIL_TABS_ROI, post_delay=0.6) is None:
                runtime.click(tab_fallback[0], tab_fallback[1], post_delay=0.6)

            # Click 领取全部
            if runtime.click_text(("领取全部", "一键领取"), roi=MAIL_CLAIM_ALL_ROI, post_delay=0.8) is None:
                runtime.click(MAIL_CLAIM_ALL_FALLBACK[0], MAIL_CLAIM_ALL_FALLBACK[1], post_delay=0.8)
            _dismiss_reward_popup(runtime, ("飞件箱", "日常飞件", "系统飞件"), (20, 15, 480, 120))
            claimed_tabs.append(tab_name)

            if delete_read:
                if runtime.click_text("删除已读", roi=MAIL_DELETE_READ_ROI, post_delay=0.6) is None:
                    runtime.click(MAIL_DELETE_READ_FALLBACK[0], MAIL_DELETE_READ_FALLBACK[1], post_delay=0.6)
                # Confirm deletion dialog if present
                runtime.click_text(("确认", "确定"), roi=(380, 320, 520, 260), post_delay=0.5)

        _return_to_main_hud(runtime)
        suffix = "（并清理已读）" if delete_read else ""
        runtime.log(f"【领取飞件箱】完成：已处理 {' / '.join(claimed_tabs)}{suffix}。")
        return True


@agent_action("maapetit.claim_events")
class ClaimEventsAction(CustomAction):
    """Open 活动中心 via Phone and claim 树下七日七盏茶 check-in and safe event rewards."""

    def _claim_safe_buttons(self, runtime: Runtime) -> int:
        claimed = 0
        for _ in range(6):
            if runtime.stopped:
                break
            frame = runtime.capture()
            hits = runtime.ocr(roi=EVENTS_CONTENT_ROI, frame=frame)
            target = None
            for kw in SAFE_CLAIM_KEYWORDS:
                for hit in hits:
                    text = hit.text.strip()
                    if any(bad in text for bad in FORBIDDEN_BUTTON_KEYWORDS):
                        continue
                    if text == kw or (len(text) <= 6 and kw in text):
                        target = hit
                        break
                if target is not None:
                    break
            if target is None:
                break
            runtime.click_box(target.box, post_delay=0.8)
            _dismiss_reward_popup(runtime, ("活动中心",), EVENTS_HEADER_ROI)
            claimed += 1
        return claimed

    def _handle_seven_tea(self, runtime: Runtime) -> int:
        frame = runtime.capture()
        clicked = 0
        for cx, cy in SEVEN_TEA_CARDS:
            if runtime.stopped:
                break
            if _is_card_claimed(frame, cx, cy):
                continue
            runtime.click(cx, cy, post_delay=0.75)
            if _dismiss_reward_popup(runtime, ("活动中心",), EVENTS_HEADER_ROI):
                clicked += 1
                frame = runtime.capture()
                break  # Only 1 daily tea check-in is claimable per day.
            # Stop after trying the first unclaimed card so we don't needlessly poke future locked days.
            break
        return clicked

    def run(self, context, argv):
        runtime = Runtime(context)
        runtime.log("开始执行【活动中心签到与领奖】……")

        frame = runtime.capture()
        in_events = runtime.find_text("活动中心", roi=EVENTS_HEADER_ROI, frame=frame) is not None
        if not in_events:
            if not _ensure_phone_open(runtime):
                runtime.log("未能打开手机界面，跳过活动中心。")
                return False
            if runtime.click_text("活动中心", roi=PHONE_APPS_ROI, post_delay=1.0) is None:
                runtime.log("未在手机界面识别到「活动中心」，已安全返回。")
                _return_to_main_hud(runtime)
                return False
            if runtime.wait_for_text("活动中心", roi=EVENTS_HEADER_ROI, timeout=4.5) is None:
                runtime.log("未能进入活动中心，已安全返回。")
                _return_to_main_hud(runtime)
                return False

        total_claimed = 0
        visited_labels: set[str] = set()

        for cat_idx, (cat_x, cat_y) in enumerate(EVENTS_CAT_POINTS):
            if runtime.stopped:
                return False
            if cat_idx > 0:
                runtime.click(cat_x, cat_y, post_delay=0.65)
            frame = runtime.capture()
            pill_hits = runtime.ocr(roi=EVENTS_PILLS_ROI, frame=frame)
            # Filter out tiny non-pill fragments and deduplicate by vertical row.
            pill_rows: list[tuple[str, tuple[int, int, int, int]]] = []
            for hit in sorted(pill_hits, key=lambda h: h.box[1]):
                txt = hit.text.strip()
                if len(txt) < 2 or txt in visited_labels:
                    continue
                if pill_rows and abs(hit.box[1] - pill_rows[-1][1][1]) < 24:
                    continue
                pill_rows.append((txt, hit.box))

            for label, box in pill_rows:
                if runtime.stopped:
                    return False
                visited_labels.add(label)
                px, py, pw, ph = box
                pill_roi = (max(0, px - 25), max(0, py - 22), min(250, pw + 75), min(70, ph + 36))
                should_visit = (
                    "七日" in label
                    or "七盏茶" in label
                    or "成长礼" in label
                    or "签到" in label
                    or _has_red_dot(frame, pill_roi)
                )
                if not should_visit:
                    continue
                runtime.click_box(box, post_delay=0.75)
                if "七日" in label or "七盏茶" in label:
                    total_claimed += self._handle_seven_tea(runtime)
                total_claimed += self._claim_safe_buttons(runtime)
                frame = runtime.capture()

        _return_to_main_hud(runtime)
        runtime.log(f"【活动中心签到与领奖】完成：共触发安全领奖/签到 {total_claimed} 次。")
        return True


@agent_action("maapetit.claim_bazaar_daily")
class ClaimBazaarDailyAction(CustomAction):
    """Claim completed 每日交游 rewards inside 星空街市 -> 街市导览."""

    def run(self, context, argv):
        runtime = Runtime(context)
        runtime.log("开始执行【星空街市 · 每日交游领奖】……")

        frame = runtime.capture()
        in_guide = runtime.find_text(("街市导览", "每日交游"), roi=(20, 15, 420, 260), frame=frame) is not None
        if not in_guide:
            runtime.log("当前未打开「街市导览」界面，请先在星空街市打开街市导览后再运行本任务。")
            return False

        # Ensure first tab (每日交游) is active
        if runtime.find_text("每日交游", roi=(170, 130, 260, 100), frame=frame) is None:
            runtime.click(BAZAAR_TAB_DAILY[0], BAZAAR_TAB_DAILY[1], post_delay=0.6)
            frame = runtime.capture()

        cap_hit = runtime.find_text("上限", roi=BAZAAR_CAP_ROI, frame=frame)
        cap_before = cap_hit.text if cap_hit else ""

        claimed = 0
        for _ in range(8):
            if runtime.stopped:
                return False
            frame = runtime.capture()
            hit = runtime.find_text("领取", roi=BAZAAR_CARDS_ROI, frame=frame, exact=True)
            if hit is None:
                break
            runtime.click_box(hit.box, post_delay=0.8)
            _dismiss_reward_popup(runtime, ("街市导览", "每日交游"), (20, 15, 420, 260))
            claimed += 1

        after_frame = runtime.capture()
        cap_after_hit = runtime.find_text("上限", roi=BAZAAR_CAP_ROI, frame=after_frame)
        cap_info = cap_after_hit.text if cap_after_hit else cap_before

        # Close 街市导览 cleanly
        close_tpl = _load_bgr("ui/close_x.png")
        pt = _match_template_center(after_frame, close_tpl, CLOSE_X_ROI, threshold=0.75)
        if pt is not None:
            runtime.click(pt[0], pt[1], post_delay=0.6)
        else:
            runtime.press_key(27, post_delay=0.6)

        extra = f"（{cap_info}）" if cap_info else ""
        runtime.log(f"【星空街市 · 每日交游领奖】完成：共领取 {claimed} 项奖励{extra}。")
        return True


def _find_gift_badges(frame: np.ndarray, tpl: np.ndarray | None, roi: tuple[int, int, int, int]) -> list[tuple[int, int]]:
    if tpl is None:
        return []
    rx, ry, rw, rh = roi
    crop = frame[ry : ry + rh, rx : rx + rw]
    th, tw = tpl.shape[:2]
    if crop.shape[0] < th or crop.shape[1] < tw:
        return []
    res = cv2.matchTemplate(crop, tpl, cv2.TM_CCOEFF_NORMED)
    ys, xs = np.where(res >= 0.78)
    raw_hits = sorted(
        ((float(res[y, x]), rx + int(x) + tw // 2, ry + int(y) + th // 2) for y, x in zip(ys, xs)),
        reverse=True,
    )
    deduped: list[tuple[int, int]] = []
    for _, px, py in raw_hits:
        if all(abs(px - hx) > 16 or abs(py - hy) > 16 for hx, hy in deduped):
            deduped.append((px, py))
    # Prioritize sub-category badges (x < 102) before main-category badges (x >= 102).
    deduped.sort(key=lambda pt: (0 if pt[0] < 102 else 1, pt[1]))
    return deduped


def _has_footprint_jump_btn(frame: np.ndarray) -> bool:
    rx, ry, rw, rh = FOOTPRINTS_JUMP_BTN_ROI
    hsv = cv2.cvtColor(frame[ry : ry + rh, rx : rx + rw], cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array([3, 150, 180], dtype=np.uint8), np.array([16, 255, 255], dtype=np.uint8))
    return int(cv2.countNonZero(mask)) >= 220


@agent_action("maapetit.claim_footprints")
class ClaimFootprintsAction(CustomAction):
    """Open 足迹手册 (hotkey L) and claim all completed milestone rewards."""

    def run(self, context, argv):
        runtime = Runtime(context)
        badge_tpl = _load_bgr("ui/gift_badge.png")
        runtime.log("开始执行【领取足迹手册】……")

        frame = runtime.capture()
        in_fp = runtime.find_text("足迹手册", roi=FOOTPRINTS_HEADER_ROI, frame=frame) is not None
        if not in_fp:
            if _is_main_hud(runtime, frame):
                runtime.press_key(ord("L"), post_delay=0.9)
            if runtime.wait_for_text("足迹手册", roi=FOOTPRINTS_HEADER_ROI, timeout=2.5) is None:
                if _ensure_phone_open(runtime):
                    runtime.click_text("络米足迹", roi=PHONE_APPS_ROI, post_delay=1.0)
            if runtime.wait_for_text("足迹手册", roi=FOOTPRINTS_HEADER_ROI, timeout=4.0) is None:
                runtime.log("未能打开「足迹手册」，已安全返回。")
                _return_to_main_hud(runtime)
                return False

        claimed = 0
        consecutive_jumps = 0
        last_badge: tuple[int, int] | None = None
        same_badge_tries = 0

        for _ in range(24):
            if runtime.stopped:
                return False
            frame = runtime.capture()

            # 1. Claim all visible golden 领取 cards first.
            hit = runtime.find_text("领取", roi=FOOTPRINTS_CARDS_ROI, frame=frame, exact=True)
            if hit is not None:
                runtime.click_box(hit.box, post_delay=0.75)
                _dismiss_reward_popup(runtime, ("足迹手册",), FOOTPRINTS_HEADER_ROI)
                claimed += 1
                consecutive_jumps = 0
                same_badge_tries = 0
                continue

            # 2. Primary navigation: click bottom-right floating orange gift button to jump directly to claimable page.
            if _has_footprint_jump_btn(frame) and consecutive_jumps < 4:
                runtime.click(FOOTPRINTS_JUMP_BTN_PT[0], FOOTPRINTS_JUMP_BTN_PT[1], post_delay=0.75)
                consecutive_jumps += 1
                continue

            # 3. Fallback: click any remaining sidebar category/sub-category carrying an orange gift badge.
            badges = _find_gift_badges(frame, badge_tpl, FOOTPRINTS_SIDEBAR_ROI)
            if not badges:
                break

            bx, by = badges[0]
            if last_badge is not None and abs(bx - last_badge[0]) <= 12 and abs(by - last_badge[1]) <= 12:
                same_badge_tries += 1
                if same_badge_tries == 1:
                    runtime.swipe(640, 560, 640, 260, duration_ms=350, post_delay=0.6)
                    continue
                if same_badge_tries >= 2:
                    if len(badges) >= 2:
                        bx, by = badges[1]
                        same_badge_tries = 0
                    else:
                        break
            else:
                same_badge_tries = 0

            last_badge = (bx, by)
            consecutive_jumps = 0
            target_x = max(30, bx - 36)
            target_y = min(690, by + 18)
            runtime.click(target_x, target_y, post_delay=0.75)

        _return_to_main_hud(runtime)
        runtime.log(f"【领取足迹手册】完成：共领取 {claimed} 项足迹奖励。")
        return True
