"""Wake SDL's main thread for macOS gamepad and profile changes.

The helper is deliberately advisory. If it can't start, loses its pipe or
doesn't see a device, the caller keeps its normal SDL polling cadence.
"""

from __future__ import annotations

import os
import select
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path


class WakeSource:
    def __init__(self):
        self.queue = select.kqueue()
        self.process = None
        self.profile_fd = None
        self.profile_changed = False
        self.ready = False
        self.count = 0
        self.input_seen = False

    @property
    def available(self):
        return not self.queue.closed

    @property
    def tracking(self):
        # Never lengthen the SDL fallback until input delivery is confirmed.
        return self.ready and self.count == 1 and self.input_seen

    def start(self):
        self.process = subprocess.Popen(
            ["/bin/sh", str(Path(__file__).with_name("hid_watch.sh")), "--input"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
        )
        self.fd = self.process.stdout.fileno()
        os.set_blocking(self.fd, False)
        self.queue.control(
            [select.kevent(self.fd, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_ADD)], 0
        )

    def watch_profile(self, path: Path | None):
        """Follow the new inode after an atomic save. A periodic stat remains as backup."""
        if self.profile_fd is not None:
            os.close(self.profile_fd)
            self.profile_fd = None
        self.profile_changed = False
        if path is None or self.queue.closed:
            return
        try:
            self.profile_fd = os.open(path, os.O_RDONLY)
            event = select.kevent(
                self.profile_fd,
                filter=select.KQ_FILTER_VNODE,
                flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_RENAME | select.KQ_NOTE_DELETE,
            )
            self.queue.control([event], 0)
        except OSError:
            self.watch_profile(None)

    def wait(self, timeout: float) -> bool:
        """Return True for HID activity. Profile changes stay pending until safe to reload."""
        if self.queue.closed:
            return False
        changed = False
        try:
            for event in self.queue.control(None, 2, max(0, timeout)):
                if event.filter == select.KQ_FILTER_VNODE:
                    self.profile_changed = True
                    continue
                data = os.read(self.fd, 8192)
                if not data:
                    raise EOFError("监听器退出")
                if not self.ready and b"R" in data:
                    self.ready = True
                    print("[HID] 已启用原生事件唤醒")
                if b"+" in data or b"-" in data:
                    self.input_seen = False
                if b"I" in data:
                    self.input_seen = True
                self.count = max(0, self.count + data.count(b"+") - data.count(b"-"))
                changed = True
        except (OSError, EOFError) as exc:
            print(f"[HID] {exc}，恢复 SDL 轮询")
            self.close()
        return changed

    def close(self):
        self.ready = False
        self.count = 0
        self.input_seen = False
        self.watch_profile(None)
        self.queue.close()
        if self.process:
            self.process.stdout.close()
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
            self.process = None


@contextmanager
def native_wakeup():
    if sys.platform != "darwin" or os.getenv("CC_NATIVE_HID") == "0":
        yield None
        return
    source = None
    try:
        try:
            source = WakeSource()
            source.start()
        except OSError as exc:
            print(f"[HID] {exc}，使用 SDL 轮询")
            if source:
                source.close()
            source = None
        yield source
    finally:
        if source:
            source.close()
