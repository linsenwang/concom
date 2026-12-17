"""Validated session overrides. Command line takes precedence over environment and profile."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass

from config_models import ProfileSettings


def parse_timeout(raw: str) -> float:
    seconds = float(raw)
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("请输入非负秒数")
    return seconds


def _idle_timeout_seconds(default: float = 600) -> float:
    raw = os.getenv("CC_IDLE_TIMEOUT")
    if raw is not None:
        try:
            return parse_timeout(raw)
        except ValueError:
            print(f"[配置] CC_IDLE_TIMEOUT={raw!r} 无效，沿用手柄设置。")
    return default


@dataclass(frozen=True)
class SessionOptions:
    idle_timeout: float | None = None
    idle_action: str | None = None

    def timeout_for(self, settings: ProfileSettings) -> float:
        if self.idle_timeout is not None:
            return self.idle_timeout
        return _idle_timeout_seconds(settings.idle_timeout)
