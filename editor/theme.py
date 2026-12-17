"""Tk appearance and shared widget styles."""

import tkinter as tk
from dataclasses import asdict, dataclass
from tkinter import ttk


@dataclass(frozen=True)
class Colors:
    paper: str
    panel: str
    surface: str
    ink: str
    secondary: str
    pressed: str
    accent: str
    body: str
    outline: str
    key: str
    edge: str
    success: str
    error: str


LIGHT = Colors(
    "#f5f5f7",
    "#ffffff",
    "#eaecf0",
    "#1d1d1f",
    "#66666c",
    "#c9e4ff",
    "#006add",
    "#dfe1e6",
    "#d5d7df",
    "#fcfcfe",
    "#d0d2da",
    "#11725f",
    "#be4037",
)
DARK = Colors(
    "#1c1c1e",
    "#29292c",
    "#232326",
    "#f5f5f7",
    "#b4b4bb",
    "#174a7e",
    "#64b5ff",
    "#36363a",
    "#45454a",
    "#49494f",
    "#5b5b62",
    "#63d4a3",
    "#ff837a",
)
FONT = "PingFang SC"


def combo(parent, var, options, command=None, width=14, editable=False):
    widget = ttk.Combobox(
        parent,
        textvariable=var,
        values=list(options),
        width=width,
        state="normal" if editable else "readonly",
    )
    if command:
        widget.bind("<<ComboboxSelected>>", lambda e: command())
    return widget


def is_dark(root):
    try:
        return root.tk.getboolean(root.tk.call("tk::unsupported::MacWindowStyle", "isdark", "."))
    except tk.TclError:
        return False


def recolor(root, previous: Colors, colors: Colors):
    # Aqua updates native fields itself. Repaint the custom surfaces in place
    # so a system appearance change never drops a draft or an active capture.
    replacements = {old: getattr(colors, role) for role, old in asdict(previous).items()}

    def repaint(widget):
        if isinstance(widget, (tk.Tk, tk.Frame, tk.Label, tk.Canvas)):
            options = ("bg", "fg") if isinstance(widget, tk.Label) else ("bg",)
            for option in options:
                color = replacements.get(widget[option])
                if color:
                    widget.configure(**{option: color})
        for child in widget.winfo_children():
            repaint(child)

    repaint(root)


def apply_style(colors: Colors):
    style = ttk.Style()
    if "aqua" in style.theme_names():
        style.theme_use("aqua")
        return
    style.theme_use("clam")
    style.configure(
        ".",
        font=(FONT, 13),
        foreground=colors.ink,
        background=colors.panel,
        fieldbackground=colors.panel,
        bordercolor="#dae1ec",
        padding=5,
    )
    style.configure("TButton", padding=(12, 6), borderwidth=1, relief="flat")
    style.map("TButton", background=[("active", colors.paper)])
    style.configure(
        "Primary.TButton",
        foreground=colors.panel,
        background=colors.accent,
        bordercolor=colors.accent,
    )
    style.map("Primary.TButton", background=[("active", "#184ba8")])
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", colors.panel)],
        foreground=[("readonly", colors.ink)],
        selectbackground=[("readonly", colors.panel)],
        selectforeground=[("readonly", colors.ink)],
    )
    style.configure("TCheckbutton", padding=(3, 5))
