"""
MQTT binary sensor for the load a Bloc9 senses on an output.
"""

import json
import logging
from typing import Any, List

import paho.mqtt.client as mqtt

from .discovery_name import format_discovery_name


class MQTTLoadSensor:
    """
    Home Assistant binary sensor reporting sensed load on a Bloc9 output.

    A Bloc9 reports, next to an output's on/off state, whether load current
    flows on it. On an output that is permanently on this is the only sign that
    the consumer behind it is working: a pressure pump keeping the freshwater
    system up, an automatic bilge pump started by its float switch.

    One sensor is published per switch or light entity as
    `binary_sensor.<entity_id>_load`. A logical entity spanning several outputs
    is ON while any of its outputs senses a load.
    """

    def __init__(
        self,
        hardware_outputs: List[Any],
        device_type: str,
        device_id: int,
        mqtt_client: mqtt.Client,
        segment_id: int = 0,
        mqtt_topic_prefix: str = "homeassistant",
        device_class: str = "running",
        enabled_by_default: bool = True,
    ):
        """
        Initialize the load sensor.

        Args:
            hardware_outputs: Output instances from the scheiber module that
                share one entity_id
            device_type: Device type of the first output (e.g., 'bloc9')
            device_id: Device bus ID of the first output
            mqtt_client: MQTT client instance
            segment_id: Device segment ID of the first output
            mqtt_topic_prefix: MQTT topic prefix
            device_class: Home Assistant binary_sensor device class
            enabled_by_default: Whether Home Assistant enables the entity
        """
        first = hardware_outputs[0]
        self.hardware_outputs = hardware_outputs
        self.mqtt_client = mqtt_client
        self.mqtt_topic_prefix = mqtt_topic_prefix
        self.device_class = device_class
        self.enabled_by_default = enabled_by_default

        output_name = f"s{first.switch_nr + 1}"
        device_slug = f"{device_id}" if segment_id == 0 else f"{device_id}_{segment_id}"
        self.unique_id = f"scheiber_{device_type}_{device_slug}_{output_name}_load"
        self.entity_id = f"{first.entity_id}_load"
        self.discovery_name = f"{format_discovery_name(first.entity_id)} Load"
        self.logger = logging.getLogger(f"{__name__}.{self.entity_id}")

        base_topic = (
            f"{mqtt_topic_prefix}/scheiber/{device_type}/{device_slug}/"
            f"{output_name}/load"
        )
        self.config_topic = f"{mqtt_topic_prefix}/binary_sensor/{self.entity_id}/config"
        self.state_topic = f"{base_topic}/state"
        self.availability_topic = f"{base_topic}/availability"

        for output in hardware_outputs:
            output.subscribe_load(self._on_load_change)

    def publish_discovery(self) -> None:
        """Publish Home Assistant MQTT Discovery config."""
        discovery_config = {
            "name": self.discovery_name,
            "unique_id": self.unique_id,
            "state_topic": self.state_topic,
            "availability_topic": self.availability_topic,
            "device_class": self.device_class,
            "payload_on": "ON",
            "payload_off": "OFF",
            "enabled_by_default": self.enabled_by_default,
            "device": {
                "identifiers": ["scheiber_system"],
                "name": "Scheiber",
                "model": "Marine Lighting Control System",
                "manufacturer": "Scheiber",
            },
        }

        self.mqtt_client.publish(
            self.config_topic, json.dumps(discovery_config), retain=True, qos=1
        )
        self.logger.debug("Published discovery config")

    def publish_availability(self, available: bool = True) -> None:
        """Publish availability."""
        payload = "online" if available else "offline"
        self.mqtt_client.publish(self.availability_topic, payload, retain=True, qos=1)

    def publish_state(self) -> None:
        """Publish the current load state."""
        load = any(output.has_load() for output in self.hardware_outputs)
        payload = "ON" if load else "OFF"
        self.mqtt_client.publish(self.state_topic, payload, retain=True, qos=1)
        self.logger.info(f"Published state to {self.state_topic}: {payload}")

    def _on_load_change(self, load: bool) -> None:
        """Handle a load change of one of the outputs."""
        self.publish_state()
