"""Default bindings for a new mapping or an imported map_*.json file."""

from config_models import (
    AnalogScrollAction,
    KeyAction,
    Layer,
    ModifierAction,
    MouseClickAction,
    MouseMoveAction,
    ScrollAction,
)


def default_layers() -> dict[str, Layer]:
    """Return an independent set of editable bindings for each new profile."""
    default = Layer(
        name="default",
        actions={
            "LEFT_STICK": MouseMoveAction(),
            "RIGHT_STICK": MouseMoveAction(x_axis="rx", y_axis="ry"),
            "A": MouseClickAction(button="left"),
            "B": MouseClickAction(button="right"),
            "LT": AnalogScrollAction(axis="lt", direction=-1),
            "RT": AnalogScrollAction(axis="rt", direction=1),
            "RB": ScrollAction(direction=-1),
            "LB": ScrollAction(direction=1),
            "UP": ScrollAction(direction=-1, initial_delay=0.4, repeat_rate=0.1),
            "DOWN": ScrollAction(direction=1, initial_delay=0.4, repeat_rate=0.1),
            "X": ModifierAction(target_layer="layer_X"),
            "Y": KeyAction(key="enter"),
            "RIGHT": KeyAction(key="right"),
            "LEFT": KeyAction(key="left"),
            "HOME": KeyAction(key="enter"),
            "MENU": KeyAction(key="w", modifiers=["cmd"]),
            "RS": KeyAction(key="w", modifiers=["cmd"]),
        },
    )
    shortcuts = Layer(
        name="layer_X",
        actions={
            "RIGHT": KeyAction(key="right", modifiers=["cmd", "alt"]),
            "LEFT": KeyAction(key="left", modifiers=["cmd", "alt"]),
            "UP": KeyAction(key="tab", modifiers=["shift"]),
            "DOWN": KeyAction(key="tab"),
        },
    )
    return {layer.name: layer for layer in (default, shortcuts)}
