"""Semantic game inputs shared by tasks and routes for Petit Planet."""
from __future__ import annotations

from dataclasses import dataclass
import re

from client_config import node_action_params


# Semantic bindings for 《星布谷地》(Petit Planet) PC client.
# Exact in-game defaults for some shortcuts are stored in encrypted AssetBundles,
# so UI-configurable bindings override these fallbacks via MaaPetit_Key_* nodes.
DEFAULTS: dict[str, tuple[str, str]] = {
    # Core UI & Phone shortcuts
    "phone": ("Tab", "手机"),
    "map": ("M", "地图"),
    "backpack": ("B", "背包"),
    "footprints": ("L", "络米足迹"),
    "memo": ("J", "备忘录／任务"),
    "camera": ("P", "相机"),
    "chat": ("Enter", "打开聊天"),
    "menu": ("Esc", "菜单／返回"),
    # World interaction & tools
    "interact": ("F", "交互／拾取"),
    "tool_ring": ("T", "工具环"),
    "action_wheel": ("G", "反应动作"),
    "skip": ("Space", "跳过／确认"),
    "sprint": ("Shift", "加速走"),
    "jump": ("Space", "跳跃／跨越"),
    # Movement
    "forward": ("W", "前进"),
    "left": ("A", "左移"),
    "backward": ("S", "后退"),
    "right": ("D", "右移"),
    # Primary / secondary tool actions
    "primary_action": ("MouseLeft", "主要动作／使用工具"),
    "secondary_action": ("MouseRight", "次要动作／取消"),
}

NODE_ALIASES: dict[str, str] = {
    "phone": "MaaPetit_Key_Phone",
    "map": "MaaPetit_Key_Map",
    "backpack": "MaaPetit_Key_Backpack",
    "footprints": "MaaPetit_Key_Footprints",
    "memo": "MaaPetit_Key_Memo",
    "camera": "MaaPetit_Key_Camera",
    "chat": "MaaPetit_Key_Chat",
    "menu": "MaaPetit_Key_Menu",
    "interact": "MaaPetit_Key_Interact",
    "tool_ring": "MaaPetit_Key_ToolRing",
    "action_wheel": "MaaPetit_Key_ActionWheel",
    "skip": "MaaPetit_Key_Skip",
    "sprint": "MaaPetit_Key_Sprint",
    "jump": "MaaPetit_Key_Jump",
}

MOVEMENT = {"forward", "left", "backward", "right"}
MACRO_KEYS = MOVEMENT | {"jump", "sprint", "primary_action"}
SPECIAL = {
    "ESC": 27, "ESCAPE": 27, "SPACE": 32, "ENTER": 13, "RETURN": 13,
    "BACKSPACE": 8, "TAB": 9, "SHIFT": 16, "CTRL": 17, "CONTROL": 17,
    "ALT": 18, "CAPSLOCK": 20, "UP": 38, "DOWN": 40, "LEFT": 37, "RIGHT": 39,
    "INSERT": 45, "DELETE": 46, "HOME": 36, "END": 35, "PAGEUP": 33, "PAGEDOWN": 34,
    "LSHIFT": 160, "RSHIFT": 161, "LCTRL": 162, "RCTRL": 163, "LALT": 164, "RALT": 165,
    "WIN": 91, "META": 91, "LWIN": 91, "RWIN": 92, "APPS": 93,
    "PAUSE": 19, "PRINTSCREEN": 44, "NUMLOCK": 144, "SCROLLLOCK": 145,
    "BACKQUOTE": 192, "MINUS": 189, "EQUAL": 187, "BRACKETLEFT": 219,
    "BRACKETRIGHT": 221, "BACKSLASH": 220, "SEMICOLON": 186, "QUOTE": 222,
    "COMMA": 188, "PERIOD": 190, "SLASH": 191,
    "NUMPADADD": 107, "NUMPADSUBTRACT": 109, "NUMPADMULTIPLY": 106,
    "NUMPADDIVIDE": 111, "NUMPADDECIMAL": 110,
}
MOUSE = {
    "MOUSELEFT": 0, "MOUSERIGHT": 1, "MOUSEMIDDLE": 2,
    "MOUSEX1": 3, "MOUSEX2": 4, "THUMB1": 3, "THUMB2": 4,
    "左键": 0, "右键": 1, "中键": 2, "侧键1": 3, "侧键2": 4,
}


@dataclass(frozen=True)
class Binding:
    kind: str
    code: int


def parse_key(value: str) -> Binding:
    if not isinstance(value, str):
        raise ValueError("请输入单个键名。")
    name = value.strip().upper()
    if name in MOUSE:
        return Binding("mouse", MOUSE[name])
    if re.fullmatch(r"[A-Z0-9]", name):
        return Binding("key", ord(name))
    if name in SPECIAL:
        return Binding("key", SPECIAL[name])
    if re.fullmatch(r"F([1-9]|1[0-9]|2[0-4])", name):
        return Binding("key", 111 + int(name[1:]))
    if re.fullmatch(r"NUMPAD[0-9]", name):
        return Binding("key", 96 + int(name[-1]))
    raise ValueError("键名无效；支持字母、数字、F1–F24、Space、Esc、Enter、Backspace、Shift 和鼠标键，不支持组合键。")


def node_name(name: str) -> str:
    if name in NODE_ALIASES:
        return NODE_ALIASES[name]
    parts = "".join(part.capitalize() for part in name.split("_") if part)
    return "MaaPetit_Key_" + parts


class GameKeys:
    def __init__(self, context=None, values=None):
        self.context = context
        self.values = values or {}
        self.cache: dict[str, Binding] = {}

    def get(self, name: str) -> Binding:
        if name not in DEFAULTS:
            raise ValueError(f"未登记的游戏动作：{name}。")
        if name not in self.cache:
            value = self.values.get(name, DEFAULTS[name][0])
            if self.context is not None:
                params = node_action_params(self.context, node_name(name))
                value = params.get("key", params.get("value", value))
            try:
                self.cache[name] = parse_key(value)
            except ValueError as error:
                raise ValueError(f"游戏键位“{DEFAULTS[name][1]}”：{error}") from error
        return self.cache[name]

    def movement(self) -> set[int]:
        keys = [self.get(name) for name in ("forward", "left", "backward", "right")]
        if any(key.kind != "key" for key in keys) or len(set(keys)) != 4:
            raise ValueError("四个移动方向必须设置为不同的键盘按键。")
        return {key.code for key in keys}
