"""
Diagnostic readings every configured module gives without configuration.

- :class:`DiagnosticValue`: one reported value (a module's supply voltage,
  its configuration signature) with the observer interface the bridge's
  sensor entities use.
- :class:`ConfigurationSignature`: bytes 1-4 of a module's heartbeat. Bytes
  2-4 changed exactly when a module was reconfigured (after an image write in
  bloc9-config-read-write.txt, at the end of bloc9-learn-session.txt) and at
  no other time in five weeks, so a change is logged.

Reading only; nothing here sends.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional

import can

from .frames import decode_heartbeat


class DiagnosticValue:
    """A diagnostic reading of one module, published as a sensor."""

    entity_category = "diagnostic"

    def __init__(
        self,
        name: str,
        entity_id: str,
        unit_of_measurement: Optional[str] = None,
        device_class: Optional[str] = None,
        state_class: Optional[str] = None,
        icon: Optional[str] = None,
    ):
        self.name = name
        self.entity_id = entity_id
        self.unit_of_measurement = unit_of_measurement
        self.device_class = device_class
        self.state_class = state_class
        self.icon = icon
        self.value: Any = None
        self._observers: List[Callable[[Dict[str, Any]], None]] = []
        self.logger = logging.getLogger(f"{__name__}.{entity_id}")

    def subscribe(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        if callback not in self._observers:
            self._observers.append(callback)

    def unsubscribe(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        if callback in self._observers:
            self._observers.remove(callback)

    def get_value(self) -> Any:
        return self.value

    def set_value(self, value: Any) -> None:
        """Store a value and notify observers if it changed."""
        if value == self.value:
            return
        self.value = value
        for observer in self._observers:
            try:
                observer({"value": value})
            except Exception as e:
                self.logger.error(f"Error in diagnostic observer callback: {e}")

    def __str__(self) -> str:
        return f"DiagnosticValue({self.entity_id}={self.value})"


def diagnostic_entity_prefix(device_type: str, route_slug: str) -> str:
    """Entity-id prefix of a module's diagnostic sensors."""
    return f"scheiber_{device_type}_{route_slug.lower()}"


class ConfigurationSignature(DiagnosticValue):
    """Bytes 1-4 of a module's heartbeat as hex; logs a reconfiguration."""

    def __init__(
        self,
        device_type: str,
        route_slug: str,
        label: str,
        logger: Optional[logging.Logger] = None,
    ):
        super().__init__(
            name=f"{label} configuration signature",
            entity_id=(
                f"{diagnostic_entity_prefix(device_type, route_slug)}"
                "_configuration_signature"
            ),
            icon="mdi:fingerprint",
        )
        self.label = label
        if logger is not None:
            self.logger = logger

    def process_heartbeat(self, msg: can.Message) -> bool:
        """Read a heartbeat; return True if it was one."""
        heartbeat = decode_heartbeat(msg)
        if heartbeat is None:
            return False
        previous = self.value
        if (
            isinstance(previous, str)
            and len(previous) == 8
            and previous[2:] != heartbeat["configuration"]
        ):
            self.logger.warning(
                f"{self.label} was reconfigured: heartbeat configuration bytes "
                f"changed from {previous[2:]} to {heartbeat['configuration']} "
                f"(signature {previous} -> {heartbeat['signature']})"
            )
        self.set_value(heartbeat["signature"])
        return True


def supply_voltage_value(device_type: str, route_slug: str, label: str):
    """The diagnostic sensor for a module's own supply voltage."""
    return DiagnosticValue(
        name=f"{label} supply voltage",
        entity_id=f"{diagnostic_entity_prefix(device_type, route_slug)}_supply_voltage",
        unit_of_measurement="V",
        device_class="voltage",
        state_class="measurement",
    )
