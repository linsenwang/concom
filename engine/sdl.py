"""One main-thread SDL owner for the engine, editor or mapping tool."""

from __future__ import annotations

import os
from typing import Any

# Tk and AppKit own the windows. SDL handles joystick events only.
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "hide"
os.environ["SDL_NO_SIGNAL_HANDLERS"] = "1"

import pygame


class Devices:
    """One SDL owner on the main thread. Device indices change, instance IDs don't."""

    def __init__(self) -> None:
        if not pygame.display.get_init():
            pygame.display.init()
        if not pygame.joystick.get_init():
            pygame.joystick.init()
        self.connected: dict[int, Any] = {}
        self._refresh()

    def _refresh(self) -> None:
        attached = {}
        for index in range(pygame.joystick.get_count()):
            try:
                joy = pygame.joystick.Joystick(index)
                attached[joy.get_instance_id()] = joy
            except pygame.error:
                # Removed between get_count and open. Retry on the next pump.
                continue
        self.connected = attached

    def pump(self) -> list:
        try:
            events = pygame.event.get()
            changed = any(
                e.type in (pygame.JOYDEVICEREMOVED, pygame.JOYDEVICEADDED) for e in events
            )
            if changed or len(self.connected) != pygame.joystick.get_count():
                self._refresh()
            return events
        except (SystemError, pygame.error, KeyError):
            # SDL can drop the removal event during rapid reconnects.
            pygame.event.clear()
            self._refresh()
            return []
