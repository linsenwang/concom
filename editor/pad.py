"""Controller diagram, input hit testing and live indicators."""

import tkinter as tk

from editor.theme import FONT

WIDTH, HEIGHT = 540, 360
# Logical input -> centre x/y, radius (or half width for pills), display name.
CONTROLS = {
    "LT": (112, 45, 35, "LT"),
    "RT": (428, 45, 35, "RT"),
    "LB": (112, 83, 45, "LB"),
    "RB": (428, 83, 45, "RB"),
    "UP": (113, 138, 15, "↑"),
    "DOWN": (113, 208, 15, "↓"),
    "LEFT": (78, 173, 15, "←"),
    "RIGHT": (148, 173, 15, "→"),
    "LEFT_STICK": (187, 246, 32, "左摇杆"),
    "RIGHT_STICK": (353, 246, 32, "右摇杆"),
    "LS": (187, 300, 26, "L3"),
    "RS": (353, 300, 26, "R3"),
    "MENU": (231, 170, 33, "MENU"),
    "HOME": (309, 170, 33, "HOME"),
    "A": (427, 216, 19, "A"),
    "B": (470, 173, 19, "B"),
    "X": (384, 173, 19, "X"),
    "Y": (427, 130, 19, "Y"),
}


def draw_pad(c, colors, live, selection):
    c.delete("all")
    c.create_polygon(
        35,
        185,
        64,
        101,
        147,
        97,
        270,
        131,
        393,
        97,
        476,
        101,
        505,
        185,
        528,
        326,
        467,
        335,
        395,
        273,
        270,
        257,
        145,
        273,
        73,
        335,
        12,
        326,
        smooth=True,
        splinesteps=32,
        fill=colors.body,
        outline=colors.outline,
        width=1,
    )
    for key, (x, y, r, name) in CONTROLS.items():
        active = key in live
        selected = key == selection
        fill = colors.pressed if active else colors.key
        edge = colors.accent if selected else colors.edge
        thickness = 2 if selected else 1
        if r in (15, 19, 32):
            c.create_oval(x - r, y - r, x + r, y + r, fill=fill, outline=edge, width=thickness)
        else:
            for pad, color in ((thickness, edge), (0, fill)):
                c.create_line(
                    x - r + 14, y, x + r - 14, y, width=28 + pad * 2, capstyle=tk.ROUND, fill=color
                )
        c.create_text(
            x,
            y,
            text=name,
            fill=colors.accent if selected else colors.ink,
            font=(FONT, 12 if r > 20 else 15, "bold"),
        )
    c.create_text(270, 42, text="点击按键改绑", fill=colors.secondary, font=(FONT, 13))
    c.create_text(
        270,
        338,
        text="连接后点击虚拟键，再按一下实体键",
        fill=colors.secondary,
        font=(FONT, 12),
    )


def hit_test(px, py):
    for key, (x, y, radius, _) in CONTROLS.items():
        height = radius if radius in (15, 19, 32) else 15
        if abs(px - x) <= radius and abs(py - y) <= height:
            return key
    return None


def live_controls(state):
    live = {k for k, v in state["buttons"].items() if v}
    for axis, key in (("l", "LEFT_STICK"), ("r", "RIGHT_STICK")):
        if max(abs(state[axis + "x"]), abs(state[axis + "y"])) > 0.2:
            live.add(key)
        if state[axis + "t"] > 0.1:
            live.add(axis.upper() + "T")
    return live
