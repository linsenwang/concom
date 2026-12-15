"""Advisory locks for the engine and the separate hardware mapper on macOS."""

from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:
    fcntl = None


@contextmanager
def exclusive(name):
    if fcntl is None:
        yield True
        return
    path = Path(__file__).with_name(f".concom-{name}.lock")
    with path.open("a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


@contextmanager
def suspend_output():
    """Any number of foreground test windows may request input only."""
    if fcntl is None:
        yield
        return
    with Path(__file__).with_name(".concom-output.lock").open("a") as file:
        fcntl.flock(file, fcntl.LOCK_SH)
        yield


def output_paused():
    with exclusive("output") as acquired:
        return not acquired
