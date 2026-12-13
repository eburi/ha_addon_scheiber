"""Shared bridge runtime management for the Scheiber web app."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

import can
from can_mqtt_bridge import MQTTBridge

from scheiber.bloc9_image import decode_image
from scheiber.config_reader import Bloc9ConfigurationReader
from scheiber.discovery import build_bloc9_address_byte


@dataclass
class RuntimeSettings:
    """Runtime settings shared between the web app and the bridge."""

    can_interface: str
    mqtt_host: str
    mqtt_port: int = 1883
    mqtt_user: Optional[str] = None
    mqtt_password: Optional[str] = None
    mqtt_topic_prefix: str = "homeassistant"
    config_path: str = "/config/scheiber-config.yaml"
    state_file: Optional[str] = None
    interactions_log_file: Optional[str] = None
    air_switch_discovery_state_file: Optional[str] = None
    log_level: str = "info"
    read_only: bool = False
    poll_state_on_start: bool = True
    allow_configuration_read: bool = False
    host: str = "0.0.0.0"
    port: int = 8099
    web_ui_enabled: bool = True
    mcp_server_enabled: bool = False


class BridgeRuntimeController:
    """Manage a single shared MQTT bridge instance for the web app."""

    def __init__(
        self,
        settings: RuntimeSettings,
        bridge_factory=MQTTBridge,
        logger: Optional[logging.Logger] = None,
    ):
        self.settings = settings
        self.bridge_factory = bridge_factory
        self.logger = logger or logging.getLogger(__name__)

        self._bridge = None
        self._lock = threading.RLock()
        self._raw_message_subscribers: List[Callable[[can.Message], None]] = []
        self._last_error: Optional[str] = None
        self._started_at: Optional[float] = None
        self._last_reload_at: Optional[float] = None
        self._configuration_reader: Optional[Bloc9ConfigurationReader] = None

    def start(self) -> None:
        """Start the managed bridge."""
        with self._lock:
            if self._bridge is not None:
                return
            bridge = self._create_bridge()
            try:
                bridge.start()
                self._attach_subscribers(bridge)
            except Exception as exc:
                self._last_error = str(exc)
                bridge.stop()
                raise

            self._bridge = bridge
            self._started_at = time.time()
            self._last_reload_at = self._started_at
            self._last_error = None
            self.logger.info("Scheiber bridge runtime started")

    def stop(self) -> None:
        """Stop the managed bridge."""
        with self._lock:
            if self._bridge is None:
                return
            try:
                self._bridge.stop()
            finally:
                self._bridge = None
            self.logger.info("Scheiber bridge runtime stopped")

    def reload(self) -> None:
        """Reload the bridge using the current settings/config file."""
        with self._lock:
            old_bridge = self._bridge
            self._bridge = None

            if old_bridge is not None:
                old_bridge.stop()

            bridge = self._create_bridge()
            try:
                bridge.start()
                self._attach_subscribers(bridge)
            except Exception as exc:
                self._last_error = str(exc)
                try:
                    bridge.stop()
                except Exception:
                    pass
                self.logger.error(f"Failed to reload bridge runtime: {exc}")
                raise

            self._bridge = bridge
            self._last_reload_at = time.time()
            self._last_error = None
            self.logger.info("Scheiber bridge runtime reloaded")

    def subscribe_to_messages(self, callback: Callable[[can.Message], None]) -> None:
        """Subscribe to raw CAN messages from the shared runtime."""
        with self._lock:
            if callback not in self._raw_message_subscribers:
                self._raw_message_subscribers.append(callback)
                if self._bridge is not None:
                    self._bridge.system.subscribe_to_messages(callback)

    def unsubscribe_from_messages(
        self, callback: Callable[[can.Message], None]
    ) -> None:
        """Remove a raw CAN message subscriber."""
        with self._lock:
            if callback in self._raw_message_subscribers:
                self._raw_message_subscribers.remove(callback)
                if self._bridge is not None:
                    self._bridge.system.unsubscribe_from_messages(callback)

    def send_bloc9_command(
        self,
        bus_id: int,
        switch_nr: int,
        on: bool,
        brightness: Optional[int] = None,
        segment_id: int = 0,
    ) -> int:
        """Send a CAN command to a Bloc9 output for live testing via the web UI.

        Uses the same protocol as Bloc9Device._send_switch_command:
        - can_id = 0x02360600 | (0x80 | (bus_id << 3) | segment_id)
        - data = [switch_nr, mode, 0x00, brightness_byte]
        - mode: 0x00=OFF, 0x01=ON (full), 0x11=PWM dim
        - switch_nr is 0-indexed (S1=0 … S6=5)
        """
        with self._lock:
            if self._bridge is None:
                raise RuntimeError("Bridge is not running")
            if self.settings.read_only:
                raise RuntimeError("Bridge is running in read-only mode")
            if not 0 <= switch_nr <= 5:
                raise ValueError("switch_nr must be between 0 and 5")
            if brightness is not None and not 0 <= brightness <= 255:
                raise ValueError("brightness must be between 0 and 255")

            can_id = 0x02360600 | build_bloc9_address_byte(bus_id, segment_id)

            if not on or (brightness is not None and brightness <= 2):
                mode = 0x00
                brightness_byte = 0x00
            elif brightness is None or brightness >= 253:
                mode = 0x01
                brightness_byte = 0x00
            else:
                mode = 0x11
                brightness_byte = brightness

            data = bytes([switch_nr, mode, 0x00, brightness_byte])
            self._bridge.system.can_bus.send_message(can_id, data)
            return can_id

    def read_bloc9_configuration(self, bus_id: int, segment_id: int = 0) -> dict:
        """
        Read one configured Bloc9's configuration image, on a person's request.

        Refused unless the add-on option allow_configuration_read is on, in
        read-only mode, and for a Bloc9 that is not configured. Reads only
        (scheiber.config_reader); one module at a time.
        """
        if not self.settings.allow_configuration_read:
            raise PermissionError(
                "Reading a module's configuration is off; turn on the add-on "
                "option allow_configuration_read"
            )
        if self.settings.read_only:
            raise RuntimeError("Bridge is running in read-only mode")
        with self._lock:
            if self._bridge is None:
                raise RuntimeError("Bridge is not running")
            system = self._bridge.system
            if system.get_device("bloc9", bus_id, segment_id) is None:
                raise ValueError(f"Bloc9 {bus_id}/{segment_id} is not configured")
            if self._configuration_reader is None or (
                self._configuration_reader.can_bus is not system.can_bus
            ):
                self._configuration_reader = Bloc9ConfigurationReader(
                    system.can_bus, logger=self.logger.getChild("config_read")
                )
            reader = self._configuration_reader
        image = reader.read(bus_id, segment_id, identifier=0x0000)
        return decode_image(image)

    def has_live_runtime(self) -> bool:
        """Return whether the bridge is active."""
        with self._lock:
            return self._bridge is not None

    def get_status(self) -> dict:
        """Return a JSON-serializable runtime status snapshot."""
        with self._lock:
            effective_config_path = self._effective_config_path()
            config_exists = Path(self.settings.config_path).exists()
            return {
                "running": self._bridge is not None,
                "last_error": self._last_error,
                "started_at": self._started_at,
                "last_reload_at": self._last_reload_at,
                "can_interface": self.settings.can_interface,
                "mqtt_host": self.settings.mqtt_host,
                "mqtt_port": self.settings.mqtt_port,
                "config_path": self.settings.config_path,
                "effective_config_path": effective_config_path,
                "config_exists": config_exists,
                "state_file": self.settings.state_file,
                "read_only": self.settings.read_only,
                "poll_state_on_start": self.settings.poll_state_on_start,
                "allow_configuration_read": self.settings.allow_configuration_read,
                "web_ui_enabled": self.settings.web_ui_enabled,
                "mcp_server_enabled": self.settings.mcp_server_enabled,
            }

    def _attach_subscribers(self, bridge) -> None:
        for callback in self._raw_message_subscribers:
            bridge.system.subscribe_to_messages(callback)

    def _effective_config_path(self) -> Optional[str]:
        path = Path(self.settings.config_path)
        return self.settings.config_path if path.exists() else None

    def _create_bridge(self):
        config_path = self._effective_config_path()
        return self.bridge_factory(
            can_interface=self.settings.can_interface,
            mqtt_host=self.settings.mqtt_host,
            mqtt_port=self.settings.mqtt_port,
            mqtt_user=self.settings.mqtt_user,
            mqtt_password=self.settings.mqtt_password,
            mqtt_topic_prefix=self.settings.mqtt_topic_prefix,
            config_path=config_path,
            state_file=self.settings.state_file,
            log_level=self.settings.log_level,
            read_only=self.settings.read_only,
            poll_state_on_start=self.settings.poll_state_on_start,
        )
