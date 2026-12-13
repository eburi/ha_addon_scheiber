"""
Read the state of configured modules at start-up, by remote frame.

A Bloc 9 sends its status only when it changes, so after a restart every
output and load sensor reads what was persisted (or OFF) until it next
changes. A remote frame on a status family makes the module send its
current frame at once (docs/protocol/scheiber-bus.md, section 2), and the
answer flows through the normal decode path like any other frame.

The poller sends each identifier of :data:`scheiber.send_policy.POLLABLE`
once per configured Bloc 9 and source selector, one frame every
FRAME_SPACING_SECONDS, from one background thread. A Bloc 9 whose output
recovers from a stale report is polled once more. It is never started in
read-only mode, and the bus refuses the frames there as well.
"""

from __future__ import annotations

import logging
import queue
import threading
from typing import Any, Callable, List, Optional

from .frames import MODULE_TYPE_BLOC9, MODULE_TYPE_SOURCE_SELECTOR
from .send_policy import poll_identifiers

#: Pause between two remote frames, so the poll never floods the bus. Forty
#: frames for ten Bloc 9 take two seconds.
FRAME_SPACING_SECONDS = 0.05

#: Module type of each pollable device type.
POLLED_DEVICE_TYPES = {
    "bloc9": MODULE_TYPE_BLOC9,
    "source_selector": MODULE_TYPE_SOURCE_SELECTOR,
}


def device_poll_identifiers(device: Any) -> List[int]:
    """The identifiers to poll for one device; empty for other device types."""
    module_type = POLLED_DEVICE_TYPES.get(getattr(device, "device_type", None))
    if module_type is None:
        return []
    if not 0 <= device.device_id <= 15:
        return []
    return poll_identifiers(module_type, device.device_id, device.segment_id)


class StatePoller:
    """Poll configured modules once, spaced, from one background thread."""

    def __init__(
        self,
        can_bus: Any,
        logger: Optional[logging.Logger] = None,
        spacing: float = FRAME_SPACING_SECONDS,
        sleep: Optional[Callable[[float], None]] = None,
    ):
        self.can_bus = can_bus
        self.logger = logger or logging.getLogger(__name__)
        self.spacing = spacing
        self._queue: "queue.Queue[Optional[Any]]" = queue.Queue()
        self._stop = threading.Event()
        self._sleep = sleep or self._stop.wait
        self._thread: Optional[threading.Thread] = None
        self._pending: set = set()
        self._lock = threading.Lock()

    def start(self, devices: List[Any]) -> None:
        """Queue every pollable device and start sending."""
        if getattr(self.can_bus, "read_only", False):
            self.logger.info("State poll at start-up skipped: read-only mode")
            return
        pollable = [d for d in devices if device_poll_identifiers(d)]
        if not pollable:
            return
        for device in pollable:
            self.request(device, reason="start-up")
        self._thread = threading.Thread(
            target=self._run, name="scheiber-state-poll", daemon=True
        )
        self._thread.start()

    def request(self, device: Any, reason: str) -> None:
        """Queue one poll of a device unless one is already waiting."""
        if getattr(self.can_bus, "read_only", False):
            return
        if not device_poll_identifiers(device):
            return
        with self._lock:
            if id(device) in self._pending:
                return
            self._pending.add(id(device))
        self.logger.info(f"Polling state of {device} ({reason})")
        self._queue.put(device)

    def stop(self) -> None:
        self._stop.set()
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def run_pending(self) -> int:
        """Send every queued poll now (the thread's loop; also for tests)."""
        sent = 0
        while not self._stop.is_set():
            try:
                device = self._queue.get_nowait()
            except queue.Empty:
                return sent
            if device is None:
                return sent
            sent += self._poll(device)
        return sent

    def _run(self) -> None:
        while not self._stop.is_set():
            device = self._queue.get()
            if device is None:
                return
            self._poll(device)

    def _poll(self, device: Any) -> int:
        with self._lock:
            self._pending.discard(id(device))
        sent = 0
        for arbitration_id in device_poll_identifiers(device):
            if self._stop.is_set():
                break
            try:
                if self.can_bus.send_remote_frame(arbitration_id):
                    sent += 1
            except Exception as e:
                self.logger.error(
                    f"State poll of 0x{arbitration_id:08X} for {device} failed: {e}"
                )
            self._sleep(self.spacing)
        return sent
