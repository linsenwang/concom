"""One action editor. Rebuild this panel when the selected binding changes."""

import tkinter as tk
from tkinter import ttk

from config_models import WheelSegment
from editor.theme import FONT, combo
from editor.values import MODIFIERS, POINTERS, edited_action, wheel_action_to_spec


class ActionForm:
    def __init__(self, panel, action, colors, label, on_change, on_preview):
        self.panel = panel
        self.colors = colors
        self._label = label
        self._field_changed = on_change
        self._toggle = on_preview
        self.kind = action.kind
        self.fields = {}
        self.mods = {}
        self.rows = []
        self.prototype = action
        if self.kind == "wheel":
            self._wheel_editor(action)
        elif self.kind == "key":
            self._field("按键", "key", action.key)
            self._label(self.panel, "修饰键", color=self.colors.secondary).pack(
                anchor="w", pady=(14, 4)
            )
            row = tk.Frame(self.panel, bg=self.colors.panel)
            row.pack(fill="x")
            for key in dict.fromkeys([*MODIFIERS, *action.modifiers]):
                var = tk.BooleanVar(value=key in action.modifiers)
                var.trace_add("write", self._field_changed)
                self.mods[key] = var
                ttk.Checkbutton(row, text=key, variable=var).pack(side="left")
            self._tip("填写单个字符或键名，例如 w、enter、tab、right、space。")
        elif self.kind == "mouse_click":
            self._field("鼠标按键", "button", action.button, ["left", "right", "middle"])
            self._tip("按住可拖拽，松开时释放。")
        elif self.kind == "mouse_move":
            self._field("灵敏度", "sensitivity", action.sensitivity)
            self._field("死区", "deadzone", action.deadzone)
            self._tip("死区范围为 0 到 1，摇杆漂移时可以调高。")
        elif self.kind in ("scroll", "analog_scroll"):
            if self.kind == "analog_scroll":
                self._field("阈值", "threshold", action.threshold)
            self._field(
                "滚动方向",
                "direction",
                "向上" if action.direction < 0 else "向下",
                ["向上", "向下"],
            )
            self._field("每次滚动量", "speed", action.speed)
            self._field("首次延迟（秒）", "initial_delay", action.initial_delay)
            self._field("重复间隔（秒）", "repeat_rate", action.repeat_rate)
        elif self.kind == "command":
            self._field("Shell 命令", "command", action.command)
            self._tip('例如 open -a "Safari"。只运行你信任的命令。')
        elif self.kind == "modifier":
            self._field("目标层", "target_layer", action.target_layer)
            self._tip("按住时只使用目标层的绑定。填写新名称后，切换按键或保存即可创建。")
        elif self.kind == "caps_writer":
            self._tip("按住开始录音，松开结束。需要 Hammerspoon 和 CapsWriter。")
        else:
            self._tip("这个按键在当前层未绑定动作。")

    def _tip(self, text):
        label = self._label(self.panel, text, size=12, color=self.colors.secondary)
        label.configure(wraplength=425, justify="left")
        label.pack(anchor="w", pady=(10, 4))

    def _field(self, title, key, value, choices=None):
        line = tk.Frame(self.panel, bg=self.colors.panel)
        line.pack(fill="x", pady=5)
        self._label(line, title).pack(side="left")
        var = tk.StringVar(value=value)
        var.trace_add("write", self._field_changed)
        self.fields[key] = var
        widget = (
            combo(line, var, choices) if choices else ttk.Entry(line, textvariable=var, width=28)
        )
        widget.pack(side="right")

    def _wheel_editor(self, action):
        source = next(
            k for k, axes in POINTERS.items() if axes == (action.pointer_x, action.pointer_y)
        )
        self._field("方向控制", "pointer", source, POINTERS)
        self._field("摇杆死区", "deadzone", action.deadzone)
        line = tk.Frame(self.panel, bg=self.colors.panel)
        line.pack(fill="x", pady=(8, 4))
        self._label(line, "从正上方开始，顺时针排列", color=self.colors.secondary, size=12).pack(
            side="left"
        )
        self.toggle_preview = ttk.Button(line, text="预览菜单", command=self._toggle)
        self.toggle_preview.pack(side="right")
        self.row_area = tk.Frame(self.panel, bg=self.colors.panel)
        self.row_area.pack(fill="x")
        for segment in action.segments:
            self._add_row(segment)
        self._render_rows()
        self._tip("动作示例   cmd+w   ·   run:open -a Safari   ·   click:left")
        self._tip("回中执行，先松菜单键取消。占比设为 0 可隐藏该项。")

    def _add_row(self, segment=None):
        segment = segment or WheelSegment()
        row = [
            tk.StringVar(value=v)
            for v in (segment.label, wheel_action_to_spec(segment.action), f"{segment.width:g}")
        ]
        for var in row:
            var.trace_add("write", self._field_changed)
        self.rows.append(row)

    def _row_op(self, index, op):
        if op == "add":
            self._add_row()
        elif op == "del":
            del self.rows[index]
        else:
            target = (index - 1) % len(self.rows)
            self.rows[index], self.rows[target] = self.rows[target], self.rows[index]
        self._render_rows()
        self._field_changed()

    def _render_rows(self):
        parent = self.row_area
        for w in parent.winfo_children():
            w.destroy()
        parent.columnconfigure(2, weight=1)
        for col, text in enumerate(("", "名称", "动作", "占比")):
            self._label(parent, text, size=12, color=self.colors.secondary).grid(
                row=0, column=col, sticky="w"
            )
        for i, row in enumerate(self.rows):
            self._label(parent, str(i + 1), color=self.colors.secondary).grid(
                row=i + 1, column=0, padx=(0, 5)
            )
            for j, (var, width) in enumerate(zip(row, (9, 12, 4))):
                ttk.Entry(parent, textvariable=var, width=width).grid(
                    row=i + 1, column=j + 1, padx=(0, 4), pady=2, sticky="ew"
                )
            for col, (text, op) in enumerate((("↑", "up"), ("−", "del")), 4):
                button = tk.Label(
                    parent,
                    text=text,
                    font=(FONT, 16),
                    width=2,
                    bg=self.colors.panel,
                    fg=self.colors.secondary,
                    cursor="hand2",
                )
                button.grid(row=i + 1, column=col)
                if len(self.rows) > 1:
                    button.bind("<Button-1>", lambda e, k=i, o=op: self._row_op(k, o))
        if len(self.rows) < 8:
            ttk.Button(parent, text="＋ 添加一项", command=lambda: self._row_op(0, "add")).grid(
                row=len(self.rows) + 1, column=0, columnspan=4, sticky="w", pady=(6, 0)
            )

    def collect(self):
        values = {k: var.get().strip() for k, var in self.fields.items()}
        modifiers = [k for k, var in self.mods.items() if var.get()]
        rows = [tuple(var.get() for var in row) for row in self.rows]
        return edited_action(self.prototype, values, modifiers, rows)
