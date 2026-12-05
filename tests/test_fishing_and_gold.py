"""Offline regression tests for fishing harvest OCR parsing, rod equip keys, and gold filtering."""
from __future__ import annotations

from collections import Counter
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

try:
    from tests._support import ensure_runtime_stubs
except ImportError:
    from _support import ensure_runtime_stubs

ensure_runtime_stubs()
from action import coastal_fishing as cf_mod  # noqa: E402
import coastal_vision as cv_mod  # noqa: E402
from coastal_vision import (  # noqa: E402
    CastReticle,
    FishShadow,
    normalize_fish_target_quality,
    select_fish_shadows,
)
import fishing_vision as fv_mod  # noqa: E402
from game_keys import Binding  # noqa: E402


def _fish(cx: float, cy: float, *, dist: float, is_gold: bool = False) -> FishShadow:
    return FishShadow(
        cx=cx,
        cy=cy,
        area_px=300,
        peak_contrast=40.0,
        box=(int(cx) - 15, int(cy) - 15, 30, 30),
        dist_to_player=dist,
        is_gold=is_gold,
    )


class _FakeJob:
    def __init__(self, ok: bool = True):
        self.succeeded = ok

    def wait(self):
        return self


class _FakeController:
    def __init__(self):
        self.downs: list[int] = []
        self.clicks: list[int] = []

    def post_key_down(self, vk: int):
        self.downs.append(vk)
        return _FakeJob(True)

    def post_click_key(self, vk: int):
        self.clicks.append(vk)
        return _FakeJob(True)

    def post_move(self, x: int, y: int):
        return _FakeJob(True)


class _FakeAdapter:
    def __init__(self, controller: _FakeController):
        self.controller = controller
        self.held: set[int] = set()
        self.released: list[int] = []

    def check(self):
        pass

    def release(self):
        pass

    def release_key(self, vk: int):
        self.held.discard(vk)
        self.released.append(vk)


class TestFishingHarvestAndRodEquip(unittest.TestCase):
    def test_extract_catch_name_and_summary(self) -> None:
        self.assertEqual(fv_mod.extract_catch_name(["花鳉 ×1"]), "花鳉")
        self.assertEqual(fv_mod.extract_catch_name(["钓到了「红鲤鱼」！"], dialogue_only=True), "红鲤鱼")
        self.assertIsNone(fv_mod.extract_catch_name(["哇好大一条！"], dialogue_only=True))
        self.assertIsNone(fv_mod.extract_catch_name(["点击屏幕继续", "新纪录 28.5厘米"]))

        summary = fv_mod.format_harvest_summary(Counter({"花鳉": 3, "青鱼": 1}), total_catches=5)
        self.assertEqual(summary, "花鳉 ×3、青鱼 ×1（未识别名称 ×1）")

    def test_resolve_tool_ring_vk(self) -> None:
        self.assertEqual(fv_mod._resolve_tool_ring_vk(SimpleNamespace()), fv_mod.VK_TAB)
        self.assertEqual(
            fv_mod._resolve_tool_ring_vk(SimpleNamespace(game_keys=SimpleNamespace(get=lambda _: Binding("key", ord("Q"))))),
            ord("Q"),
        )
        # Non-keyboard or invalid codes must fall back cleanly to VK_TAB.
        self.assertEqual(
            fv_mod._resolve_tool_ring_vk(SimpleNamespace(game_keys=SimpleNamespace(get=lambda _: Binding("mouse", 3)))),
            fv_mod.VK_TAB,
        )
        self.assertEqual(
            fv_mod._resolve_tool_ring_vk(SimpleNamespace(game_keys=SimpleNamespace(get=lambda _: Binding("key", 0)))),
            fv_mod.VK_TAB,
        )

    def test_ensure_fishing_rod_equipped_uses_configured_key(self) -> None:
        custom_vk = ord("Q")
        ctrl = _FakeController()
        adapter = _FakeAdapter(ctrl)
        badge_hits = iter([True, True, True])

        class _FakeRuntime:
            stopped = False
            controller = ctrl
            game_keys = SimpleNamespace(get=lambda name: Binding("key", custom_vk))

            def capture(self):
                return np.zeros((720, 1280, 3), dtype=np.uint8)

            def sleep(self, _seconds):
                pass

            def find_text(self, texts, roi=None, frame=None):
                if "工具焕新" in texts:
                    return SimpleNamespace(text="工具焕新") if next(badge_hits, False) else None
                return None

            def click(self, x, y, post_delay=0.0):
                return True

            def log(self, msg, **kw):
                pass

        checks = iter([False, True])
        vision = SimpleNamespace(
            rod_action_ready=True,
            is_fishing_rod_equipped=lambda _frame: next(checks, True),
            find_wheel_rod_slot=lambda _frame: (642, 206),
            is_wheel_slot_highlighted=lambda _frame, _xy: True,
        )

        with patch("navigation.controller.relative_camera", return_value=True):
            ok = fv_mod.ensure_fishing_rod_equipped(_FakeRuntime(), adapter, vision)
        self.assertTrue(ok)
        self.assertEqual(ctrl.downs, [custom_vk])
        self.assertEqual(adapter.released, [custom_vk])
        self.assertEqual(ctrl.clicks, [custom_vk])
        self.assertNotIn(fv_mod.VK_TAB, ctrl.downs)
        self.assertFalse(adapter.held)


class TestGoldFishTargetFiltering(unittest.TestCase):
    def test_normalize_and_select_fish_shadows(self) -> None:
        self.assertEqual(normalize_fish_target_quality(None), "all")
        self.assertEqual(normalize_fish_target_quality("invalid"), "all")
        self.assertEqual(normalize_fish_target_quality(" GOLD_ONLY "), "gold_only")
        self.assertEqual(normalize_fish_target_quality("gold_priority"), "gold_priority")

        n1 = _fish(400, 300, dist=120, is_gold=False)
        g1 = _fish(350, 280, dist=200, is_gold=True)
        n2 = _fish(420, 320, dist=240, is_gold=False)
        g2 = _fish(300, 260, dist=290, is_gold=True)
        mixed = [n1, g1, n2, g2]

        self.assertEqual(select_fish_shadows(mixed, "all"), [n1, g1, n2, g2])
        self.assertEqual(select_fish_shadows(mixed, "gold_priority"), [g1, g2, n1, n2])
        self.assertEqual(select_fish_shadows(mixed, "gold_only"), [g1, g2])
        self.assertEqual(select_fish_shadows([n1, n2], "gold_only"), [])

    def test_verify_fish_multi_angle_respects_target_quality(self) -> None:
        action = cf_mod.CoastalFishingAction()
        n1 = _fish(420, 300, dist=140, is_gold=False)
        g1 = _fish(360, 290, dist=230, is_gold=True)
        rt = SimpleNamespace(
            stopped=False,
            controller=object(),
            sleep=lambda _s: None,
            capture=lambda: np.zeros((720, 1280, 3), dtype=np.uint8),
        )
        adapter = SimpleNamespace(check=lambda: None)

        moves: list[tuple[int, int]] = []
        with patch.object(cf_mod, "relative_camera", side_effect=lambda _c, dx, dy: (moves.append((dx, dy)), True)[1]):
            # gold_only: frame1 has gold, both frame2 & transient retry frame2b only have ordinary fish -> reject & restore yaw.
            with patch.object(cf_mod, "detect_fish_shadows", side_effect=[[g1], [n1], [n1]]):
                fish, yaw = action._verify_fish_multi_angle(rt, adapter, "left", target_quality="gold_only")
            self.assertIsNone(fish)
            self.assertEqual(yaw, 0)
            self.assertEqual(moves, [(-65, 0), (65, 0)])

            # Transient surf-shimmer retry: frame2 misses once, frame2b recovers -> confirms without restoring yaw.
            moves.clear()
            with patch.object(cf_mod, "detect_fish_shadows", side_effect=[[g1], [], [g1]]):
                fish, yaw = action._verify_fish_multi_angle(rt, adapter, "left", target_quality="gold_only")
            self.assertIsNotNone(fish)
            self.assertTrue(fish.is_gold)
            self.assertEqual(yaw, -65)
            self.assertEqual(moves, [(-65, 0)])

            moves.clear()
            with patch.object(cf_mod, "detect_fish_shadows", side_effect=[[n1, g1], [n1, g1]]):
                fish, yaw = action._verify_fish_multi_angle(rt, adapter, "right", target_quality="gold_priority")
            self.assertIsNotNone(fish)
            self.assertTrue(fish.is_gold)
            self.assertEqual(yaw, 65)

    def test_aim_gold_only_pass_through_and_flicker_guard(self) -> None:
        gold_target = _fish(250, 300, dist=300, is_gold=True)
        intervening_ordinary = _fish(500, 300, dist=140, is_gold=False)
        flickered_gold_body = _fish(255, 300, dist=295, is_gold=False)
        distant_ordinary = _fish(520, 420, dist=130, is_gold=False)

        fish_seq = iter([
            [intervening_ordinary, gold_target],
            [distant_ordinary, flickered_gold_body],
            [gold_target],
        ])
        ret_seq = iter([
            CastReticle("hit", 500, 300, 0.9, 0.9, 0, 100),
            CastReticle("miss", 380, 300, 0.9, 0.4, 8, 80),
            CastReticle("hit", 260, 300, 0.95, 0.95, 0, 120),
        ])

        coastal = SimpleNamespace(detect_cast_reticle=lambda _f: next(ret_seq, None))
        rt = SimpleNamespace(
            stopped=False,
            controller=object(),
            capture=lambda: np.zeros((720, 1280, 3), dtype=np.uint8),
            sleep=lambda _s: None,
            find_text=lambda *a, **kw: None,
            log=lambda *a, **kw: None,
        )
        adapter = SimpleNamespace(release=lambda: None, check=lambda: None)
        fvision = SimpleNamespace(tool_tab_ready=False)
        moves: list[tuple[int, int]] = []

        with (
            patch("navigation.controller.relative_camera", side_effect=lambda _c, dx, dy: (moves.append((dx, dy)), True)[1]),
            patch.object(fv_mod, "set_left_hold", return_value=True),
            patch.object(cv_mod, "segment_open_ocean", return_value=np.ones((720, 1280), dtype=np.uint8) * 255),
            patch.object(cv_mod, "detect_fish_shadows", side_effect=lambda _f, **kw: next(fish_seq, [gold_target])),
        ):
            res = cv_mod.aim_and_cast_reticle(
                rt,
                adapter,
                coastal,
                fvision,
                mode="strict",
                initial_target=gold_target,
                ocean_side="left",
                target_quality="gold_only",
            )

        self.assertEqual(res.status, "hit_cast")
        self.assertEqual(res.drop_xy, (260, 300))
        self.assertEqual(len(moves), 2)
        self.assertLess(moves[0][0], 0)
        self.assertLess(moves[1][0], 0)

    def test_glowing_blue_surf_band_excluded_from_ocean_and_fish_detection(self) -> None:
        if not hasattr(cv_mod.cv2, "cvtColor"):
            self.skipTest("requires real OpenCV runtime")
        # Synthetic night coastal scene: dark wet sand on left, bright electric-blue lacy
        # surf ribbon with dark enclosed pockets in middle, calm deep teal ocean + real
        # dark fish shadow on right.
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[:, :340] = (50, 56, 76)  # dark wet sand
        frame[:, 340:560] = (46, 52, 70)  # surf zone base
        frame[:, 560:] = (116, 84, 0)  # calm deep ocean (H~98, S=255, V=116, B-G=32)

        # Bright glowing blue surf band (H~104, V=225, B-G=75) with dark lacy pockets.
        cv_mod.cv2.rectangle(frame, (360, 120), (540, 620), (225, 150, 30), -1)
        for py in (250, 380, 490):
            cv_mod.cv2.ellipse(frame, (450, py), (28, 18), 15, 0, 360, (70, 52, 22), -1)

        # Real dark fish silhouette inside calm deep ocean on the right.
        cv_mod.cv2.ellipse(frame, (960, 360), (42, 18), 0, 0, 360, (68, 42, 6), -1)

        ocean = cv_mod.segment_open_ocean(frame)
        fishes = cv_mod.detect_fish_shadows(frame, ocean_mask=ocean)

        # Glowing surf band must not be swallowed into ocean or flagged as fish.
        self.assertEqual(int(ocean[380, 450]), 0)
        self.assertEqual(len(fishes), 1)
        self.assertGreater(fishes[0].cx, 850.0)

    def test_sunset_dusk_ocean_and_cool_chroma_fish_detection(self) -> None:
        if not hasattr(cv_mod.cv2, "cvtColor"):
            self.skipTest("requires real OpenCV runtime")
        # Synthetic sunset coastal scene: warm red sunset beach on left, pink surf band,
        # green shallow reef strip, dark slate-violet sunset ocean on right with a cooler,
        # more saturated steel-blue fish silhouette matching ocean brightness.
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[:, :360] = (68, 62, 138)  # warm red sunset beach (R >> B)
        frame[:, 360:430] = (145, 118, 138)  # bright pink-lavender sunset surf foam
        frame[:, 430:560] = (62, 92, 48)  # green shallow reef (G > B)
        frame[:, 560:] = (64, 52, 46)  # muted slate-violet sunset deep ocean (R/B ~ 0.72)

        # Real sunset fish: same/similar brightness V, stronger blue chroma & saturation.
        cv_mod.cv2.ellipse(frame, (920, 300), (36, 16), 0, 0, 360, (74, 56, 36), -1)

        ocean = cv_mod.segment_open_ocean(frame)
        fishes = cv_mod.detect_fish_shadows(frame, ocean_mask=ocean)

        self.assertEqual(int(ocean[360, 200]), 0)  # beach excluded
        self.assertEqual(int(ocean[360, 395]), 0)  # pink surf foam excluded
        self.assertEqual(int(ocean[360, 500]), 0)  # green reef excluded
        self.assertEqual(int(ocean[360, 920]), 255)  # dusk deep ocean segmented
        self.assertEqual(len(fishes), 1)
        self.assertAlmostEqual(fishes[0].cx, 920.0, delta=15.0)
        self.assertAlmostEqual(fishes[0].cy, 300.0, delta=15.0)

    def test_night_bright_rim_fish_detected_while_purple_surf_lace_rejected(self) -> None:
        if not hasattr(cv_mod.cv2, "cvtColor"):
            self.skipTest("requires real OpenCV runtime")
        # Dark night ocean (BGR=(70, 50, 24) -> H~103, S~167, V~70) with shore grass on bottom.
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[:, :] = (70, 50, 24)
        frame[500:, :] = (58, 108, 48)  # night grass shore

        # Real underwater night fish: neutral/cyan-shifted bright Fresnel rim (H~102, V~90).
        cv_mod.cv2.ellipse(frame, (620, 240), (24, 12), 0, 0, 360, (86, 62, 32), -1)
        cv_mod.cv2.ellipse(frame, (620, 240), (24, 12), 0, 0, 360, (96, 70, 36), 2)

        # Moonlight purple-indigo surf foam patch (H~107, dH=+4, V~94) -> must be rejected.
        cv_mod.cv2.ellipse(frame, (920, 240), (26, 14), 0, 0, 360, (94, 56, 34), -1)

        ocean = cv_mod.segment_open_ocean(frame)
        fishes = cv_mod.detect_fish_shadows(frame, ocean_mask=ocean)

        self.assertEqual(int(ocean[240, 620]), 255)
        self.assertEqual(len(fishes), 1)
        self.assertAlmostEqual(fishes[0].cx, 620.0, delta=15.0)
        self.assertAlmostEqual(fishes[0].cy, 240.0, delta=15.0)

    def test_peak_crimson_plum_sunset_ocean_and_inland_rejection(self) -> None:
        if not hasattr(cv_mod.cv2, "cvtColor"):
            self.skipTest("requires real OpenCV runtime")
        # Peak crimson-plum sunset reflection ocean on top + red sunset beach on bottom.
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[:380, :] = (50, 54, 78)  # muted low-sat plum sunset ocean (R-B=28, S~92, V=78)
        frame[380:, :] = (48, 62, 142)  # saturated red sunset sand (S~169, R-B=94)
        # Cool dark fish breaking red sky glare in plum sunset ocean.
        cv_mod.cv2.ellipse(frame, (720, 220), (30, 14), 0, 0, 360, (54, 48, 46), -1)

        ocean = cv_mod.segment_open_ocean(frame)
        fishes = cv_mod.detect_fish_shadows(frame, ocean_mask=ocean)

        self.assertEqual(int(ocean[220, 720]), 255)
        self.assertEqual(int(ocean[560, 720]), 0)  # red sand excluded
        self.assertEqual(len(fishes), 1)
        self.assertAlmostEqual(fishes[0].cx, 720.0, delta=15.0)

        # Inland beige tiled plaza must never trigger sunset ocean segmentation.
        plaza = np.full((720, 1280, 3), (85, 115, 135), dtype=np.uint8)
        self.assertEqual(int(np.count_nonzero(cv_mod.segment_open_ocean(plaza))), 0)


if __name__ == "__main__":
    unittest.main()
