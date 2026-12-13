"""
MQTT Bridge implementation for Home Assistant integration.

Bridges Scheiber CAN devices to Home Assistant via MQTT Discovery.
"""

import json
import logging

# Add parent directory to path for scheiber module
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import paho.mqtt.client as mqtt

sys.path.insert(0, str(Path(__file__).parent.parent))

from scheiber import ScheiberSystem, create_scheiber_system

from .air_switch_button import MQTTAirSwitchButton
from .button import MQTTButton
from .diagnostic_sensor import MQTTBinaryStatus, MQTTDiagnosticSensor
from .generator import create_generator_entities
from .light import MQTTLight
from .load_sensor import MQTTLoadSensor
from .logical_entity import MQTTLogicalButton, MQTTLogicalLight, MQTTLogicalSwitch
from .sensor import MQTTSensor
from .stale_indicator import MQTTStaleIndicator
from .switch import MQTTSwitch


class MQTTBridge:
    """
    MQTT Bridge for Home Assistant integration.

    Features:
    - Home Assistant MQTT Discovery
    - State publishing with observer pattern
    - Command handling for lights (brightness, fade, flash)
    - Automatic reconnection
    - Clean shutdown
    """

    def __init__(
        self,
        can_interface: str,
        mqtt_host: str,
        mqtt_port: int = 1883,
        mqtt_user: Optional[str] = None,
        mqtt_password: Optional[str] = None,
        mqtt_topic_prefix: str = "homeassistant",
        config_path: Optional[str] = None,
        state_file: Optional[str] = None,
        log_level: str = "info",
        read_only: bool = False,
        poll_state_on_start: bool = False,
    ):
        """
        Initialize MQTT Bridge.

        Args:
            can_interface: CAN interface name (e.g., 'can0')
            mqtt_host: MQTT broker hostname
            mqtt_port: MQTT broker port
            mqtt_user: MQTT username (optional)
            mqtt_password: MQTT password (optional)
            mqtt_topic_prefix: Topic prefix (default: 'homeassistant')
            config_path: Path to scheiber-config.yaml config file
            state_file: Path to state persistence file
            log_level: Logging level
            read_only: Read-only mode (no CAN commands)
            poll_state_on_start: Read module state by remote frame at start-up
        """
        self.logger = logging.getLogger(__name__)
        self.mqtt_topic_prefix = mqtt_topic_prefix
        self.read_only = read_only
        self._running = False

        # Create Scheiber system
        self.logger.info("Creating Scheiber system...")
        self.system: ScheiberSystem = create_scheiber_system(
            can_interface=can_interface,
            config_path=config_path,
            state_file=state_file,
            log_level=log_level,
            read_only=read_only,
            poll_state_on_start=poll_state_on_start,
        )

        # Create MQTT client
        self.logger.info(f"Connecting to MQTT broker {mqtt_host}:{mqtt_port}...")
        self.mqtt_client = mqtt.Client()

        if mqtt_user and mqtt_password:
            self.mqtt_client.username_pw_set(mqtt_user, mqtt_password)

        self.mqtt_client.on_connect = self._on_mqtt_connect
        self.mqtt_client.on_message = self._on_mqtt_message

        try:
            self.mqtt_client.connect(mqtt_host, mqtt_port, 60)
            self.mqtt_client.loop_start()
        except Exception as e:
            self.logger.error(f"Failed to connect to MQTT broker: {e}")
            raise

        # Track MQTT entities (lights and switches)
        self._mqtt_entities: List[Any] = []

        # System-level diagnostic entity. Kept out of _mqtt_entities because it
        # has no command topic and must not join the command dispatch path.
        self._stale_indicator: Optional[MQTTStaleIndicator] = None
        self._load_sensors: List[MQTTLoadSensor] = []
        # Diagnostics and read-only statuses: republished on reconnect.
        self._diagnostic_entities: List[Any] = []

    def start(self):
        """Start the bridge."""
        if self._running:
            return

        self._running = True
        self.logger.info("Starting MQTT bridge...")

        devices = self.system.get_all_devices()
        self._setup_bloc9_outputs(devices)
        for device in devices:
            self._setup_sensor_device(device)
        self._setup_generator_devices(devices)
        self._setup_air_switch_buttons(devices)
        self._setup_diagnostics(devices)
        self._setup_stale_indicator()

        # Subscribe to CAN statistics
        self.system.subscribe_to_stats(self._on_can_stats)

        # Start CAN system
        self.system.start()

        self.logger.info("MQTT bridge started")

    def stop(self):
        """Stop the bridge."""
        if not self._running:
            return

        self._running = False
        self.logger.info("Stopping MQTT bridge...")

        # Stop system
        self.system.stop()

        # Stop MQTT
        self.mqtt_client.loop_stop()
        self.mqtt_client.disconnect()

        self.logger.info("MQTT bridge stopped")

    def _setup_bloc9_outputs(self, devices):
        """Create MQTT entities for direct and logical Bloc9 outputs."""
        light_entries: Dict[str, List[Dict[str, Any]]] = {}
        switch_entries: Dict[str, List[Dict[str, Any]]] = {}
        pulse_entries: Dict[str, List[Dict[str, Any]]] = {}

        for device in devices:
            device_type = device.__class__.__name__.lower().replace("device", "")
            device_id = device.device_id
            segment_id = getattr(device, "segment_id", 0)
            if not isinstance(segment_id, int):
                segment_id = 0

            for hardware_light in getattr(device, "get_lights", lambda: [])():
                light_entries.setdefault(hardware_light.entity_id, []).append(
                    {
                        "hardware": hardware_light,
                        "device_type": device_type,
                        "device_id": device_id,
                        "segment_id": segment_id,
                    }
                )

            for hardware_switch in getattr(device, "get_switches", lambda: [])():
                switch_entries.setdefault(hardware_switch.entity_id, []).append(
                    {
                        "hardware": hardware_switch,
                        "device_type": device_type,
                        "device_id": device_id,
                        "segment_id": segment_id,
                    }
                )

            for hardware_pulse in getattr(device, "get_pulses", lambda: [])():
                pulse_entries.setdefault(hardware_pulse.entity_id, []).append(
                    {
                        "hardware": hardware_pulse,
                        "device_type": device_type,
                        "device_id": device_id,
                        "segment_id": segment_id,
                    }
                )

        for entity_id, entries in light_entries.items():
            if len(entries) > 1:
                mqtt_light = MQTTLogicalLight(
                    hardware_lights=[entry["hardware"] for entry in entries],
                    mqtt_client=self.mqtt_client,
                    mqtt_topic_prefix=self.mqtt_topic_prefix,
                    read_only=self.read_only,
                )
                self.logger.info(
                    f"Setting up logical MQTT light {entity_id} across {len(entries)} outputs"
                )
            else:
                entry = entries[0]
                mqtt_light = MQTTLight(
                    hardware_light=entry["hardware"],
                    device_type=entry["device_type"],
                    device_id=entry["device_id"],
                    segment_id=entry["segment_id"],
                    mqtt_client=self.mqtt_client,
                    mqtt_topic_prefix=self.mqtt_topic_prefix,
                    read_only=self.read_only,
                )
            mqtt_light.publish_discovery()
            mqtt_light.publish_availability(True)
            mqtt_light.subscribe_to_commands()
            mqtt_light.publish_initial_state()
            self._mqtt_entities.append(mqtt_light)
            # A lamp's load says little day to day: published, not enabled.
            self._setup_load_sensor(
                entries, device_class="power", enabled_by_default=False
            )

        for entity_id, entries in switch_entries.items():
            if len(entries) > 1:
                mqtt_switch = MQTTLogicalSwitch(
                    hardware_switches=[entry["hardware"] for entry in entries],
                    mqtt_client=self.mqtt_client,
                    mqtt_topic_prefix=self.mqtt_topic_prefix,
                    read_only=self.read_only,
                )
                self.logger.info(
                    f"Setting up logical MQTT switch {entity_id} across {len(entries)} outputs"
                )
            else:
                entry = entries[0]
                mqtt_switch = MQTTSwitch(
                    hardware_switch=entry["hardware"],
                    device_type=entry["device_type"],
                    device_id=entry["device_id"],
                    segment_id=entry["segment_id"],
                    mqtt_client=self.mqtt_client,
                    mqtt_topic_prefix=self.mqtt_topic_prefix,
                    read_only=self.read_only,
                )
            mqtt_switch.publish_discovery()
            mqtt_switch.publish_availability(True)
            mqtt_switch.subscribe_to_commands()
            mqtt_switch.publish_initial_state()
            self._mqtt_entities.append(mqtt_switch)
            self._setup_load_sensor(
                entries, device_class="running", enabled_by_default=True
            )

        for entity_id, entries in pulse_entries.items():
            if len(entries) > 1:
                mqtt_button = MQTTLogicalButton(
                    hardware_pulses=[entry["hardware"] for entry in entries],
                    mqtt_client=self.mqtt_client,
                    mqtt_topic_prefix=self.mqtt_topic_prefix,
                    read_only=self.read_only,
                )
                self.logger.info(
                    f"Setting up logical MQTT button {entity_id} across {len(entries)} outputs"
                )
            else:
                entry = entries[0]
                mqtt_button = MQTTButton(
                    hardware_pulse=entry["hardware"],
                    device_type=entry["device_type"],
                    device_id=entry["device_id"],
                    segment_id=entry["segment_id"],
                    mqtt_client=self.mqtt_client,
                    mqtt_topic_prefix=self.mqtt_topic_prefix,
                    read_only=self.read_only,
                )
            mqtt_button.publish_discovery()
            mqtt_button.publish_availability(True)
            mqtt_button.subscribe_to_commands()
            mqtt_button.publish_initial_state()
            self._mqtt_entities.append(mqtt_button)

    def _setup_load_sensor(
        self,
        entries: List[Dict[str, Any]],
        device_class: str,
        enabled_by_default: bool,
    ):
        """Create the load binary sensor next to a Bloc9 switch or light."""
        entry = entries[0]
        load_sensor = MQTTLoadSensor(
            hardware_outputs=[e["hardware"] for e in entries],
            device_type=entry["device_type"],
            device_id=entry["device_id"],
            segment_id=entry["segment_id"],
            mqtt_client=self.mqtt_client,
            mqtt_topic_prefix=self.mqtt_topic_prefix,
            device_class=device_class,
            enabled_by_default=enabled_by_default,
        )
        load_sensor.publish_discovery()
        load_sensor.publish_availability(True)
        load_sensor.publish_state()
        self._load_sensors.append(load_sensor)

    def _setup_sensor_device(self, device):
        """Setup MQTT sensors for a single device."""
        device_type = device.__class__.__name__.lower().replace("device", "")
        device_id = device.device_id
        segment_id = getattr(device, "segment_id", 0)
        if not isinstance(segment_id, int):
            segment_id = 0
        route_slug = getattr(device, "route_slug", None)
        if not isinstance(route_slug, str) or not route_slug:
            route_slug = (
                f"{device_id}" if segment_id == 0 else f"{device_id}_{segment_id}"
            )

        self.logger.info(f"Setting up MQTT for {device_type} device {route_slug}")

        # Create MQTT sensor entities
        for hardware_sensor in device.get_sensors():
            mqtt_sensor = MQTTSensor(
                hardware_sensor=hardware_sensor,
                device_type=device_type,
                device_id=device_id,
                segment_id=segment_id,
                mqtt_client=self.mqtt_client,
                mqtt_topic_prefix=self.mqtt_topic_prefix,
            )
            mqtt_sensor.publish_discovery()
            mqtt_sensor.publish_availability(True)
            mqtt_sensor.subscribe_to_updates()
            mqtt_sensor.publish_state()
            self._mqtt_entities.append(mqtt_sensor)

    def _setup_generator_devices(self, devices):
        """Create switch, buttons, running and phase entities for generators."""
        for device in devices:
            generators = getattr(device, "get_generators", lambda: [])()
            if not generators:
                continue
            device_type = device.__class__.__name__.lower().replace("device", "")
            device_id = device.device_id
            segment_id = getattr(device, "segment_id", 0)
            if not isinstance(segment_id, int):
                segment_id = 0
            for generator in generators:
                self.logger.info(
                    f"Setting up MQTT generator control {generator.entity_id} on "
                    f"{device_type} {device.route_slug}"
                )
                for entity in create_generator_entities(
                    generator=generator,
                    device_type=device_type,
                    device_id=device_id,
                    mqtt_client=self.mqtt_client,
                    segment_id=segment_id,
                    mqtt_topic_prefix=self.mqtt_topic_prefix,
                    read_only=self.read_only,
                ):
                    entity.publish_discovery()
                    entity.publish_availability(True)
                    entity.subscribe_to_commands()
                    entity.publish_initial_state()
                    self._mqtt_entities.append(entity)

    def _setup_diagnostics(self, devices):
        """Create diagnostic sensors and read-only statuses of every device."""
        for device in devices:
            for value in getattr(device, "get_diagnostic_sensors", lambda: [])():
                entity = MQTTDiagnosticSensor(
                    hardware_value=value,
                    mqtt_client=self.mqtt_client,
                    mqtt_topic_prefix=self.mqtt_topic_prefix,
                )
                entity.publish_discovery()
                entity.publish_availability(True)
                entity.publish_state()
                self._diagnostic_entities.append(entity)
            for status in getattr(device, "get_binary_sensors", lambda: [])():
                entity = MQTTBinaryStatus(
                    hardware_status=status,
                    mqtt_client=self.mqtt_client,
                    mqtt_topic_prefix=self.mqtt_topic_prefix,
                )
                entity.publish_discovery()
                entity.publish_state()
                self._diagnostic_entities.append(entity)
                self.logger.info(f"Setting up MQTT status {status.entity_id}")

    def _setup_stale_indicator(self):
        """Create the system-wide stale-output diagnostic binary sensor."""
        self._stale_indicator = MQTTStaleIndicator(
            system=self.system,
            mqtt_client=self.mqtt_client,
            mqtt_topic_prefix=self.mqtt_topic_prefix,
        )
        self._stale_indicator.publish_discovery()
        self._stale_indicator.publish_availability(True)
        self._stale_indicator.publish_state()
        self.logger.info("Setting up MQTT stale-output indicator")

    def _setup_air_switch_buttons(self, devices):
        """Create MQTT event entities for configured wireless Air Switch buttons."""
        for device in devices:
            for hardware_button in getattr(
                device, "get_air_switch_buttons", lambda: []
            )():
                mqtt_button = MQTTAirSwitchButton(
                    hardware_button=hardware_button,
                    mqtt_client=self.mqtt_client,
                    mqtt_topic_prefix=self.mqtt_topic_prefix,
                )
                mqtt_button.publish_discovery()
                mqtt_button.publish_availability(True)
                self._mqtt_entities.append(mqtt_button)
                self.logger.info(
                    f"Setting up MQTT Air Switch button {hardware_button.entity_id}"
                )

    def _on_mqtt_connect(self, client, userdata, flags, rc):
        """Handle MQTT connection."""
        if rc == 0:
            self.logger.info("Connected to MQTT broker")

            # Resubscribe to all command topics if reconnecting
            for entity in self._mqtt_entities:
                entity.subscribe_to_commands()
                self.logger.debug(f"Resubscribed to {entity.unique_id}")

            # Republish the diagnostic entity: it is retained but a broker
            # restart would otherwise leave it absent until the next transition.
            if self._stale_indicator is not None:
                self._stale_indicator.publish_availability(True)
                self._stale_indicator.publish_state()
            for load_sensor in self._load_sensors:
                load_sensor.publish_availability(True)
                load_sensor.publish_state()
            for entity in self._diagnostic_entities:
                if isinstance(entity, MQTTDiagnosticSensor):
                    entity.publish_availability(True)
                entity.publish_state()
        else:
            self.logger.error(f"Failed to connect to MQTT broker: {rc}")

    def _on_mqtt_message(self, client, userdata, msg):
        """
        Handle incoming MQTT messages (commands from Home Assistant).

        Args:
            client: MQTT client
            userdata: User data
            msg: MQTT message
        """
        topic = msg.topic
        payload = msg.payload.decode("utf-8")
        is_retained = msg.retain
        timestamp = msg.timestamp

        self.logger.debug(f"MQTT message: {topic} = {payload} (retained={is_retained})")

        # Find the entity that handles this topic
        for entity in self._mqtt_entities:
            if entity.matches_topic(topic):
                entity.handle_command(
                    payload, is_retained=is_retained, timestamp=timestamp
                )
                return

        self.logger.warning(f"No entity found for topic: {topic}")

    def _on_can_stats(self, stats: Dict[str, Any]):
        """
        Handle CAN statistics updates and publish to MQTT.

        Args:
            stats: Statistics dictionary
        """
        self.logger.debug(
            f"CAN Stats: {stats['messages_received']} rx, "
            f"{stats['messages_sent']} tx, "
            f"{stats['unique_ids']} unique IDs"
        )

        # Publish stats to MQTT
        try:
            topic = f"{self.mqtt_topic_prefix}/scheiber/can/stats/state"
            payload = json.dumps(stats)
            self.mqtt_client.publish(topic, payload, retain=False)
        except Exception as e:
            self.logger.error(f"Failed to publish CAN stats to MQTT: {e}")
