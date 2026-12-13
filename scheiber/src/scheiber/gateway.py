"""
CAN/NMEA 2000 gateway (module type ``0x23``), observed only.

The gateway relays Scheiber measurements to NMEA 2000 once a second on four
streams (``0E60`` batteries, ``0E62`` a raw Bloc 7 word, ``0E64`` tanks,
``0E66`` AC). Its heartbeat goes on when the relay stops: one remote frame on
``096C`` from a service tool stopped every stream at once, once for 23 hours,
while tanks and batteries vanished from NMEA 2000
(gateway-service-poll-stops-relay.txt). This device reports whether the relay
is running. It never sends anything, and nothing in this add-on may send on
``096C``.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional

import can

from .base_device import ScheiberCanDevice
from .candump import is_remote_frame
from .diagnostics import ConfigurationSignature
from .frames import (
    FAMILY_GATEWAY_SERVICE_ANSWER,
    FAMILY_GATEWAY_SERVICE_POLL,
    FAMILY_HEARTBEAT,
    GATEWAY_RELAY_FAMILIES,
    MODULE_TYPE_GATEWAY,
)
from .matchers import Matcher
from .protocol import build_address_byte


class NmeaRelayStatus:
    """
    Whether the gateway's relay to NMEA 2000 is running.

    ON while relay frames arrive; OFF once none has arrived for
    RELAY_TIMEOUT_SECONDS while the gateway's heartbeat goes on; unknown
    (None) before anything is heard and while the gateway itself is silent.
    """

    #: Each stream is sent once a second; five missed cycles mean stopped.
    RELAY_TIMEOUT_SECONDS = 5.0

    #: The heartbeat is sent once a second; this long without one means the
    #: gateway is not heard at all and the relay's state is unknown.
    HEARTBEAT_TIMEOUT_SECONDS = 5.0

    def __init__(self, name: str, entity_id: str, logger: logging.Logger):
        self.name = name
        self.entity_id = entity_id
        self.logger = logger
        self._state: Optional[bool] = None
        self._last_relay_at: Optional[float] = None
        self._last_heartbeat_at: Optional[float] = None
        self._first_heard_at: Optional[float] = None
        # Frames arrive on the CAN thread, the timeout tick on a timer thread.
        self._lock = threading.RLock()
        self._observers: List[Callable[[Optional[bool]], None]] = []

    def is_on(self) -> Optional[bool]:
        """Return True (running), False (stopped) or None (unknown)."""
        return self._state

    def subscribe(self, callback: Callable[[Optional[bool]], None]) -> None:
        if callback not in self._observers:
            self._observers.append(callback)

    def unsubscribe(self, callback: Callable[[Optional[bool]], None]) -> None:
        if callback in self._observers:
            self._observers.remove(callback)

    def note_relay_frame(self, now: float) -> None:
        with self._lock:
            self._note_relay_frame_locked(now)

    def _note_relay_frame_locked(self, now: float) -> None:
        if self._first_heard_at is None:
            self._first_heard_at = now
        self._last_relay_at = now
        self._set_state(True)

    def note_heartbeat(self, now: float) -> None:
        with self._lock:
            self._note_heartbeat_locked(now)

    def _note_heartbeat_locked(self, now: float) -> None:
        if self._first_heard_at is None:
            self._first_heard_at = now
        self._last_heartbeat_at = now
        self._check_locked(now)

    def check(self, now: float) -> None:
        """Re-evaluate the relay's state against the clock."""
        with self._lock:
            self._check_locked(now)

    def _check_locked(self, now: float) -> None:
        if self._first_heard_at is None:
            return
        if (
            self._last_relay_at is not None
            and now - self._last_relay_at < self.RELAY_TIMEOUT_SECONDS
        ):
            self._set_state(True)
            return
        if (
            self._last_heartbeat_at is None
            or now - self._last_heartbeat_at >= self.HEARTBEAT_TIMEOUT_SECONDS
        ):
            self._set_state(None)
            return
        # The gateway is heard. Count the timeout from the last relay frame,
        # or from when it was first heard if no relay frame came yet.
        silent_since = (
            self._last_relay_at
            if self._last_relay_at is not None
            else self._first_heard_at
        )
        if now - silent_since >= self.RELAY_TIMEOUT_SECONDS:
            self._set_state(False)

    def _set_state(self, state: Optional[bool]) -> None:
        if state == self._state:
            return
        previous = self._state
        self._state = state
        if state is True:
            self.logger.info(f"{self.name}: relay frames arrive, relay running")
        elif state is False:
            self.logger.warning(
                f"{self.name}: no relay frame for {self.RELAY_TIMEOUT_SECONDS:.0f} s "
                "while the gateway's heartbeat goes on: the relay to NMEA 2000 has "
                "stopped (a service poll on 096C does this until a second poll or "
                "a power cycle)"
            )
        elif previous is not None:
            self.logger.warning(f"{self.name}: gateway not heard; relay unknown")
        for observer in self._observers:
            try:
                observer(state)
            except Exception as e:
                self.logger.error(f"Error in relay observer callback: {e}")


class GatewayDevice(ScheiberCanDevice):
    """The CAN/NMEA 2000 gateway: relay status and configuration signature."""

    #: The system hands this device remote frames on its identifiers, so a
    #: service tool's 096C poll is logged.
    handles_remote_frames = True

    def __init__(
        self,
        device_id: int,
        can_bus: Any,
        config: Optional[Dict[str, Any]] = None,
        segment_id: int = 0,
        logger: Optional[logging.Logger] = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        super().__init__(
            device_id, "gateway", can_bus, segment_id=segment_id, logger=logger
        )
        config = config or {}
        self._clock = clock
        address = (MODULE_TYPE_GATEWAY << 8) | build_address_byte(device_id, segment_id)
        self.heartbeat_id = (FAMILY_HEARTBEAT << 16) | address
        self.relay_ids = {(family << 16) | address for family in GATEWAY_RELAY_FAMILIES}
        self.service_poll_id = (FAMILY_GATEWAY_SERVICE_POLL << 16) | address
        self.service_answer_id = (FAMILY_GATEWAY_SERVICE_ANSWER << 16) | address

        label = config.get("name") or f"Gateway {self.route_slug}"
        self.relay = NmeaRelayStatus(
            name=f"{label} NMEA 2000 relay",
            entity_id=f"scheiber_gateway_{self.route_slug}_nmea2000_relay",
            logger=self.logger,
        )
        self.configuration_signature = ConfigurationSignature(
            "gateway", self.route_slug, label, logger=self.logger
        )

    def get_matchers(self) -> List[Matcher]:
        ids = [
            self.heartbeat_id,
            *sorted(self.relay_ids),
            self.service_poll_id,
            self.service_answer_id,
        ]
        return [
            Matcher(pattern=arbitration_id, mask=0xFFFFFFFF) for arbitration_id in ids
        ]

    def process_message(self, msg: can.Message) -> None:
        now = self._clock()
        if msg.arbitration_id == self.service_poll_id:
            if is_remote_frame(msg):
                self.logger.warning(
                    "A service tool polled the gateway on 096C: the relay to "
                    "NMEA 2000 stops until a second poll or a power cycle"
                )
            return
        if is_remote_frame(msg):
            return
        if msg.arbitration_id == self.heartbeat_id:
            self.configuration_signature.process_heartbeat(msg)
            self.relay.note_heartbeat(now)
        elif msg.arbitration_id in self.relay_ids:
            self.relay.note_relay_frame(now)
        elif msg.arbitration_id == self.service_answer_id:
            self.logger.info(f"Gateway service answer 096E: {bytes(msg.data).hex()}")

    def check_timeouts(self, now: Optional[float] = None) -> None:
        """Re-evaluate the relay's state; the system calls this about once a second."""
        self.relay.check(self._clock() if now is None else now)

    def get_binary_sensors(self) -> List[NmeaRelayStatus]:
        return [self.relay]

    def get_diagnostic_sensors(self) -> List:
        return [self.configuration_signature]

    def restore_from_state(self, state: Dict[str, Any]) -> None:
        """The relay's state is only ever what is heard now."""

    def store_to_state(self) -> Dict[str, Any]:
        return {}
