"""Load, save, and migrate unified controller profiles."""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from bluetooth import ALIASES, canonical_name
from config_models import (
    Action,
    AnalogScrollAction,
    CapsWriterAction,
    DpadAxesMapping,
    HardwareInput,
    HardwareMapping,
    KeyAction,
    Layer,
    ModifierAction,
    MouseClickAction,
    MouseMoveAction,
    Profile,
    ProfileSettings,
    ScrollAction,
    action_from_dict,
    action_to_dict,
    hardware_input_from_value,
    hardware_input_to_value,
    validate_action,
)


def sanitize_filename(name: str) -> str:
    s = re.sub(r"[^\w\s-]", "", name).strip()
    s = re.sub(r"[-\s]+", "_", s)
    return f"profile_{s}.json"


def _pynput_to_str(value: Any) -> str:
    """Convert pynput Key/Button enums to strings for storage."""
    if value is None:
        return ""
    name = str(value)
    # pynput repr looks like 'Key.cmd' or 'Button.left'
    if "." in name:
        return name.split(".")[-1]
    return name


def _normalize_modifiers(modifier: Any) -> list[str]:
    if modifier is None:
        return []
    if isinstance(modifier, (list, tuple)):
        return [_pynput_to_str(m) for m in modifier]
    return [_pynput_to_str(modifier)]


def _hardware_from_old_map(data: dict[str, Any]) -> HardwareMapping:
    """Convert old map_*.json (list or dict format) into HardwareMapping."""
    name = data.get("name", "")
    inputs: dict[str, HardwareInput | None] = {}
    dpad_axes: dict[str, int] = {}

    for key, value in data.items():
        if key == "name":
            continue

        upper_key = key.upper()

        # Old dict format for dpad: {"type": "axis", "index": 0, "value": -1}
        if isinstance(value, dict):
            kind = value.get("type")
            if kind == "axis" and upper_key.startswith("DPAD_"):
                axis_index = int(value["index"])
                if upper_key in ("DPAD_UP", "DPAD_DOWN"):
                    dpad_axes.setdefault("y_axis", axis_index)
                elif upper_key in ("DPAD_LEFT", "DPAD_RIGHT"):
                    dpad_axes.setdefault("x_axis", axis_index)
                continue
            # Generic dict mapping
            hw = hardware_input_from_value(value)
            if hw:
                inputs[key] = hw
            continue

        # List format: ["button", 0]
        if isinstance(value, (list, tuple)):
            hw = hardware_input_from_value(value)
            if hw:
                inputs[key] = hw
            continue

    if "dpad" not in inputs and "x_axis" in dpad_axes and "y_axis" in dpad_axes:
        inputs["dpad"] = DpadAxesMapping(
            x_axis=dpad_axes["x_axis"],
            y_axis=dpad_axes["y_axis"],
        )

    return HardwareMapping(name=name, inputs=inputs)


def _actions_from_old_action_config() -> tuple[dict[str, Action], dict[str, dict[str, Action]]]:
    """Import the legacy ACTION_CONFIG and convert it into a default layer + modifier layers."""
    default_actions: dict[str, Action] = {}
    modifier_layers: dict[str, dict[str, Action]] = {}

    try:
        import ACTION_CONFIG as ac
    except ImportError as exc:
        raise ValueError(f"无法读取旧版动作配置，未写入文件 · {exc}") from exc

    # First pass: convert simple actions.
    for action in ac.ACTION_CONFIG:
        cls_name = type(action).__name__

        if cls_name == "MouseMoveAction":
            stick_key = "RIGHT_STICK" if action.x_axis == "rx" else "LEFT_STICK"
            default_actions[stick_key] = MouseMoveAction(
                x_axis=action.x_axis,
                y_axis=action.y_axis,
                sensitivity=action.sensitivity,
                deadzone=action.deadzone,
            )

        elif cls_name == "ClickAction":
            default_actions[action.controller_button] = MouseClickAction(
                button=_pynput_to_str(action.mouse_button)
            )

        elif cls_name == "ScrollAction":
            default_actions[action.controller_button] = ScrollAction(
                direction=-1 if action.scroll_speed < 0 else 1,
                speed=abs(action.scroll_speed),
                initial_delay=action.initial_delay,
                repeat_rate=action.repeat_rate,
            )

        elif cls_name == "AnalogAsButtonScrollAction":
            trigger_key = "RT" if action.axis_name == "rt" else "LT"
            default_actions[trigger_key] = AnalogScrollAction(
                axis=action.axis_name,
                threshold=action.threshold,
                direction=-1 if action.scroll_speed < 0 else 1,
                speed=abs(action.scroll_speed),
                initial_delay=action.initial_delay,
                repeat_rate=action.repeat_rate,
            )

        elif cls_name == "KeyboardAction":
            default_actions[action.controller_button] = KeyAction(
                key=_pynput_to_str(action.key),
                modifiers=_normalize_modifiers(action.modifier),
            )

        elif cls_name == "UDPCapsWriterAction":
            default_actions[action.controller_button] = CapsWriterAction()

        elif cls_name == "ComboKeyAction":
            layer_name = f"layer_{action.mod_btn}"
            layer = modifier_layers.setdefault(layer_name, {})
            layer[action.trigger_btn] = KeyAction(
                key=_pynput_to_str(action.key),
                modifiers=_normalize_modifiers(action.modifier),
            )

    # Second pass: any button used as a combo modifier becomes a layer switch.
    for layer_name in modifier_layers:
        mod_btn = layer_name.replace("layer_", "", 1)
        default_actions[mod_btn] = ModifierAction(target_layer=layer_name)

    return default_actions, modifier_layers


def build_default_profile(hardware: HardwareMapping) -> Profile:
    """Build a minimal default profile from legacy ACTION_CONFIG."""
    default_actions, modifier_layers = _actions_from_old_action_config()

    layers: dict[str, Layer] = {"default": Layer(name="default", actions=default_actions)}
    for layer_name, actions in modifier_layers.items():
        layers[layer_name] = Layer(name=layer_name, actions=actions)

    return Profile(
        name=hardware.name,
        hardware=hardware,
        layers=layers,
    )


PROFILE_DIR = Path(__file__).resolve().parent


def profile_path(controller_name: str, mapping_dir=PROFILE_DIR) -> Path:
    """Prefer a dedicated profile. Use a known model alias before a legacy map."""
    path = Path(mapping_dir) / sanitize_filename(controller_name)
    if not path.exists():
        for names in ALIASES:
            if canonical_name(controller_name) == names[0].casefold():
                for name in names:
                    alias = path.with_name(sanitize_filename(name))
                    if alias.exists():
                        return alias
    return path


def file_stamp(path: Path) -> tuple[int, int, int] | None:
    try:
        stat = path.stat()
        return stat.st_ino, stat.st_mtime_ns, stat.st_size
    except FileNotFoundError:
        return None


def read_profile(path: Path) -> Profile:
    """Read without migrating or writing. Also used to validate hot reloads."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        profile = _profile_from_dict(data)
        if sanitize_filename(profile.name) != path.name:
            raise ValueError("手柄名与配置文件名不一致")
        validate_profile(profile)
        return profile
    except (TypeError, KeyError, AttributeError, OverflowError, ValueError) as exc:
        raise ValueError(f"{path.name} · {exc}") from exc


def load_profile(controller_name: str, mapping_dir=PROFILE_DIR) -> Profile:
    path = profile_path(controller_name, mapping_dir)
    if path.exists():
        return read_profile(path)
    old_path = path.with_name(path.name.replace("profile_", "map_", 1))
    if old_path.exists():
        hardware = _hardware_from_old_map(json.loads(old_path.read_text(encoding="utf-8")))
        # Some old maps contain the name of the controller they were copied from.
        # Never let one of these overwrite another controller's profile.
        hardware.name = controller_name
        profile = build_default_profile(hardware)
        save_profile(profile, mapping_dir)
        print(f"已从旧映射 {old_path.name} 导入默认动作。")
        return profile
    return Profile(name=controller_name)


def _profile_from_dict(data: dict[str, Any]) -> Profile:
    version = data.get("version", 1)
    name = data.get("name", "")

    hardware_data = data.get("hardware", {})
    inputs: dict[str, HardwareInput | None] = {}
    for k, v in hardware_data.items():
        inputs[k] = hardware_input_from_value(v)
        if v is not None and inputs[k] is None:
            raise ValueError(f"无效的硬件映射 · {k}")
    hardware = HardwareMapping(name=name, inputs=inputs)

    settings_data = data.get("settings", {})
    settings = ProfileSettings(**settings_data)

    layers_data = data.get("layers", {})
    layers: dict[str, Layer] = {}
    for layer_name, layer_data in layers_data.items():
        actions_data = layer_data.get("actions", layer_data)
        actions: dict[str, Action] = {}
        for input_name, action_data in actions_data.items():
            action = action_from_dict(action_data)
            if action_data and action.kind != action_data.get("kind", action_data.get("type")):
                raise ValueError(f"{layer_name} / {input_name} · 动作类型或字段无效")
            actions[input_name] = action
        layers[layer_name] = Layer(name=layer_name, actions=actions)

    if "default" not in layers:
        layers["default"] = Layer(name="default")

    return Profile(
        version=version,
        name=name,
        hardware=hardware,
        settings=settings,
        layers=layers,
    )


def _profile_to_dict(profile: Profile) -> dict[str, Any]:
    layers_dict: dict[str, Any] = {}
    for layer_name, layer in profile.layers.items():
        layers_dict[layer_name] = {
            input_name: action_to_dict(action) for input_name, action in layer.actions.items()
        }

    hardware_dict = {
        k: hardware_input_to_value(v) for k, v in profile.hardware.inputs.items() if v is not None
    }

    return {
        "version": profile.version,
        "name": profile.name,
        "hardware": hardware_dict,
        "settings": asdict(profile.settings),
        "layers": layers_dict,
    }


def validate_profile(profile: Profile) -> None:
    if not profile.name.strip():
        raise ValueError("手柄名不能为空")
    profile.settings.validate()
    for key, hw in profile.hardware.inputs.items():
        if hw is not None:
            indices = (hw.x_axis, hw.y_axis) if isinstance(hw, DpadAxesMapping) else (hw.index,)
            if min(indices) < 0:
                raise ValueError(f"{key} · 硬件编号不能为负数")
    for name, layer in profile.layers.items():
        for button, action in layer.actions.items():
            try:
                validate_action(action)
                if isinstance(action, ModifierAction) and action.target_layer not in profile.layers:
                    raise ValueError(f"找不到层「{action.target_layer}」")
            except ValueError as exc:
                raise ValueError(f"{name} / {button} · {exc}") from exc


def save_profile(profile: Profile, mapping_dir=PROFILE_DIR) -> str:
    """Publish a complete file in one rename. A failed save keeps the old file."""
    validate_profile(profile)
    path = Path(mapping_dir) / sanitize_filename(profile.name)
    payload = json.dumps(_profile_to_dict(profile), indent=4, ensure_ascii=False, allow_nan=False)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(payload + "\n")
        if path.exists():
            tmp_path.chmod(path.stat().st_mode & 0o777)
        os.replace(tmp_path, path)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return str(path)


def list_profiles(mapping_dir=PROFILE_DIR) -> list[str]:
    names = []
    for path in sorted(Path(mapping_dir).glob("profile_*.json")):
        try:
            names.append(read_profile(path).name)
        except (OSError, ValueError) as exc:
            print(f"[配置] {exc}")
    return names
