"""Translate and validate profile data without touching the filesystem."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from config_models import (
    Action,
    Layer,
    ModifierAction,
    Profile,
    ProfileSettings,
    action_from_dict,
    action_to_dict,
    validate_action,
)
from profiles.hardware import (
    DpadAxesMapping,
    HardwareInput,
    HardwareMapping,
    hardware_input_from_value,
    hardware_input_to_value,
)


def hardware_from_old_map(data: dict[str, Any]) -> HardwareMapping:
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
        hw = hardware_input_from_value(value)
        if hw is not None:
            inputs[key] = hw

    if "dpad" not in inputs and "x_axis" in dpad_axes and "y_axis" in dpad_axes:
        inputs["dpad"] = DpadAxesMapping(
            x_axis=dpad_axes["x_axis"],
            y_axis=dpad_axes["y_axis"],
        )

    return HardwareMapping(name=name, inputs=inputs)


def profile_from_dict(data: dict[str, Any]) -> Profile:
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


def profile_to_dict(profile: Profile) -> dict[str, Any]:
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
