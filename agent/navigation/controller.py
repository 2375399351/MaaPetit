from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import re
from task_control import task_time as time

from .models import GameWindowClosed, NavigationError
from game_keys import Binding, GameKeys, MACRO_KEYS


MAX_CAMERA_PIXELS = 8192


class MouseEvent(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class InputPayload(ctypes.Union):
    # Windows x64 INPUT's largest member is MOUSEINPUT (32 bytes).
    _fields_ = [("mouse", MouseEvent), ("alignment", ctypes.c_byte*32)]


class MouseInput(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("payload", InputPayload)]


def send_mouse(user32, flags, *, dx=0, dy=0, data=0):
    event = MouseInput(type=0, payload=InputPayload(mouse=MouseEvent(
        dx=dx, dy=dy, mouseData=data, dwFlags=flags)))
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(MouseInput), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    return user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(event)) == 1


class ForegroundInput:
    """Bounded Maa key pulses. Stop/focus loss always releases held keys."""
    def __init__(self, controller, stopped, ready=lambda: True, bindings=None):
        self.controller = controller
        self.stopped = stopped
        self.ready = ready
        self.held = set()
        self.buttons = set()
        self.bindings = bindings or GameKeys()
        if os.name != "nt":
            raise NavigationError("前台导航仅支持 Windows 游戏窗口。")
        # Controller.info is forwarded by MaaAgentServer; Toolkit enumeration
        # is not. Bind to the client's actual HWND, never an independently found
        # window or the current foreground window.
        try:
            info = controller.info
        except (OSError, RuntimeError, ValueError, TypeError, AttributeError) as error:
            raise NavigationError("无法读取当前连接的游戏窗口，请重新连接后再试。") from error
        hwnd = info.get("hwnd") if isinstance(info, dict) else None
        if (not isinstance(info, dict) or info.get("type") != "win32" or type(hwnd) is not int
                or not 0 < hwnd < 2**(ctypes.sizeof(ctypes.c_void_p)*8)):
            raise NavigationError("当前连接没有有效的 Windows 游戏窗口，导航已停止。")
        self.hwnd = hwnd
        from maa.define import MaaWin32ScreencapMethodEnum
        capture_method = info.get("screencap_method", 0)
        screen_methods = int(MaaWin32ScreencapMethodEnum.Foreground
                             | MaaWin32ScreencapMethodEnum.DXGI_DesktopDup)
        self.capture_requires_foreground = bool(type(capture_method) is int
                                                and capture_method & screen_methods)
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.GetForegroundWindow.argtypes = []
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.IsWindow.argtypes = [wintypes.HWND]
        self.user32.IsWindow.restype = wintypes.BOOL
        self.user32.IsIconic.argtypes = [wintypes.HWND]
        self.user32.IsIconic.restype = wintypes.BOOL
        self.user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        self.user32.MapVirtualKeyW.restype = wintypes.UINT
        self.user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.user32.PostMessageW.restype = wintypes.BOOL
        self.user32.SendMessageTimeoutW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        self.user32.SendMessageTimeoutW.restype = ctypes.c_size_t
        self.user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        self.user32.GetClientRect.restype = wintypes.BOOL
        self.user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        self.user32.GetWindowTextLengthW.restype = ctypes.c_int
        self.user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.GetWindowTextW.restype = ctypes.c_int
        self.user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.GetClassNameW.restype = ctypes.c_int
        if not self.user32.IsWindow(self.hwnd):
            raise GameWindowClosed("连接的游戏窗口已经关闭，请重新连接。")
        class_name = ctypes.create_unicode_buffer(257)
        if (not self.user32.GetClassNameW(self.hwnd, class_name, len(class_name))
                or class_name.value not in {"UnityWndClass", "UnrealWindow"}):
            raise NavigationError("当前连接的窗口不是游戏客户端，请重新连接星布谷地。")
        length = self.user32.GetWindowTextLengthW(self.hwnd)
        if not 0 < length <= 256:
            raise NavigationError("无法确认连接窗口的标题，导航已停止。")
        title = ctypes.create_unicode_buffer(length+1)
        if (not self.user32.GetWindowTextW(self.hwnd, title, len(title))
                or not re.fullmatch(r"\s*(Petit Planet|星布谷地)\s*", title.value)):
            raise NavigationError("当前连接的窗口不是星布谷地，导航已停止，请检查连接对象。")
        from task_control import active_session
        session = active_session()
        if session is not None:
            session.register(self)

    def window_alive(self):
        return bool(self.user32.IsWindow(self.hwnd))

    def minimized(self):
        return bool(self.user32.IsIconic(self.hwnd))

    def foreground(self):
        return bool(self.user32.IsWindow(self.hwnd) and self.user32.GetForegroundWindow() == self.hwnd)

    def check(self):
        if self.stopped():
            raise NavigationError("已停止导航。")
        from task_control import active_session
        session = active_session()
        if session is not None:
            session.wait(self, require_foreground=True)
        elif not self.foreground():
            self.release()
            while not self.foreground():
                if self.stopped():
                    raise NavigationError("任务已停止。")
                if not self.user32.IsWindow(self.hwnd):
                    raise GameWindowClosed("连接的游戏窗口已经关闭，请重新连接。")
                time.sleep(.05)

    def _wake_background_window(self, pause=None):
        """Notify an unfocused Unity window via WM_ACTIVATE(WA_ACTIVE) without stealing OS focus.

        Follows MaaFramework (`InputUtils.h::send_activate_message`) and BetterGI
        (`PostMessageSimulator.Activate`): deliver WM_ACTIVATE synchronously (with a
        short timeout so a hung window can never block us) and yield ~15ms so Unity's
        WndProc updates its active flag before the input message arrives.
        """
        if not self.foreground():
            result = ctypes.c_size_t(0)
            # SMTO_ABORTIFHUNG = 0x0002, timeout = 50ms
            ok = self.user32.SendMessageTimeoutW(
                self.hwnd, 0x0006, 1, 0, 0x0002, 50, ctypes.byref(result)
            )
            if not ok:
                self.user32.PostMessageW(self.hwnd, 0x0006, 1, 0)
            if pause is not None:
                pause(0.015)
            else:
                time.sleep(0.015)

    def click_window_key(self, key, pause, seconds=.05):
        """Post a window-scoped key pulse (WM_ACTIVATE + WM_KEYDOWN + WM_CHAR + WM_KEYUP)."""
        if type(key) is not int or not 0 < key < 256 or not .01 <= seconds <= 1:
            raise NavigationError("后台按键参数无效。")
        if self.stopped() or not self.user32.IsWindow(self.hwnd) or self.user32.IsIconic(self.hwnd):
            return False
        self._wake_background_window(pause)
        if self.stopped() or not self.user32.IsWindow(self.hwnd) or self.user32.IsIconic(self.hwnd):
            return False
        scan = self.user32.MapVirtualKeyW(key, 4)  # MAPVK_VK_TO_VSC_EX
        extended = (scan >> 8) in (0xE0, 0xE1)
        flags = 1 | ((scan & 0xFF) << 16) | (int(extended) << 24)
        # Alt uses WM_SYSKEY*, other configured keys use WM_KEY*.
        down, up = (0x0104, 0x0105) if key in (18, 164, 165) else (0x0100, 0x0101)
        if not self.user32.PostMessageW(self.hwnd, down, key, flags):
            raise NavigationError(f"无法向游戏窗口发送后台按键（错误 {ctypes.get_last_error()}）。")
        # Mirror BetterGI's PostMessageSimulator: emit WM_CHAR for character/space keys.
        if down == 0x0100 and (key == 0x20 or 0x30 <= key <= 0x5A):
            self.user32.PostMessageW(self.hwnd, 0x0102, key, flags)
        try:
            return pause(seconds)
        finally:
            # Even Stop during the pulse must enqueue the matching window-only up.
            # Never use global key_up here: it could affect the user's active app.
            if self.user32.IsWindow(self.hwnd):
                if not self.user32.PostMessageW(self.hwnd, up, key, flags | 0xC0000000):
                    raise NavigationError(f"无法释放游戏窗口的后台按键（错误 {ctypes.get_last_error()}）。")

    def click_window_pos(self, x, y, pause, seconds=.06, *, ref_size=(1280, 720)):
        """Post a window-scoped left click without moving the real cursor or stealing focus."""
        if not .01 <= seconds <= 1:
            raise NavigationError("后台点击时长参数无效。")
        if self.stopped() or not self.user32.IsWindow(self.hwnd) or self.user32.IsIconic(self.hwnd):
            return False
        rect = wintypes.RECT()
        if not self.user32.GetClientRect(self.hwnd, ctypes.byref(rect)):
            return False
        width = rect.right - rect.left
        height = rect.bottom - rect.top
        if width <= 0 or height <= 0:
            return False
        ref_w, ref_h = ref_size
        px = max(0, min(width - 1, int(round(float(x) * width / ref_w))))
        py = max(0, min(height - 1, int(round(float(y) * height / ref_h))))
        lparam = ((py & 0xFFFF) << 16) | (px & 0xFFFF)
        self._wake_background_window(pause)
        if self.stopped() or not self.user32.IsWindow(self.hwnd) or self.user32.IsIconic(self.hwnd):
            return False
        if not self.user32.PostMessageW(self.hwnd, 0x0201, 0x0001, lparam):
            raise NavigationError(f"无法向游戏窗口发送后台点击（错误 {ctypes.get_last_error()}）。")
        try:
            return pause(seconds)
        finally:
            if self.user32.IsWindow(self.hwnd):
                self.user32.PostMessageW(self.hwnd, 0x0202, 0, lparam)

    @property
    def generation(self):
        from task_control import active_session
        session = active_session()
        return session.generation if session else 0

    def release(self):
        # Maa Seize's key_up can refocus the game. Direct ups on focus loss avoid
        # stealing focus while still preventing globally stuck movement keys.
        for key in list(self.held):
            self.release_key(key)
        for button in list(self.buttons):
            self.release_mouse(button)

    def face_camera(self):
        """Align the character to the camera with a brief Ctrl+forward pulse."""
        forward = self.bindings.get("forward")
        control = Binding("key", 17)
        if forward.kind != "key" or forward.code in {17, 162, 163}:
            raise NavigationError("朝向对齐需要前进键为 Ctrl 以外的键盘按键。")
        self.check()
        if not self.ready():
            raise NavigationError("当前不是可移动的主界面，未调整角色朝向。")
        self.release()
        generation = self.generation
        hold, settle = .08, .4
        try:
            self._down(control)
            if self.generation != generation:
                raise NavigationError("调整朝向时游戏前台发生变化，请重新确认朝向。")
            started = time.monotonic()
            self._down(forward)
            # Count key-down submission time within the short pulse. Never
            # restore a held W after focus loss or perform OCR while holding it.
            self.wait(max(0, hold-(time.monotonic()-started)), restore=False)
        finally:
            # Release W before Ctrl so cleanup cannot leave ordinary forward
            # movement held. These releases also work after Stop/focus loss.
            try:
                self.release_key(forward.code)
                released_at = time.monotonic()
            finally:
                self.release_key(control.code)
        self.wait(settle, restore=False)
        if self.generation != generation:
            raise NavigationError("调整朝向时游戏前台发生变化，请重新确认朝向。")
        return {"hold_seconds": hold, "settle_seconds": settle,
                "forward_input_seconds": released_at-started}

    def release_key(self, key):
        if key not in self.held:
            return
        try:
            if self.foreground():
                try:
                    released = self.controller.post_key_up(key).wait().succeeded
                except (OSError, RuntimeError, ValueError):
                    released = False
                if not released:
                    self.force_key_up(key)
            else:
                self.force_key_up(key)
        finally:
            self.held.discard(key)

    def release_mouse(self, button):
        if button not in self.buttons:
            return
        try:
            if self.foreground():
                try:
                    released = self.controller.post_touch_up(button).wait().succeeded
                except (OSError, RuntimeError, ValueError):
                    released = False
                if not released:
                    self.force_mouse_up(button)
            else:
                self.force_mouse_up(button)
        finally:
            self.buttons.discard(button)

    def click_mouse(self, button, seconds=.05):
        """Pulse a scene button without moving the cursor or releasing movement."""
        if button not in (0, 1, 2, 3, 4) or not .01 <= seconds <= 1:
            raise NavigationError("鼠标点击参数无效。")
        self.check()
        if button in self.buttons:
            raise NavigationError("该鼠标按键正在按住，不能重复点击。")
        try:
            self.mouse_down(button)
            self.wait(seconds, restore=False)
            self.check()
            return True
        finally:
            self.release_mouse(button)

    def force_key_up(self, key):
        # Cleanup only: do not require a working Agent channel or refocus.
        extended = key in {33, 34, 35, 36, 37, 38, 39, 40, 45, 46, 163, 165}
        self.user32.keybd_event(key, 0, 0x0002 | (0x0001 if extended else 0), 0)

    def force_mouse_up(self, button):
        self.user32.mouse_event({0: 0x0004, 1: 0x0010, 2: 0x0040, 3: 0x0100, 4: 0x0100}[button],
                                0, 0, button-2 if button >= 3 else 0, 0)

    def hold(self, key, seconds):
        """Press any registered game action, for route-authored key steps."""
        binding = self.bindings.get(key)
        self._down(binding)
        try:
            self.wait(seconds)
        finally:
            self._up(binding)

    def key_down(self, key):
        if key not in MACRO_KEYS:
            raise NavigationError("宏按键未登记。")
        self.check()
        self._down(self.bindings.get(key))

    def _down(self, binding):
        self.check()
        if binding.kind == "key" and binding.code in self.held:
            return
        if binding.kind == "mouse":
            if binding.code in self.buttons:
                return
            self.mouse_down(binding.code)
            return
        self.held.add(binding.code)
        if not self.controller.post_key_down(binding.code).wait().succeeded:
            raise NavigationError("宏按键输入失败。")

    def key_up(self, key):
        if key not in MACRO_KEYS:
            raise NavigationError("宏按键未登记。")
        self.check()
        binding = self.bindings.get(key)
        if binding.kind == "mouse":
            if binding.code in self.buttons:
                self.mouse_up(binding.code)
            return
        if binding.code not in self.held:
            return
        if not self.controller.post_key_up(binding.code).wait().succeeded:
            raise NavigationError("宏按键释放失败。")
        self.held.discard(binding.code)

    def _up(self, binding):
        self.check()
        if binding.kind == "mouse":
            if binding.code in self.buttons:
                self.mouse_up(binding.code)
        elif binding.code in self.held:
            if not self.controller.post_key_up(binding.code).wait().succeeded:
                raise NavigationError("按键释放失败。")
            self.held.discard(binding.code)

    def mouse_down(self, button=0):
        if button not in (0, 1, 2, 3, 4):
            raise NavigationError("鼠标按键未登记。")
        self.check()
        self.buttons.add(button)
        # Maa Seize touch_down relocates the cursor before pressing. Scene
        # buttons must only press, otherwise that warp can turn the camera.
        flags = {0: 0x0002, 1: 0x0008, 2: 0x0020, 3: 0x0080, 4: 0x0080}[button]
        if not send_mouse(self.user32, flags, data=button-2 if button >= 3 else 0):
            raise NavigationError("鼠标动作输入失败。")

    def mouse_up(self, button=0):
        if button not in self.buttons:
            raise NavigationError("鼠标按键尚未按下。")
        self.check()
        if not self.controller.post_touch_up(button).wait().succeeded:
            raise NavigationError("鼠标动作释放失败。")
        self.buttons.discard(button)

    def wait(self, seconds, *, restore=True):
        if not 0 <= seconds <= 8:
            raise NavigationError("动作等待时间超出限制。")
        keys, buttons = set(self.held), set(self.buttons)
        generation = self.generation
        deadline = time.monotonic()+seconds
        while time.monotonic() < deadline:
            self.check()
            if restore and self.generation != generation:
                generation = self.generation
                # A bounded macro/ability hold resumes only its remaining
                # active duration. Navigation movement replans separately.
                from game_keys import Binding
                for key in keys:
                    self._down(Binding("key", key))
                for button in buttons:
                    self.mouse_down(button)
            time.sleep(min(.05, max(0, deadline-time.monotonic())))


def relative_camera(controller, dx: int, dy: int) -> bool:
    """Prefer native Maa relative motion; bounded fallback for older Seize builds.

    This is part of the application, not a computer-use testing workaround.
    No background or arbitrary-window injection is supported.
    """
    if (type(dx) is not int or type(dy) is not int
            or abs(dx) > MAX_CAMERA_PIXELS or abs(dy) > 300):
        return False
    adapter = ForegroundInput(controller, lambda: False)
    from task_control import active_session
    if active_session() is not None:
        adapter.check()
    if not adapter.foreground():
        return False
    if controller.post_relative_move(dx, dy).wait().succeeded:
        return True
    if active_session() is not None:
        adapter.check()
    if not adapter.foreground():
        return False
    return send_mouse(adapter.user32, 0x0001, dx=dx, dy=dy)

