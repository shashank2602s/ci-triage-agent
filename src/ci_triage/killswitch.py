"""Kill switch: one action stops the agent mid-run.

Two triggers: a STOP file on disk (what the CLI and the monitor button create) or an
in-process event. The agent checks it before every model call and every tool call;
long operations (the model request, the test subprocess) are cancelled while in flight.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable, TypeVar

T = TypeVar("T")


class KillSwitchTriggered(Exception):
    """Raised when the kill switch is set. The run stops; nothing further is executed."""


class KillSwitch:
    def __init__(self, stop_file: Path | str):
        self.stop_file = Path(stop_file)
        self._event = threading.Event()

    def trigger(self, reason: str = "manual") -> None:
        self._event.set()
        try:
            self.stop_file.write_text(f"stopped: {reason}\n", encoding="utf-8")
        except OSError:
            pass

    def clear(self) -> None:
        self._event.clear()
        try:
            self.stop_file.unlink()
        except FileNotFoundError:
            pass

    def is_set(self) -> bool:
        return self._event.is_set() or self.stop_file.exists()

    def check(self, where: str = "") -> None:
        if self.is_set():
            raise KillSwitchTriggered(where or "kill switch set")

    def run_cancellable(self, fn: Callable[[], T], timeout: float | None = None, poll: float = 0.05) -> T:
        """Run fn in a worker thread and give up on it the moment the switch is set.

        The worker is abandoned (daemon thread); its result is discarded. Use for calls
        that have no cancel hook of their own, such as the HTTP request to the model.
        """
        box: dict = {}

        def target() -> None:
            try:
                box["value"] = fn()
            except BaseException as exc:  # noqa: BLE001 - re-raised in the caller
                box["error"] = exc

        worker = threading.Thread(target=target, daemon=True)
        worker.start()
        deadline = None if timeout is None else time.monotonic() + timeout
        while worker.is_alive():
            worker.join(poll)
            if self.is_set():
                raise KillSwitchTriggered("cancelled in flight")
            if deadline is not None and time.monotonic() > deadline:
                raise TimeoutError("operation timed out")
        if "error" in box:
            raise box["error"]
        return box.get("value")  # type: ignore[return-value]
