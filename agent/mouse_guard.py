"""Pre-borrow user-activity yielding and guarded cursor borrowing for background input.

Adapted from MaaNikki's seamless background touch scheme:
- Never steals OS foreground focus.
- Yields politely when the user is holding a mouse button or actively moving the cursor.
- Temporarily borrows the physical cursor under Per-Monitor DPI awareness (with optional
  ClipCursor containment), lets the target window receive WM_MOUSEMOVE + WM_LBUTTONDOWN/UP,
  and restores the user's cursor position immediately in ``finally``.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import ctypes
from ctypes import wintypes
import os
import threading
import time as wall_time


_DEFAULT_MOVE_YIELD_S = 0.35
_DEFAULT_BUTTON_YIELD_S = 1.50
_USER_IDLE_THRESHOLD_MS = 150
_STILL_SAMPLES_REQUIRED = 3
_MOUSE_VKS = (0x01, 0x02, 0x04, 0x05, 0x06)  # L, R, M, X1, X2


class _LastInputInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
    ]


def _make_win32_apis():
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    u32.GetAsyncKeyState.restype = ctypes.c_short
    u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    u32.GetCursorPos.restype = wintypes.BOOL
    u32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    u32.SetCursorPos.restype = wintypes.BOOL
    u32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LastInputInfo)]
    u32.GetLastInputInfo.restype = wintypes.BOOL
    u32.ClipCursor.argtypes = [ctypes.POINTER(wintypes.RECT)]
    u32.ClipCursor.restype = wintypes.BOOL
    u32.GetClipCursor.argtypes = [ctypes.POINTER(wintypes.RECT)]
    u32.GetClipCursor.restype = wintypes.BOOL

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetTickCount.argtypes = []
    k32.GetTickCount.restype = wintypes.DWORD
    return u32, k32


_WIN32_APIS: tuple | None = None
_WIN32_LOCK = threading.Lock()


def _apis():
    global _WIN32_APIS
    if os.name != "nt":
        return None
    with _WIN32_LOCK:
        if _WIN32_APIS is None:
            _WIN32_APIS = _make_win32_apis()
        return _WIN32_APIS


def _any_mouse_button_down(u32) -> bool:
    for vk in _MOUSE_VKS:
        if (u32.GetAsyncKeyState(vk) & 0x8000) != 0:
            return True
    return False


def _cursor_point(u32) -> tuple[int, int] | None:
    pt = wintypes.POINT()
    if not u32.GetCursorPos(ctypes.byref(pt)):
        return None
    return int(pt.x), int(pt.y)


def _last_input_age_ms(u32, k32) -> int | None:
    info = _LastInputInfo()
    info.cbSize = ctypes.sizeof(_LastInputInfo)
    if not u32.GetLastInputInfo(ctypes.byref(info)):
        return None
    now_tick = int(k32.GetTickCount())
    return (now_tick - int(info.dwTime)) & 0xFFFFFFFF


def _sleep_checked(seconds: float, stopped=None, ready=None) -> bool:
    if seconds <= 0:
        return not (stopped and stopped()) and (ready is None or bool(ready()))
    deadline = wall_time.monotonic() + seconds
    while True:
        if stopped and stopped():
            return False
        if ready is not None and not ready():
            return False
        rem = deadline - wall_time.monotonic()
        if rem <= 0:
            return True
        wall_time.sleep(min(0.015, rem))


def yield_for_user_mouse(
    *,
    stopped=None,
    ready=None,
    per_monitor_dpi=None,
    move_budget_s: float = _DEFAULT_MOVE_YIELD_S,
    button_budget_s: float = _DEFAULT_BUTTON_YIELD_S,
) -> bool:
    """Wait briefly when the user is holding a mouse button or actively sweeping the cursor."""
    pair = _apis()
    if pair is None:
        return True
    u32, k32 = pair
    dpi_ctx = per_monitor_dpi if per_monitor_dpi is not None else nullcontext
    button_deadline = wall_time.monotonic() + max(0.0, float(button_budget_s))
    move_deadline = wall_time.monotonic() + max(0.0, float(move_budget_s))

    saw_button_down = False
    while _any_mouse_button_down(u32):
        saw_button_down = True
        if wall_time.monotonic() >= button_deadline:
            return not (stopped and stopped()) and (ready is None or bool(ready()))
        if not _sleep_checked(0.015, stopped, ready):
            return False

    if saw_button_down:
        if not _sleep_checked(0.04, stopped, ready):
            return False
        while _any_mouse_button_down(u32) and wall_time.monotonic() < button_deadline:
            if not _sleep_checked(0.015, stopped, ready):
                return False

    age_ms = _last_input_age_ms(u32, k32)
    if age_ms is not None and age_ms >= _USER_IDLE_THRESHOLD_MS:
        return True

    with dpi_ctx():
        prev = _cursor_point(u32)
    if prev is None:
        return True

    saw_motion = False
    still_count = 0
    while wall_time.monotonic() < move_deadline:
        if not _sleep_checked(0.02, stopped, ready):
            return False
        if _any_mouse_button_down(u32):
            while _any_mouse_button_down(u32) and wall_time.monotonic() < button_deadline:
                if not _sleep_checked(0.015, stopped, ready):
                    return False
            if not _sleep_checked(0.04, stopped, ready):
                return False
            return not (stopped and stopped()) and (ready is None or bool(ready()))
        with dpi_ctx():
            cur = _cursor_point(u32)
        if cur is None:
            return True
        if cur == prev:
            if not saw_motion:
                return True
            still_count += 1
            if still_count >= _STILL_SAMPLES_REQUIRED:
                return True
        else:
            saw_motion = True
            still_count = 0
            prev = cur

    return not (stopped and stopped()) and (ready is None or bool(ready()))


class BorrowLease:
    """Active cursor-borrow lease returned by guarded_borrowed_cursor."""

    def __init__(self, ok: bool):
        self.ok = bool(ok)

    def __bool__(self) -> bool:
        return self.ok


def _apply_clip_fallback(u32, clip_rect: tuple[int, int, int, int] | None):
    if clip_rect is None:
        return False, None
    prev = wintypes.RECT()
    has_prev = bool(u32.GetClipCursor(ctypes.byref(prev)))
    rect = wintypes.RECT(int(clip_rect[0]), int(clip_rect[1]), int(clip_rect[2]), int(clip_rect[3]))
    if not u32.ClipCursor(ctypes.byref(rect)):
        return False, None
    return True, (prev if has_prev else None)


@contextmanager
def guarded_borrowed_cursor(
    screen_x: int,
    screen_y: int,
    *,
    enabled: bool = True,
    clickable_check=None,
    per_monitor_dpi=None,
    stopped=None,
    ready=None,
    clip_rect: tuple[int, int, int, int] | None = None,
    yield_user: bool = True,
):
    """Yield for active user mouse input, briefly move cursor to target, and restore cleanly."""
    if not enabled:
        yield BorrowLease(True)
        return
    pair = _apis()
    if pair is None:
        yield BorrowLease(False)
        return
    u32, _ = pair
    if clickable_check is not None and not clickable_check(screen_x, screen_y):
        yield BorrowLease(False)
        return

    dpi_ctx = per_monitor_dpi if per_monitor_dpi is not None else nullcontext
    if yield_user:
        if not yield_for_user_mouse(stopped=stopped, ready=ready, per_monitor_dpi=dpi_ctx):
            yield BorrowLease(False)
            return
        if clickable_check is not None and not clickable_check(screen_x, screen_y):
            yield BorrowLease(False)
            return

    # Avoid trapping an active user button hold if they kept holding past the yield budget.
    if _any_mouse_button_down(u32):
        clip_rect = None

    clipped = False
    prev_clip = None
    if clip_rect is not None:
        clipped, prev_clip = _apply_clip_fallback(u32, clip_rect)

    saved = wintypes.POINT()
    restore_cursor = False
    try:
        with dpi_ctx():
            restore_cursor = bool(u32.GetCursorPos(ctypes.byref(saved)))
            u32.SetCursorPos(int(screen_x), int(screen_y))
    except Exception:
        if clipped:
            u32.ClipCursor(ctypes.byref(prev_clip) if prev_clip is not None else None)
        raise

    try:
        yield BorrowLease(True)
    finally:
        try:
            if restore_cursor:
                with dpi_ctx():
                    u32.SetCursorPos(int(saved.x), int(saved.y))
        finally:
            if clipped:
                u32.ClipCursor(ctypes.byref(prev_clip) if prev_clip is not None else None)
