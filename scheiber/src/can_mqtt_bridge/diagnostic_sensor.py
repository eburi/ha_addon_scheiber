"""
MQTT entities for module diagnostics that need no configuration.

- :class:`MQTTDiagnosticSensor`: a module's supply voltage or configuration
  signature, a Home Assistant ``sensor`` in the diagnostic category.
- :class:`MQTTBinaryStatus`: a read-only on/off reading such as the
  gateway's NMEA 2000 relay, a ``binary_sensor`` that is unavailable while
  its state is unknown.
"""

import json
import logging
from typing import Any

import paho.mqtt.client as mqtt

from .discovery_name import format_discovery_name

SCHEIBER_DEVICE = {
    "identifiers": ["scheiber_system"],
    "name": "Scheiber",
    "model": "Marine Lighting Control System",
    "manufacturer": "Scheiber",
}


class MQTTDiagnosticSensor:
    """Expose a DiagnosticValue as a Home Assistant diagnostic sensor."""

    def __init__(
        self,
        hardware_value: Any,
        mqtt_client: mqtt.Client,
        mqtt_topic_prefix: str = "homeassistant",
    ):
        self.value = hardware_value
        self.mqtt_client = mqtt_client
        self.mqtt_topic_prefix = mqtt_topic_prefix
        self.entity_id = hardware_value.entity_id
        self.unique_id = hardware_value.entity_id
        self.logger = logging.getLogger(f"{__name__}.{self.entity_id}")

        base_topic = f"{mqtt_topic_prefix}/scheiber/diagnostic/{self.entity_id}"
        self.config_topic = f"{mqtt_topic_prefix}/sensor/{self.entity_id}/config"
        self.state_topic = f"{base_topic}/state"
        self.availability_topic = f"{base_topic}/availability"

        hardware_value.subscribe(self._on_change)

    def publish_discovery(self) -> None:
        config = {
            "name": format_discovery_name(self.entity_id),
            "unique_id": self.unique_id,
            "default_entity_id": f"sensor.{self.entity_id}",
            "state_topic": self.state_topic,
            "availability_topic": self.availability_topic,
            "entity_category": "diagnostic",
            "device": SCHEIBER_DEVICE,
        }
        if self.value.unit_of_measurement:
            config["unit_of_measurement"] = self.value.unit_of_measurement
        if self.value.device_class:
            config["device_class"] = self.value.device_class
        if self.value.state_class:
            config["state_class"] = self.value.state_class
        if self.value.icon:
            config["icon"] = self.value.icon
        self.mqtt_client.publish(
            self.config_topic, json.dumps(config), retain=True, qos=1
        )

    def publish_availability(self, available: bool = True) -> None:
        payload = "online" if available else "offline"
        self.mqtt_client.publish(self.availability_topic, payload, retain=True, qos=1)

    def publish_state(self) -> None:
        value = self.value.get_value()
        if value is None:
            return
        self.mqtt_client.publish(self.state_topic, str(value), retain=True, qos=1)

    def _on_change(self, _state: Any) -> None:
        self.publish_state()


class MQTTBinaryStatus:
    """Expose a read-only on/off reading as a Home Assistant binary sensor."""

    def __init__(
        self,
        hardware_status: Any,
        mqtt_client: mqtt.Client,
        mqtt_topic_prefix: str = "homeassistant",
        device_class: str = "running",
    ):
        self.status = hardware_status
        self.mqtt_client = mqtt_client
        self.mqtt_topic_prefix = mqtt_topic_prefix
        self.device_class = device_class
        self.entity_id = hardware_status.entity_id
        self.unique_id = hardware_status.entity_id
        self.logger = logging.getLogger(f"{__name__}.{self.entity_id}")

        base_topic = f"{mqtt_topic_prefix}/scheiber/status/{self.entity_id}"
        self.config_topic = f"{mqtt_topic_prefix}/binary_sensor/{self.entity_id}/config"
        self.state_topic = f"{base_topic}/state"
        self.availability_topic = f"{base_topic}/availability"

        hardware_status.subscribe(self._on_change)

    def publish_discovery(self) -> None:
        config = {
            "name": self.status.name,
            "unique_id": self.unique_id,
            "default_entity_id": f"binary_sensor.{self.entity_id}",
            "state_topic": self.state_topic,
            "availability_topic": self.availability_topic,
            "device_class": self.device_class,
            "payload_on": "ON",
            "payload_off": "OFF",
            "device": SCHEIBER_DEVICE,
        }
        self.mqtt_client.publish(
            self.config_topic, json.dumps(config), retain=True, qos=1
        )

    def publish_availability(self, available: bool = True) -> None:
        payload = "online" if available else "offline"
        self.mqtt_client.publish(self.availability_topic, payload, retain=True, qos=1)

    def publish_state(self) -> None:
        """Publish ON/OFF, or go unavailable while the state is unknown."""
        state = self.status.is_on()
        if state is None:
            self.publish_availability(False)
            return
        self.publish_availability(True)
        self.mqtt_client.publish(
            self.state_topic, "ON" if state else "OFF", retain=True, qos=1
        )
        self.logger.info(f"Published state to {self.state_topic}: {state}")

    def _on_change(self, _state: Any) -> None:
        self.publish_state()
