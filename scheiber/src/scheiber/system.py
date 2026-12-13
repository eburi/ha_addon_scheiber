"""
High-level device manager for Scheiber CAN system.

Manages device instances, routes CAN messages, coordinates state persistence.
"""

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import can

from .base_device import ScheiberCanDevice
from .can_bus import ScheiberCanBus
from .candump import is_remote_frame
from .frames import (
    FAMILY_DISPLAY_ALARM,
    classify_frame,
    decode_display_alarm,
    describe_frame,
)
from .state_poll import StatePoller


class ScheiberSystem:
    """
    High-level device manager.

    Responsibilities:
    - Manage device instances
    - Route incoming CAN messages to devices
    - Coordinate state persistence
    - Provide device access API
    - Track unknown messages
    """

    def __init__(
        self,
        can_bus: ScheiberCanBus,
        devices: List[ScheiberCanDevice],
        state_file: Optional[str] = None,
        logger: Optional[logging.Logger] = None,
        poll_state_on_start: bool = False,
    ):
        """
        Initialize Scheiber system.

        Args:
            can_bus: ScheiberCanBus instance
            devices: List of device instances
            state_file: Optional path to state persistence file
            logger: Optional logger
            poll_state_on_start: Poll each Bloc9 and source selector by
                remote frame once the bus is up (never in read-only mode)
        """
        self.can_bus = can_bus
        self.devices = devices
        self.state_file = state_file
        self.logger = logger or logging.getLogger(__name__)
        self.poll_state_on_start = poll_state_on_start
        self._state_poller: Optional[StatePoller] = None

        # Build device lookup: (device_type, device_id, segment_id) -> device
        self._device_map: Dict[Tuple[str, int, int], ScheiberCanDevice] = {}
        for device in devices:
            key = (device.device_type, device.device_id, device.segment_id)
            if key in self._device_map:
                raise ValueError(
                    f"Duplicate device: {device.device_type} bus_id={device.device_id} segment_id={device.segment_id}"
                )
            self._device_map[key] = device

        # Build matcher lookup: list of (device, matcher, property_name)
        self._matchers = []
        for device in devices:
            for matcher in device.get_matchers():
                self._matchers.append((device, matcher))

        # Track unknown arbitration IDs (log once)
        self._unknown_ids = set()
        # Known frame families no configured device handles (log once, debug)
        self._known_unhandled_ids = set()
        # Remote frames seen (log once, debug)
        self._remote_ids = set()

        # Devices with time-based checks (the gateway's relay timeout)
        self._timed_devices = [
            device for device in devices if hasattr(device, "check_timeouts")
        ]
        self._last_timeout_check: Optional[float] = None
        self._timeout_timer: Optional[threading.Timer] = None

        # Aggregate stale-output tracking (see get_stale_outputs)
        self._stale_observers: List[Callable[[bool], None]] = []
        self._stale_active = False

        # State persistence
        self._state_dirty = False
        self._state_lock = threading.Lock()
        self._state_timer: Optional[threading.Timer] = None
        self._state_interval = 30.0  # Save every 30 seconds if dirty
        self._running = False

    def get_device(
        self, device_type: str, device_id: int, segment_id: int = 0
    ) -> Optional[ScheiberCanDevice]:
        """
        Get device by type and ID.

        Args:
            device_type: Device type name (e.g., 'bloc9')
            device_id: Device bus ID
            segment_id: Device segment ID

        Returns:
            Device instance or None if not found
        """
        key = (device_type, device_id, segment_id)
        return self._device_map.get(key)

    def get_all_devices(self) -> List[ScheiberCanDevice]:
        """
        Get all registered devices.

        Returns:
            List of all device instances
        """
        return self.devices.copy()

    def restore_state(self, state_data: Dict[str, Any]) -> None:
        """
        Restore state for all devices.

        Args:
            state_data: State dictionary (device_type -> device_id -> device_state)
        """
        for device in self.devices:
            device_key = device.state_key
            if device_key in state_data:
                try:
                    device.restore_from_state(state_data[device_key])
                    self.logger.info(f"Restored state for {device}")
                except Exception as e:
                    self.logger.error(f"Failed to restore state for {device}: {e}")

    def save_state(self) -> Dict[str, Any]:
        """
        Collect state from all devices.

        Returns:
            State dictionary (device_type -> device_id -> device_state)
        """
        state_data = {}
        for device in self.devices:
            device_key = device.state_key
            try:
                state_data[device_key] = device.store_to_state()
            except Exception as e:
                self.logger.error(f"Failed to collect state from {device}: {e}")
        return state_data

    def start(self) -> None:
        """Start CAN message processing."""
        if self._running:
            raise RuntimeError("Already started")

        self._running = True

        # NOTE: State is now loaded BEFORE system creation and passed to device constructors
        # This prevents publishing OFF state on startup, then restoring correct state
        # The old _load_state() call here is removed

        # Start CAN bus listening
        self.can_bus.start_listening(self._on_can_message)

        # Persisted state is already loaded; the poll corrects it.
        self._start_state_poll()

        # Start periodic state saving
        if self.state_file:
            self._schedule_state_save()

        # Time-based checks must run when the bus is silent too: a dead bus
        # must not leave the gateway's relay reading "running".
        self._schedule_timeout_check()

        self.logger.info(f"Scheiber system started with {len(self.devices)} devices")

    def _start_state_poll(self) -> None:
        """Poll configured modules once; again when an output leaves stale."""
        if not self.poll_state_on_start:
            return
        if self.can_bus.read_only:
            self.logger.info("State poll at start-up skipped: read-only mode")
            return
        self._state_poller = StatePoller(
            self.can_bus, logger=self.logger.getChild("state_poll")
        )
        for device in self.devices:
            subscribe = getattr(device, "subscribe_stale_recovery", None)
            if subscribe is not None:
                subscribe(self._on_stale_recovered)
        self._state_poller.start(self.devices)

    def _on_stale_recovered(self, device: ScheiberCanDevice) -> None:
        if self._state_poller is not None:
            self._state_poller.request(device, reason="output recovered from stale")

    def stop(self) -> None:
        """Stop CAN message processing."""
        self._running = False

        if self._timeout_timer:
            self._timeout_timer.cancel()
            self._timeout_timer = None

        if self._state_poller is not None:
            self._state_poller.stop()
            self._state_poller = None

        # Cancel state save timer
        if self._state_timer:
            self._state_timer.cancel()
            self._state_timer = None

        # Save state one last time
        if self.state_file and self._state_dirty:
            self._save_state()

        # Stop CAN bus
        self.can_bus.stop()

        self.logger.info("Scheiber system stopped")

    def subscribe_to_stats(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        """
        Subscribe to CAN bus statistics updates.

        Args:
            callback: Function called with statistics dict
        """
        self.can_bus.subscribe_to_stats(callback)

    def subscribe_to_messages(self, callback: Callable[[can.Message], None]) -> None:
        """Subscribe to raw CAN messages from the shared CAN runtime."""
        self.can_bus.subscribe_to_messages(callback)

    def unsubscribe_from_messages(
        self, callback: Callable[[can.Message], None]
    ) -> None:
        """Unsubscribe from raw CAN messages."""
        self.can_bus.unsubscribe_from_messages(callback)

    def _on_can_message(self, msg: can.Message) -> None:
        """
        Handle incoming CAN message.

        Routes message to matching device(s).
        """
        self._check_timeouts()

        if is_remote_frame(msg):
            # A request for a frame, never data. Only a device that says so
            # sees one: the gateway logs a service tool's 096C poll, which
            # stops its relay.
            for device, matcher in self._matchers:
                if getattr(device, "handles_remote_frames", False) and matcher.matches(
                    msg
                ):
                    device.process_message(msg)
            if msg.arbitration_id not in self._remote_ids:
                self._remote_ids.add(msg.arbitration_id)
                self.logger.debug(
                    f"Remote frame on the bus: {describe_frame(msg.arbitration_id)}"
                )
            return

        # Find matching device(s)
        matched = False
        for device, matcher in self._matchers:
            if matcher.matches(msg):
                matched = True
                try:
                    device.process_message(msg)
                    self._mark_state_dirty()
                except Exception as e:
                    self.logger.error(
                        f"Error processing message in {device}: {e}", exc_info=True
                    )

        if not matched:
            self._log_unmatched(msg)

        # Re-evaluate the system-wide stale aggregate. Detection happens on output
        # status frames and recovery on device heartbeats, so this is the one point
        # that observes both.
        self._evaluate_stale()

    def _log_unmatched(self, msg: can.Message) -> None:
        """Log a frame no configured device handled."""
        if (msg.arbitration_id >> 16) == FAMILY_DISPLAY_ALARM:
            alarm = decode_display_alarm(msg)
            if alarm is not None:
                # What the code stands for is a hypothesis: log, no entity.
                self.logger.info(
                    f"Display alarm code 0x{alarm['code']:04X} "
                    f"{'raised' if alarm['raised'] else 'cleared'} "
                    f"(data {alarm['data_hex']})"
                )
                return

        if classify_frame(msg.arbitration_id) is not None:
            # A family the reference knows, from a module nobody configured.
            if msg.arbitration_id not in self._known_unhandled_ids:
                self._known_unhandled_ids.add(msg.arbitration_id)
                self.logger.debug(
                    "Known frame, no configured device: "
                    f"{describe_frame(msg.arbitration_id)} "
                    f"Data: {msg.data.hex()}"
                )
            return

        # Log unknown arbitration IDs (once)
        if msg.arbitration_id not in self._unknown_ids:
            self._unknown_ids.add(msg.arbitration_id)
            self.logger.warning(
                f"Unknown CAN ID: 0x{msg.arbitration_id:08X} " f"Data: {msg.data.hex()}"
            )

    def _schedule_timeout_check(self) -> None:
        """Run the time-based checks once a second, frames or not."""
        if not self._running or not self._timed_devices:
            return

        def tick():
            if self._running:
                self._check_timeouts()
                self._schedule_timeout_check()

        self._timeout_timer = threading.Timer(1.0, tick)
        self._timeout_timer.daemon = True
        self._timeout_timer.start()

    def _check_timeouts(self, now: Optional[float] = None) -> None:
        """Run the devices' time-based checks, at most once a second."""
        if not self._timed_devices:
            return
        if now is None:
            now = time.monotonic()
        if (
            self._last_timeout_check is not None
            and now - self._last_timeout_check < 1.0
        ):
            return
        self._last_timeout_check = now
        for device in self._timed_devices:
            try:
                device.check_timeouts()
            except Exception as e:  # pragma: no cover - defensive
                self.logger.error(f"Timeout check failed for {device}: {e}")

    def get_stale_outputs(self) -> List[str]:
        """
        Return entity IDs of all outputs currently reporting a stale setpoint.

        A stale output is one broadcasting a non-zero brightness setpoint while
        de-energised, which indicates a Bloc9 stuck in its hold-to-dim cycle.
        """
        stale: List[str] = []
        for device in self.devices:
            getter = getattr(device, "get_stale_outputs", None)
            if getter is None:
                continue
            try:
                stale.extend(getter())
            except Exception as e:  # pragma: no cover - defensive
                self.logger.error(f"Stale query failed for {device}: {e}")
        return stale

    def has_stale_outputs(self) -> bool:
        """Return True while any output in the system is stale."""
        return bool(self.get_stale_outputs())

    def subscribe_to_stale_change(self, callback: Callable[[bool], None]) -> None:
        """
        Subscribe to changes of the system-wide stale indicator.

        The callback receives True when at least one output becomes stale and
        False when the last stale output recovers. It fires on transitions only.
        """
        if callback not in self._stale_observers:
            self._stale_observers.append(callback)
            # Prime the new subscriber with the current value.
            try:
                callback(self._stale_active)
            except Exception as e:
                self.logger.error(f"Error in stale observer callback: {e}")

    def _evaluate_stale(self) -> None:
        """Recompute the stale aggregate and notify observers on transitions."""
        active = self.has_stale_outputs()
        if active == self._stale_active:
            return

        self._stale_active = active
        if active:
            self.logger.warning(
                f"Scheiber system has stale outputs: {', '.join(self.get_stale_outputs())}"
            )
        else:
            self.logger.info("Scheiber system has no stale outputs, indicator cleared")

        for observer in self._stale_observers:
            try:
                observer(active)
            except Exception as e:
                self.logger.error(f"Error in stale observer callback: {e}")

    def _mark_state_dirty(self) -> None:
        """Mark state as dirty (needs saving)."""
        with self._state_lock:
            self._state_dirty = True

    def _load_state(self) -> None:
        """Load state from file."""
        if not self.state_file:
            return

        state_path = Path(self.state_file)
        if not state_path.exists():
            self.logger.info(f"No state file found: {self.state_file}")
            return

        try:
            with open(state_path, "r") as f:
                state_data = json.load(f)
            self.restore_state(state_data)
            self.logger.info(f"Loaded state from: {self.state_file}")
        except Exception as e:
            self.logger.error(f"Failed to load state: {e}")

    def _save_state(self) -> None:
        """Save state to file."""
        if not self.state_file:
            return

        try:
            state_data = self.save_state()
            state_path = Path(self.state_file)
            state_path.parent.mkdir(parents=True, exist_ok=True)

            # Write atomically (write to temp, then rename)
            temp_path = state_path.with_suffix(".tmp")
            with open(temp_path, "w") as f:
                json.dump(state_data, f, indent=2)
            temp_path.replace(state_path)

            with self._state_lock:
                self._state_dirty = False

            self.logger.debug(f"Saved state to: {self.state_file}")
        except Exception as e:
            self.logger.error(f"Failed to save state: {e}")

    def _schedule_state_save(self) -> None:
        """Schedule periodic state saving."""
        if not self._running:
            return

        def save_if_dirty():
            if self._running:
                with self._state_lock:
                    should_save = self._state_dirty

                if should_save:
                    self._save_state()

                # Schedule next save
                self._schedule_state_save()

        self._state_timer = threading.Timer(self._state_interval, save_if_dirty)
        self._state_timer.daemon = True
        self._state_timer.start()
