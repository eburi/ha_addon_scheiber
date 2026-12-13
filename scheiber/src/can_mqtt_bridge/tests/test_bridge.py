"""
Test cases for MQTTBridge class.

Tests initialization, MQTT discovery, state publishing, and command handling.
"""

import json
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, Mock, call, patch

import pytest

# Add parent directories to path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from can_mqtt_bridge.bridge import MQTTBridge


def create_mock_mqtt_message(topic: str, payload: bytes, retained: bool = False):
    """Helper to create a mock MQTT message with all required attributes."""
    msg = MagicMock()
    msg.topic = topic
    msg.payload = payload
    msg.retain = retained
    msg.timestamp = time.time() if retained else None
    return msg


class TestMQTTBridgeInit:
    """Test MQTTBridge initialization."""

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_initialization_minimal(self, mock_create_system, mock_mqtt_client):
        """Test bridge initializes with minimal parameters."""
        mock_system = MagicMock()
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(
            can_interface="can0",
            mqtt_host="localhost",
        )

        assert bridge.mqtt_topic_prefix == "homeassistant"
        assert bridge.read_only is False
        assert bridge._running is False

        # Verify system creation
        mock_create_system.assert_called_once_with(
            can_interface="can0",
            config_path=None,
            state_file=None,
            log_level="info",
            read_only=False,
            poll_state_on_start=False,
        )

        # Verify MQTT connection
        mock_client.connect.assert_called_once_with("localhost", 1883, 60)
        mock_client.loop_start.assert_called_once()

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_initialization_full_params(self, mock_create_system, mock_mqtt_client):
        """Test bridge initializes with all parameters."""
        mock_system = MagicMock()
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(
            can_interface="can1",
            mqtt_host="mqtt.example.com",
            mqtt_port=8883,
            mqtt_user="test_user",
            mqtt_password="test_pass",
            mqtt_topic_prefix="boat",
            config_path="/path/to/config.yaml",
            state_file="/path/to/state.json",
            log_level="debug",
            read_only=True,
        )

        assert bridge.mqtt_topic_prefix == "boat"
        assert bridge.read_only is True

        # Verify credentials
        mock_client.username_pw_set.assert_called_once_with("test_user", "test_pass")

        # Verify MQTT connection
        mock_client.connect.assert_called_once_with("mqtt.example.com", 8883, 60)

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_initialization_mqtt_failure(self, mock_create_system, mock_mqtt_client):
        """Test bridge handles MQTT connection failure."""
        mock_system = MagicMock()
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_client.connect.side_effect = Exception("Connection failed")
        mock_mqtt_client.return_value = mock_client

        with pytest.raises(Exception, match="Connection failed"):
            MQTTBridge(can_interface="can0", mqtt_host="localhost")


class TestMQTTBridgeStartStop:
    """Test bridge start/stop lifecycle."""

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_start_bridge(self, mock_create_system, mock_mqtt_client):
        """Test starting the bridge."""
        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = []
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        assert bridge._running is True
        mock_system.start.assert_called_once()

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_start_already_running(self, mock_create_system, mock_mqtt_client):
        """Test starting bridge when already running does nothing."""
        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = []
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()
        mock_system.start.reset_mock()

        bridge.start()  # Second call

        mock_system.start.assert_not_called()

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_stop_bridge(self, mock_create_system, mock_mqtt_client):
        """Test stopping the bridge."""
        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = []
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()
        bridge.stop()

        assert bridge._running is False
        mock_system.stop.assert_called_once()
        mock_client.loop_stop.assert_called_once()
        mock_client.disconnect.assert_called_once()


class TestMQTTDiscoveryLights:
    """Test MQTT discovery config publishing for lights."""

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_light_discovery_config(self, mock_create_system, mock_mqtt_client):
        """Test light discovery config is published correctly."""
        # Setup mock light
        mock_light = MagicMock()
        mock_light.name = "Shower"
        mock_light.entity_id = "owners_cabin_light_shower"
        mock_light.switch_nr = 0  # 0-based index
        mock_light.get_state.return_value = {"state": False, "brightness": 0}
        mock_light.subscribe = Mock()

        # Setup mock device
        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        # Find discovery config publish call
        discovery_calls = [
            call
            for call in mock_client.publish.call_args_list
            if "/config" in str(call)
        ]

        assert len(discovery_calls) > 0

        # Get the discovery config
        config_topic = discovery_calls[0][0][0]
        config_payload = discovery_calls[0][0][1]
        config = json.loads(config_payload)

        # Verify config topic (uses entity_id)
        assert config_topic == "homeassistant/light/owners_cabin_light_shower/config"

        # Verify config content
        assert config["name"] == "Owners Cabin Light Shower"
        assert config["unique_id"] == "scheiber_bloc9_7_s1"
        assert config["state_topic"] == "homeassistant/scheiber/bloc9/7/s1/state"
        assert config["command_topic"] == "homeassistant/scheiber/bloc9/7/s1/set"
        assert (
            config["availability_topic"]
            == "homeassistant/scheiber/bloc9/7/s1/availability"
        )
        assert config["brightness"] is True
        assert config["brightness_scale"] == 255
        assert config["schema"] == "json"
        assert config["optimistic"] is False

        # Verify unified device structure
        assert config["device"]["identifiers"] == ["scheiber_system"]
        assert config["device"]["name"] == "Scheiber"
        assert config["device"]["manufacturer"] == "Scheiber"
        assert config["device"]["model"] == "Marine Lighting Control System"

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_duplicate_light_entity_id_creates_one_logical_entity(
        self, mock_create_system, mock_mqtt_client
    ):
        first_light = MagicMock()
        first_light.name = "Underwater Port"
        first_light.entity_id = "underwater_light"
        first_light.switch_nr = 0
        first_light.get_state.return_value = {"state": False, "brightness": 0}
        first_light.subscribe = Mock()

        second_light = MagicMock()
        second_light.name = "Underwater Starboard"
        second_light.entity_id = "underwater_light"
        second_light.switch_nr = 1
        second_light.get_state.return_value = {"state": True, "brightness": 255}
        second_light.subscribe = Mock()

        first_device = MagicMock()
        first_device.__class__.__name__ = "Bloc9Device"
        first_device.device_id = 7
        first_device.segment_id = 0
        first_device.get_lights.return_value = [first_light]
        first_device.get_switches.return_value = []
        first_device.get_sensors.return_value = []

        second_device = MagicMock()
        second_device.__class__.__name__ = "Bloc9Device"
        second_device.device_id = 8
        second_device.segment_id = 0
        second_device.get_lights.return_value = [second_light]
        second_device.get_switches.return_value = []
        second_device.get_sensors.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [first_device, second_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        config_calls = [
            call
            for call in mock_client.publish.call_args_list
            if call[0][0] == "homeassistant/light/underwater_light/config"
        ]

        assert len(config_calls) == 1
        discovery_config = json.loads(config_calls[0][0][1])
        assert (
            discovery_config["unique_id"] == "scheiber_logical_light_underwater_light"
        )
        assert (
            discovery_config["state_topic"]
            == "homeassistant/scheiber/logical/light/underwater_light/state"
        )
        assert first_light.subscribe.call_count == 1
        assert second_light.subscribe.call_count == 1

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_duplicate_pulse_entity_id_creates_one_logical_button(
        self, mock_create_system, mock_mqtt_client
    ):
        first_pulse = MagicMock()
        first_pulse.name = "Door close port"
        first_pulse.entity_id = "flybridge_door_close"
        first_pulse.switch_nr = 1

        second_pulse = MagicMock()
        second_pulse.name = "Door close starboard"
        second_pulse.entity_id = "flybridge_door_close"
        second_pulse.switch_nr = 1

        first_device = MagicMock()
        first_device.__class__.__name__ = "Bloc9Device"
        first_device.device_id = 7
        first_device.segment_id = 0
        first_device.get_lights.return_value = []
        first_device.get_switches.return_value = []
        first_device.get_pulses.return_value = [first_pulse]
        first_device.get_sensors.return_value = []

        second_device = MagicMock()
        second_device.__class__.__name__ = "Bloc9Device"
        second_device.device_id = 8
        second_device.segment_id = 0
        second_device.get_lights.return_value = []
        second_device.get_switches.return_value = []
        second_device.get_pulses.return_value = [second_pulse]
        second_device.get_sensors.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [first_device, second_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        config_calls = [
            call
            for call in mock_client.publish.call_args_list
            if call[0][0] == "homeassistant/button/flybridge_door_close/config"
        ]

        assert len(config_calls) == 1
        discovery_config = json.loads(config_calls[0][0][1])
        assert (
            discovery_config["unique_id"]
            == "scheiber_logical_button_flybridge_door_close"
        )
        assert (
            discovery_config["command_topic"]
            == "homeassistant/scheiber/logical/button/flybridge_door_close/set"
        )


class TestMQTTSensors:
    """Test MQTT sensor setup for Bloc7 devices."""

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_bloc7_sensor_discovery_and_state_publish(
        self, mock_create_system, mock_mqtt_client
    ):
        mock_sensor = MagicMock()
        mock_sensor.name = "Black water 1"
        mock_sensor.entity_id = "black_water_1"
        mock_sensor.unit_of_measurement = "%"
        mock_sensor.device_class = None
        mock_sensor.icon = "mdi:water-percent"
        mock_sensor.get_value.return_value = 51
        mock_sensor.subscribe = Mock()

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc7Device"
        mock_device.device_id = 21
        mock_device.segment_id = 0
        mock_device.route_slug = "21"
        mock_device.get_lights.return_value = []
        mock_device.get_switches.return_value = []
        mock_device.get_sensors.return_value = [mock_sensor]

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        discovery_call = next(
            call
            for call in mock_client.publish.call_args_list
            if call[0][0] == "homeassistant/sensor/black_water_1/config"
        )
        discovery_config = json.loads(discovery_call[0][1])

        assert discovery_config["name"] == "Black Water 1"
        assert discovery_config["unique_id"] == "scheiber_bloc7_21_black_water_1"
        assert (
            discovery_config["state_topic"]
            == "homeassistant/scheiber/bloc7/21/black_water_1/state"
        )
        assert "device_class" not in discovery_config
        assert discovery_config["icon"] == "mdi:water-percent"
        assert discovery_config["unit_of_measurement"] == "%"
        assert discovery_config["state_class"] == "measurement"
        assert mock_sensor.subscribe.call_count == 1
        assert any(
            call[0][0] == "homeassistant/scheiber/bloc7/21/black_water_1/state"
            and call[0][1] == "51"
            for call in mock_client.publish.call_args_list
        )

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_light_discovery_config_includes_segment_id_in_topics(
        self, mock_create_system, mock_mqtt_client
    ):
        mock_light = MagicMock()
        mock_light.name = "S1"
        mock_light.entity_id = "master_cabin_light_shower"
        mock_light.switch_nr = 0
        mock_light.get_state.return_value = {"state": False, "brightness": 0}
        mock_light.subscribe = Mock()

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.segment_id = 3
        mock_device.route_slug = "7_3"
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        discovery_calls = [
            call
            for call in mock_client.publish.call_args_list
            if "/config" in str(call)
        ]

        config_payload = discovery_calls[0][0][1]
        config = json.loads(config_payload)

        assert config["name"] == "Master Cabin Light Shower"
        assert config["unique_id"] == "scheiber_bloc9_7_3_s1"
        assert config["state_topic"] == "homeassistant/scheiber/bloc9/7_3/s1/state"
        assert config["command_topic"] == "homeassistant/scheiber/bloc9/7_3/s1/set"

        # Verify color mode support
        assert config["supported_color_modes"] == ["brightness"]

        # Verify effect support with all easing functions
        assert config["effect"] is True
        assert "effect_list" in config
        assert isinstance(config["effect_list"], list)
        assert len(config["effect_list"]) == 13
        # Verify key easing functions are present
        assert "linear" in config["effect_list"]
        assert "ease_in_out_sine" in config["effect_list"]
        assert "ease_in_quad" in config["effect_list"]
        assert "ease_out_quart" in config["effect_list"]

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_light_availability_published(self, mock_create_system, mock_mqtt_client):
        """Test light availability is published as online."""
        mock_light = MagicMock()
        mock_light.name = "S1"  # Human-readable name
        mock_light.entity_id = "s1"  # Entity ID
        mock_light.switch_nr = 0  # 0-based index
        mock_light.get_state.return_value = {"state": False, "brightness": 0}
        mock_light.subscribe = Mock()

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        # Find availability publish call
        availability_calls = [
            call
            for call in mock_client.publish.call_args_list
            if "availability" in str(call[0][0]) and call[0][1] == "online"
        ]

        assert len(availability_calls) > 0
        assert (
            availability_calls[0][0][0]
            == "homeassistant/scheiber/bloc9/7/s1/availability"
        )

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_light_command_subscription(self, mock_create_system, mock_mqtt_client):
        """Test bridge subscribes to light command topics."""
        mock_light = MagicMock()
        mock_light.name = "S1"  # Human-readable name
        mock_light.entity_id = "s1"  # Entity ID
        mock_light.switch_nr = 0  # 0-based index
        mock_light.get_state.return_value = {"state": False, "brightness": 0}
        mock_light.subscribe = Mock()

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        # Verify subscription
        subscribe_calls = [call[0][0] for call in mock_client.subscribe.call_args_list]
        assert "homeassistant/scheiber/bloc9/7/s1/set" in subscribe_calls


class TestMQTTAirSwitchButtons:
    """Test MQTT event-entity setup for wireless Air Switch buttons."""

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_air_switch_button_discovery_and_press_event(
        self, mock_create_system, mock_mqtt_client
    ):
        from scheiber.air_switch import AirSwitchButton

        hardware_button = AirSwitchButton(
            identity_hex="52AB81",
            button_index=2,
            name="Top Left",
            entity_id="bow_salon_top_left",
        )

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "AirSwitchDevice"
        mock_device.device_id = 1
        mock_device.get_lights.return_value = []
        mock_device.get_switches.return_value = []
        mock_device.get_pulses.return_value = []
        mock_device.get_sensors.return_value = []
        mock_device.get_air_switch_buttons.return_value = [hardware_button]

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        discovery_call = next(
            call
            for call in mock_client.publish.call_args_list
            if call[0][0] == "homeassistant/event/bow_salon_top_left/config"
        )
        discovery_config = json.loads(discovery_call[0][1])
        assert discovery_config["event_types"] == ["press", "short_press", "long_press"]
        assert discovery_config["device_class"] == "button"
        assert discovery_config["unique_id"] == "scheiber_air_switch_52ab81_btn2"

        # A real press on the hardware object should publish a press event,
        # exercising the full device -> MQTT wiring done in bridge.start().
        hardware_button.handle_observation(True)
        state_call = next(
            call
            for call in mock_client.publish.call_args_list
            if call[0][0] == "homeassistant/scheiber/air_switch/52ab81/btn2/state"
        )
        assert json.loads(state_call[0][1]) == {"event_type": "press"}

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_devices_without_air_switch_buttons_are_skipped(
        self, mock_create_system, mock_mqtt_client
    ):
        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = []
        mock_device.get_switches.return_value = []
        mock_device.get_pulses.return_value = []
        mock_device.get_sensors.return_value = []
        mock_device.get_air_switch_buttons.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()  # must not raise

        assert not any(
            "/event/" in call[0][0] for call in mock_client.publish.call_args_list
        )


class TestMQTTDiscoverySwitches:
    """Test MQTT discovery config publishing for switches."""

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_switch_discovery_config(self, mock_create_system, mock_mqtt_client):
        """Test switch discovery config is published correctly."""
        mock_switch = MagicMock()
        mock_switch.name = "Fan"
        mock_switch.entity_id = "owners_cabin_switch_fan"
        mock_switch.switch_nr = 0
        mock_switch.get_state.return_value = False
        mock_switch.subscribe = Mock()

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = []
        mock_device.get_switches.return_value = [mock_switch]

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        # Find discovery config
        discovery_calls = [
            call
            for call in mock_client.publish.call_args_list
            if "/config" in str(call)
        ]

        config_topic = discovery_calls[0][0][0]
        config_payload = discovery_calls[0][0][1]
        config = json.loads(config_payload)

        # Verify config (uses entity_id in config topic, s1 in state topic)
        assert config_topic == "homeassistant/switch/owners_cabin_switch_fan/config"
        assert config["name"] == "Owners Cabin Switch Fan"
        assert config["unique_id"] == "scheiber_bloc9_7_s1"
        assert config["state_topic"] == "homeassistant/scheiber/bloc9/7/s1/state"
        assert config["command_topic"] == "homeassistant/scheiber/bloc9/7/s1/set"
        assert (
            config["availability_topic"]
            == "homeassistant/scheiber/bloc9/7/s1/availability"
        )
        assert config["payload_on"] == "ON"
        assert config["payload_off"] == "OFF"
        assert config["state_on"] == "ON"
        assert config["state_off"] == "OFF"
        assert config["optimistic"] is False


class TestStatePublishing:
    """Test state publishing to MQTT."""

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_light_state_change_published(self, mock_create_system, mock_mqtt_client):
        """Test light state changes are published to MQTT."""
        mock_light = MagicMock()
        mock_light.name = "S1"  # Human-readable name
        mock_light.entity_id = "s1"  # Entity ID
        mock_light.switch_nr = 0  # 0-based index
        mock_light.get_state.return_value = {"state": False, "brightness": 0}

        # Capture the callback
        callback_holder = []

        def capture_callback(callback):
            callback_holder.append(callback)

        mock_light.subscribe = capture_callback

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        # Reset publish calls
        mock_client.publish.reset_mock()

        # Trigger state change
        assert len(callback_holder) == 1
        state_callback = callback_holder[0]
        state_callback({"state": True, "brightness": 200})

        # Verify state published
        publish_calls = [call[0] for call in mock_client.publish.call_args_list]
        state_publishes = [call for call in publish_calls if call[0].endswith("/state")]

        assert len(state_publishes) == 1
        topic, payload = state_publishes[0]
        assert topic == "homeassistant/scheiber/bloc9/7/s1/state"

        state = json.loads(payload)
        assert state["state"] == "ON"
        assert state["brightness"] == 200

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_switch_state_change_published(self, mock_create_system, mock_mqtt_client):
        """Test switch state changes are published to MQTT."""
        mock_switch = MagicMock()
        mock_switch.name = "Switch 1"
        mock_switch.entity_id = "switch_1"
        mock_switch.switch_nr = 0
        mock_switch.get_state.return_value = False

        callback_holder = []

        def capture_callback(callback):
            callback_holder.append(callback)

        mock_switch.subscribe = capture_callback

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = []
        mock_device.get_switches.return_value = [mock_switch]

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        mock_client.publish.reset_mock()

        # Trigger state change
        state_callback = callback_holder[0]
        state_callback({"state": True})

        # Verify
        publish_calls = [call[0] for call in mock_client.publish.call_args_list]
        state_publishes = [call for call in publish_calls if call[0].endswith("/state")]

        assert len(state_publishes) == 1
        topic, payload = state_publishes[0]
        assert payload == "ON"


class TestCommandHandling:
    """Test MQTT command handling."""

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_light_brightness_command(self, mock_create_system, mock_mqtt_client):
        """Test handling brightness command for light."""
        mock_light = MagicMock()
        mock_light.name = "S1"  # Human-readable name
        mock_light.entity_id = "s1"  # Entity ID
        mock_light.switch_nr = 0  # 0-based index
        mock_light.get_state.return_value = {"state": False, "brightness": 0}
        mock_light.subscribe = Mock()
        mock_light.set = Mock()
        mock_light._default_easing = "ease_in_out_sine"

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        # Verify entities were created
        assert len(bridge._mqtt_entities) > 0

        # Simulate MQTT message
        msg = create_mock_mqtt_message(
            "homeassistant/scheiber/bloc9/7/s1/set", b'{"brightness": 150}'
        )

        bridge._on_mqtt_message(None, None, msg)

        # Verify command sent to light
        mock_light.set.assert_called_once_with(state=True, brightness=150, effect=None)

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_light_on_command(self, mock_create_system, mock_mqtt_client):
        """Test handling ON command for light."""
        mock_light = MagicMock()
        mock_light.name = "S1"  # Human-readable name
        mock_light.entity_id = "s1"  # Entity ID
        mock_light.switch_nr = 0  # 0-based index
        mock_light.get_state.return_value = {"state": False, "brightness": 0}
        mock_light.subscribe = Mock()
        mock_light.set_brightness = Mock()

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        msg = create_mock_mqtt_message(
            "homeassistant/scheiber/bloc9/7/s1/set", b'{"state": "ON"}'
        )

        bridge._on_mqtt_message(None, None, msg)

        mock_light.set_brightness.assert_called_once_with(255)

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_fade_command_with_effect(self, mock_create_system, mock_mqtt_client):
        """Test fade command with custom easing effect."""
        mock_light = MagicMock()
        mock_light.name = "S1"  # Human-readable name
        mock_light.entity_id = "s1"  # Entity ID
        mock_light.switch_nr = 0  # 0-based index
        mock_light.get_state.return_value = {"state": True, "brightness": 128}
        mock_light.subscribe = Mock()

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        # Simulate fade command with custom effect
        command_payload = json.dumps(
            {
                "state": "ON",
                "brightness": 200,
                "transition": 2.5,
                "effect": "ease_in_quad",
            }
        )

        # Find the message callback and invoke it
        on_message = mock_client.on_message
        msg = create_mock_mqtt_message(
            "homeassistant/scheiber/bloc9/7/s1/set", command_payload.encode()
        )
        on_message(mock_client, None, msg)

        # Verify fade_to was called with correct easing
        mock_light.fade_to.assert_called_once_with(
            200, duration=2.5, easing="ease_in_quad"
        )

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_fade_command_default_easing(self, mock_create_system, mock_mqtt_client):
        """Test fade command defaults to ease_in_out_sine when no effect specified."""
        mock_light = MagicMock()
        mock_light.name = "S1"  # Human-readable name
        mock_light.entity_id = "s1"  # Entity ID
        mock_light.switch_nr = 0  # 0-based index
        mock_light.get_state.return_value = {"state": True, "brightness": 128}
        mock_light.subscribe = Mock()
        mock_light._default_easing = "ease_in_out_sine"

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        # Simulate fade command without effect
        command_payload = json.dumps(
            {"state": "ON", "brightness": 200, "transition": 2.5}
        )

        # Find the message callback and invoke it
        on_message = mock_client.on_message
        msg = create_mock_mqtt_message(
            "homeassistant/scheiber/bloc9/7/s1/set", command_payload.encode()
        )
        on_message(mock_client, None, msg)

        # Verify fade_to was called with default easing
        mock_light.fade_to.assert_called_once_with(
            200, duration=2.5, easing="ease_in_out_sine"
        )

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_fade_command(self, mock_create_system, mock_mqtt_client):
        """Test handling fade transition command."""
        mock_light = MagicMock()
        mock_light.name = "S1"  # Human-readable name
        mock_light.entity_id = "s1"  # Entity ID
        mock_light.switch_nr = 0  # 0-based index
        mock_light.get_state.return_value = {"state": False, "brightness": 0}
        mock_light.subscribe = Mock()
        mock_light.fade_to = Mock()
        mock_light._default_easing = "ease_in_out_sine"

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        msg = create_mock_mqtt_message(
            "homeassistant/scheiber/bloc9/7/s1/set",
            b'{"brightness": 200, "transition": 2}',
        )

        bridge._on_mqtt_message(None, None, msg)

        mock_light.fade_to.assert_called_once_with(
            200, duration=2, easing="ease_in_out_sine"
        )

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_multiple_easing_effects(self, mock_create_system, mock_mqtt_client):
        """Test that different easing effects are properly passed to hardware layer."""
        mock_light = MagicMock()
        mock_light.name = "S1"  # Human-readable name
        mock_light.entity_id = "s1"  # Entity ID
        mock_light.switch_nr = 0  # 0-based index
        mock_light.get_state.return_value = {"state": True, "brightness": 128}
        mock_light.subscribe = Mock()

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        # Test various easing functions
        test_cases = [
            ("linear", 180, 1.0),
            ("ease_in_sine", 200, 2.0),
            ("ease_out_sine", 150, 1.5),
            ("ease_in_out_sine", 255, 3.0),
            ("ease_in_quad", 100, 0.5),
            ("ease_out_quad", 220, 2.5),
            ("ease_in_out_quad", 80, 1.2),
            ("ease_in_cubic", 190, 1.8),
            ("ease_out_cubic", 160, 2.2),
            ("ease_in_out_cubic", 240, 3.5),
            ("ease_in_quart", 120, 1.1),
            ("ease_out_quart", 210, 2.8),
            ("ease_in_out_quart", 170, 2.3),
        ]

        on_message = mock_client.on_message

        for easing, brightness, duration in test_cases:
            mock_light.fade_to.reset_mock()

            command_payload = json.dumps(
                {
                    "state": "ON",
                    "brightness": brightness,
                    "transition": duration,
                    "effect": easing,
                }
            )

            msg = create_mock_mqtt_message(
                "homeassistant/scheiber/bloc9/7/s1/set", command_payload.encode()
            )
            on_message(mock_client, None, msg)

            # Verify correct easing was passed to hardware
            mock_light.fade_to.assert_called_once_with(
                brightness, duration=duration, easing=easing
            )

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_light_flash_command(self, mock_create_system, mock_mqtt_client):
        """Test handling flash effect command."""
        mock_light = MagicMock()
        mock_light.name = "S1"  # Human-readable name
        mock_light.entity_id = "s1"  # Entity ID
        mock_light.switch_nr = 0  # 0-based index
        mock_light.get_state.return_value = {"state": False, "brightness": 0}
        mock_light.subscribe = Mock()
        mock_light.flash = Mock()

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        msg = create_mock_mqtt_message(
            "homeassistant/scheiber/bloc9/7/s1/set", b'{"flash": "short"}'
        )

        bridge._on_mqtt_message(None, None, msg)

        mock_light.flash.assert_called_once_with(count=3)

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_switch_on_command(self, mock_create_system, mock_mqtt_client):
        """Test handling ON command for switch."""
        mock_switch = MagicMock()
        mock_switch.name = "Switch 1"
        mock_switch.entity_id = "switch_1"
        mock_switch.switch_nr = 0
        mock_switch.get_state.return_value = False
        mock_switch.subscribe = Mock()
        mock_switch.set = Mock()

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = []
        mock_device.get_switches.return_value = [mock_switch]

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        msg = create_mock_mqtt_message("homeassistant/scheiber/bloc9/7/s1/set", b"ON")

        bridge._on_mqtt_message(None, None, msg)

        mock_switch.set.assert_called_once_with(True)

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_read_only_mode_ignores_commands(
        self, mock_create_system, mock_mqtt_client
    ):
        """Test read-only mode ignores all commands."""
        mock_light = MagicMock()
        mock_light.name = "S1"  # Human-readable name
        mock_light.entity_id = "s1"  # Entity ID
        mock_light.switch_nr = 0  # 0-based index
        mock_light.get_state.return_value = {"state": False, "brightness": 0}
        mock_light.subscribe = Mock()

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost", read_only=True)
        bridge.start()

        msg = create_mock_mqtt_message(
            "homeassistant/scheiber/bloc9/7/s1/set", b'{"brightness": 150}'
        )

        bridge._on_mqtt_message(None, None, msg)

        # Verify no command sent
        mock_light.set_brightness.assert_not_called()


class TestTopicPrefix:
    """Test custom MQTT topic prefix."""

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_custom_topic_prefix(self, mock_create_system, mock_mqtt_client):
        """Test using custom topic prefix."""
        mock_light = MagicMock()
        mock_light.name = "S1"  # Human-readable name
        mock_light.entity_id = "s1"  # Entity ID
        mock_light.switch_nr = 0  # 0-based index
        mock_light.get_state.return_value = {"state": False, "brightness": 0}
        mock_light.subscribe = Mock()

        mock_device = MagicMock()
        mock_device.__class__.__name__ = "Bloc9Device"
        mock_device.device_id = 7
        mock_device.get_lights.return_value = [mock_light]
        mock_device.get_switches.return_value = []

        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = [mock_device]
        mock_create_system.return_value = mock_system

        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(
            can_interface="can0", mqtt_host="localhost", mqtt_topic_prefix="boat"
        )
        bridge.start()

        # Find discovery config
        discovery_calls = [
            call
            for call in mock_client.publish.call_args_list
            if "/config" in str(call)
        ]

        config_topic = discovery_calls[0][0][0]
        config_payload = discovery_calls[0][0][1]
        config = json.loads(config_payload)

        # Verify custom prefix used (config topic uses entity_id)
        assert config_topic == "boat/light/s1/config"
        assert config["state_topic"] == "boat/scheiber/bloc9/7/s1/state"
        assert config["command_topic"] == "boat/scheiber/bloc9/7/s1/set"
        assert config["availability_topic"] == "boat/scheiber/bloc9/7/s1/availability"


class TestMQTTDiagnostics:
    """Diagnostics every module gives, and the gateway's relay status."""

    @patch("can_mqtt_bridge.bridge.mqtt.Client")
    @patch("can_mqtt_bridge.bridge.create_scheiber_system")
    def test_bloc9_and_gateway_diagnostics_are_published(
        self, mock_create_system, mock_mqtt_client
    ):
        from scheiber.bloc9 import Bloc9Device
        from scheiber.gateway import GatewayDevice

        devices = [
            Bloc9Device(device_id=4, can_bus=Mock()),
            GatewayDevice(device_id=0, can_bus=Mock()),
        ]
        mock_system = MagicMock()
        mock_system.get_all_devices.return_value = devices
        mock_create_system.return_value = mock_system
        mock_client = MagicMock()
        mock_mqtt_client.return_value = mock_client

        bridge = MQTTBridge(can_interface="can0", mqtt_host="localhost")
        bridge.start()

        topics = {call.args[0] for call in mock_client.publish.call_args_list}
        assert "homeassistant/sensor/scheiber_bloc9_4_supply_voltage/config" in topics
        assert (
            "homeassistant/sensor/scheiber_bloc9_4_configuration_signature/config"
            in topics
        )
        assert (
            "homeassistant/sensor/scheiber_gateway_0_configuration_signature/config"
            in topics
        )
        assert (
            "homeassistant/binary_sensor/scheiber_gateway_0_nmea2000_relay/config"
            in topics
        )
