"""Shared OpenCV tool-catch vision helpers (赶海钳 / 捕虫网) for 《星布谷地》(Petit Planet).

Kept in a registration-free module so resident assist (`daily/exploration.py`)
can import it cleanly without re-running `@agent_action`.

Detection requires BOTH:
1. Bottom-right Left-Mouse action slot (second icon from the right) displays the
   expected white tool silhouette (`tongs_hud_mask.png` or `bug_hud_mask.png`) —
   background-invariant dual-threshold white-mask matching.
2. Central screen displays the matching yellow teardrop catch-ready icon
   (`tongs_catch_icon.png` or `bug_catch_icon.png`) — fast golden-yellow
   connected-component pre-filter + multi-scale masked template match.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from daily.runtime import RESOURCE


# Normalized 1280x720 ROIs calibrated from real 《星布谷地》 screenshots.
TOOL_HUD_ROI = (1116, 628, 76, 66)
CATCH_SEARCH_ROI = (240, 100, 800, 460)

TOOL_HUD_THRESHOLD = 0.72
CATCH_ICON_THRESHOLD = 0.72
CATCH_SCALES = (0.82, 0.90, 1.00, 1.10, 1.18)


@dataclass(frozen=True)
class CatchHit:
    tool_score: float
    icon_score: float
    scale: float
    box: tuple[int, int, int, int]


class ToolCatchVision:
    """Fast local OpenCV detector for left-click tool-catch prompts (1280x720)."""

    def __init__(
        self,
        hud_mask_name: str,
        catch_icon_name: str,
        image_root: Path = RESOURCE / "image" / "exploration",
    ):
        self._image_root = image_root
        self._hud_mask_name = hud_mask_name
        self._catch_icon_name = catch_icon_name
        self._tool_mask: np.ndarray | None = None
        self._catch_templates: list[tuple[float, np.ndarray, np.ndarray]] = []
        self._load_templates()

    def _load_templates(self) -> None:
        hud_path = self._image_root / self._hud_mask_name
        if hud_path.is_file():
            raw_mask = cv2.imdecode(np.fromfile(str(hud_path), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            if raw_mask is not None and raw_mask.ndim == 2 and raw_mask.size > 0:
                self._tool_mask = cv2.GaussianBlur(raw_mask.astype(np.float32), (3, 3), 0.6)

        catch_path = self._image_root / self._catch_icon_name
        if catch_path.is_file():
            raw_catch = cv2.imdecode(np.fromfile(str(catch_path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
            if raw_catch is not None and raw_catch.ndim == 3 and raw_catch.shape[2] == 4:
                bgr = np.ascontiguousarray(raw_catch[:, :, :3])
                alpha = np.ascontiguousarray(raw_catch[:, :, 3])
                th, tw = bgr.shape[:2]
                for scale in CATCH_SCALES:
                    sw = max(16, int(round(tw * scale)))
                    sh = max(16, int(round(th * scale)))
                    interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
                    tb = bgr if abs(scale - 1.0) < 1e-6 else cv2.resize(bgr, (sw, sh), interpolation=interp)
                    ta = alpha if abs(scale - 1.0) < 1e-6 else cv2.resize(alpha, (sw, sh), interpolation=cv2.INTER_NEAREST)
                    m3 = cv2.merge([ta, ta, ta])
                    self._catch_templates.append((scale, np.ascontiguousarray(tb), np.ascontiguousarray(m3)))

    @property
    def ready(self) -> bool:
        return self._tool_mask is not None and bool(self._catch_templates)

    def tool_hud_score(self, frame: np.ndarray) -> float:
        """Return template correlation score for the bottom-right LMB tool silhouette."""
        if self._tool_mask is None or frame is None or frame.ndim != 3:
            return 0.0
        rx, ry, rw, rh = TOOL_HUD_ROI
        if frame.shape[0] < ry + rh or frame.shape[1] < rx + rw:
            return 0.0
        crop = frame[ry : ry + rh, rx : rx + rw]
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        best = 0.0
        # Dual white thresholds stay robust across both dark terrain and bright sunlit sand.
        for s_max, v_min in ((55, 205), (35, 225)):
            wmask = cv2.inRange(
                hsv,
                np.array([0, 0, v_min], dtype=np.uint8),
                np.array([179, s_max, 255], dtype=np.uint8),
            )
            if int(cv2.countNonZero(wmask)) < 80:
                continue
            blurred = cv2.GaussianBlur(wmask.astype(np.float32), (3, 3), 0.6)
            score = float(cv2.minMaxLoc(cv2.matchTemplate(blurred, self._tool_mask, cv2.TM_CCOEFF_NORMED))[1])
            if np.isfinite(score) and score > best:
                best = score
        return best

    def has_tool_equipped(self, frame: np.ndarray) -> bool:
        return self.tool_hud_score(frame) >= TOOL_HUD_THRESHOLD

    def detect_catch_icon(self, frame: np.ndarray) -> tuple[float, float, tuple[int, int, int, int]] | None:
        """Detect the yellow teardrop catch-ready icon in the central screen."""
        if not self._catch_templates or frame is None or frame.ndim != 3:
            return None
        rx, ry, rw, rh = CATCH_SEARCH_ROI
        if frame.shape[0] < ry + rh or frame.shape[1] < rx + rw:
            return None
        crop = frame[ry : ry + rh, rx : rx + rw]
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        yel = cv2.inRange(
            hsv,
            np.array([18, 110, 160], dtype=np.uint8),
            np.array([35, 255, 255], dtype=np.uint8),
        )
        num, _, stats, _ = cv2.connectedComponentsWithStats(yel)
        best_score = 0.0
        best_scale = 1.0
        best_box: tuple[int, int, int, int] | None = None

        for idx in range(1, num):
            cx, cy, cw, ch, area = (int(v) for v in stats[idx])
            if area < 280 or area > 4500 or cw < 24 or ch < 24 or cw > 90 or ch > 95:
                continue
            aspect = cw / max(1, ch)
            if not (0.65 <= aspect <= 1.35):
                continue
            px0 = max(0, cx - 10)
            py0 = max(0, cy - 10)
            px1 = min(rw, cx + cw + 10)
            py1 = min(rh, cy + ch + 10)
            sub = crop[py0:py1, px0:px1]
            for scale, tpl_bgr, tpl_mask in self._catch_templates:
                sh, sw = tpl_bgr.shape[:2]
                if sub.shape[0] < sh or sub.shape[1] < sw:
                    continue
                cc_map = cv2.matchTemplate(sub, tpl_bgr, cv2.TM_CCOEFF_NORMED, mask=tpl_mask)
                _, max_val, _, max_loc = cv2.minMaxLoc(cc_map)
                if not np.isfinite(max_val):
                    continue
                score = float(max_val)
                if score > best_score:
                    best_score = score
                    best_scale = scale
                    best_box = (rx + px0 + int(max_loc[0]), ry + py0 + int(max_loc[1]), sw, sh)

        if best_box is None or best_score < CATCH_ICON_THRESHOLD:
            return None
        return (best_score, best_scale, best_box)

    def detect(self, frame: np.ndarray) -> CatchHit | None:
        """Return `CatchHit` only when BOTH expected tool HUD icon and yellow catch icon are present."""
        if not self.ready:
            return None
        tool_score = self.tool_hud_score(frame)
        if tool_score < TOOL_HUD_THRESHOLD:
            return None
        hit = self.detect_catch_icon(frame)
        if hit is None:
            return None
        icon_score, scale, box = hit
        return CatchHit(tool_score=tool_score, icon_score=icon_score, scale=scale, box=box)


class TongsVision(ToolCatchVision):
    """Tidal-flat tongs (`赶海钳`) catch detector."""

    def __init__(self, image_root: Path = RESOURCE / "image" / "exploration"):
        super().__init__("tongs_hud_mask.png", "tongs_catch_icon.png", image_root=image_root)


class BugNetVision(ToolCatchVision):
    """Bug net (`捕虫网`) catch detector."""

    def __init__(self, image_root: Path = RESOURCE / "image" / "exploration"):
        super().__init__("bug_hud_mask.png", "bug_catch_icon.png", image_root=image_root)
