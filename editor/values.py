"""Convert editor field values into validated actions without loading Tk or SDL."""

from __future__ import annotations

import math
from copy import deepcopy
from dataclasses import replace

from config_models import (
    ACTION_DISPATCH,
    MODIFIER_NAMES,
    ModifierAction,
    WheelAction,
    WheelSegment,
    check_number,
    validate_action,
)

ACTIONS = {
    "none": "无动作",
    "mouse_click": "鼠标点击",
    "mouse_move": "鼠标移动",
    "scroll": "滚轮",
    "analog_scroll": "模拟滚轮",
    "key": "键盘快捷键",
    "command": "执行命令",
    "wheel": "快捷菜单",
    "modifier": "按住切层",
    "caps_writer": "语音对讲",
}
POLICIES = {"断开并等待重连": "standby", "断开并退出": "exit"}
POINTERS = {"左摇杆": ("lx", "ly"), "右摇杆": ("rx", "ry"), "十字键": ("dx", "dy")}
MODIFIERS = ["cmd", "alt", "ctrl", "shift"]


def wheel_spec_to_action(spec: str) -> dict:
    spec = spec.strip()
    if not spec or spec == "none":
        return {"kind": "none"}
    if spec.startswith("run:"):
        return {"kind": "command", "command": spec[4:].strip()}
    if spec.startswith("click:"):
        return {"kind": "mouse_click", "button": spec[6:].strip()}
    if spec != "+" and spec.endswith("+") and not spec.endswith("++"):
        raise ValueError("请在 + 后填写按键")
    parts = [part.strip() for part in spec.split("+")]
    if spec.endswith("+"):
        parts = parts[:-2] + ["+"]
    if any(mod not in MODIFIER_NAMES for mod in parts[:-1]):
        raise ValueError("组合键请用 cmd、alt、ctrl 或 shift 加一个键名")
    return {"kind": "key", "key": parts[-1], "modifiers": parts[:-1]}


def wheel_action_to_spec(action: dict) -> str:
    kind = action.get("kind", action.get("type"))
    if kind == "key":
        return "+".join([*action.get("modifiers", []), action.get("key", "")])
    if kind == "command":
        return "run:" + action["command"]
    if kind == "mouse_click":
        return "click:" + action.get("button", "left")
    return ""


def _number(raw: str, label: str, minimum: float, maximum=math.inf):
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"请在「{label}」填写数字") from None
    check_number(label, value, minimum, maximum)
    return value


def action_for_kind(profile, layer, key, kind):
    previous = profile.get_action(layer, key)
    if previous.kind == kind:
        action = previous
    elif kind == "wheel":
        pointer = "十字键" if not profile.hardware.get("lx") else "左摇杆"
        x, y = POINTERS[pointer]
        action = WheelAction(
            pointer_x=x,
            pointer_y=y,
            segments=[
                WheelSegment(label=label, action=wheel_spec_to_action(spec))
                for label, spec in (
                    ("新建标签", "cmd+t"),
                    ("前进", "cmd+right"),
                    ("刷新", "cmd+r"),
                    ("后退", "cmd+left"),
                )
            ],
        )
    elif kind == "modifier":
        action = ModifierAction(target_layer=f"layer_{key}")
    else:
        action = ACTION_DISPATCH[kind]()
        if kind == "mouse_move" and key == "RIGHT_STICK":
            action.x_axis, action.y_axis = "rx", "ry"
        if kind == "analog_scroll":
            action.axis = key.lower()
    return action


def edited_action(prototype, data, modifiers, rows):
    action = deepcopy(prototype)
    for key, value in data.items():
        if key == "pointer":
            action.pointer_x, action.pointer_y = POINTERS[value]
        elif key == "direction":
            action.direction = -1 if value == "向上" else 1
        elif key == "speed":
            action.speed = int(value)
        elif key in ("sensitivity", "deadzone", "threshold", "repeat_rate", "initial_delay"):
            setattr(action, key, float(value))
        else:
            setattr(action, key, value)
    if action.kind == "key":
        action.modifiers = list(modifiers)
    if action.kind == "wheel":
        action.segments = []
        for index, (label, spec, width) in enumerate(rows, 1):
            nested = wheel_spec_to_action(spec)
            weight = _number(width, f"第 {index} 项占比", 0)
            action.segments.append(WheelSegment(label=label.strip(), action=nested, width=weight))
    validate_action(action)
    return action


def edited_settings(settings, frequency, timeout, policy):
    rate = _number(frequency, "操控频率", 20, 1000)
    seconds = _number(timeout, "空闲秒数", 0)
    # Preserve precise intervals when only the displayed frequency was rounded.
    interval = (
        settings.poll_interval if frequency == f"{1 / settings.poll_interval:.10g}" else 1 / rate
    )
    return replace(
        settings, poll_interval=interval, idle_timeout=seconds, idle_action=POLICIES[policy]
    )
