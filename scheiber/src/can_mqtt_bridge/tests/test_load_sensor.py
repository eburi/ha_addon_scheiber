"""
Tests for the per-output load binary sensor.
"""

import json
from unittest.mock import Mock

import can
from can_mqtt_bridge.load_sensor import MQTTLoadSensor

from scheiber.bloc9 import Bloc9Device

# Snowdrop's freshwater pump, S2 of Bloc9 6: idle and running.
PUMP_IDLE = can.Message(
    arbitration_id=0x021606B0,
    data=bytes.fromhex("00000000FE001101"),
    is_extended_id=True,
)
PUMP_RUNNING = can.Message(
    arbitration_id=0x021606B0,
    data=bytes.fromhex("00000000FE001109"),
    is_extended_id=True,
)


def _make_sensor(**kwargs):
    device = Bloc9Device(
        device_id=6,
        can_bus=Mock(),
        switches_config={
            "s2": {"name": "Freshwater Pump", "entity_id": "pump_freshwater"}
        },
    )
    client = Mock()
    sensor = MQTTLoadSensor(
        hardware_outputs=[device.switches[0]],
        device_type="bloc9",
        device_id=6,
        mqtt_client=client,
        mqtt_topic_prefix="ha",
        **kwargs,
    )
    return device, client, sensor


def _published(client, topic):
    return [c.args[1] for c in client.publish.call_args_list if c.args[0] == topic]


class TestMQTTLoadSensor:
    def test_discovery(self):
        _, client, sensor = _make_sensor()

        sensor.publish_discovery()

        config = json.loads(
            _published(client, "ha/binary_sensor/pump_freshwater_load/config")[0]
        )
        assert config["name"] == "Pump Freshwater Load"
        assert config["unique_id"] == "scheiber_bloc9_6_s2_load"
        assert config["state_topic"] == "ha/scheiber/bloc9/6/s2/load/state"
        assert config["device_class"] == "running"
        assert config["enabled_by_default"] is True

    def test_light_load_sensor_is_not_enabled_by_default(self):
        _, client, sensor = _make_sensor(device_class="power", enabled_by_default=False)

        sensor.publish_discovery()

        config = json.loads(
            _published(client, "ha/binary_sensor/pump_freshwater_load/config")[0]
        )
        assert config["device_class"] == "power"
        assert config["enabled_by_default"] is False

    def test_publishes_load_changes(self):
        device, client, sensor = _make_sensor()
        topic = "ha/scheiber/bloc9/6/s2/load/state"

        sensor.publish_state()
        device.process_message(PUMP_IDLE)
        device.process_message(PUMP_RUNNING)

        assert _published(client, topic) == ["OFF", "ON"]

    def test_logical_entity_is_on_while_any_output_has_load(self):
        first, second = Mock(), Mock()
        first.switch_nr = 0
        first.entity_id = "deck"
        first.has_load.return_value = False
        second.has_load.return_value = True
        client = Mock()
        sensor = MQTTLoadSensor(
            hardware_outputs=[first, second],
            device_type="bloc9",
            device_id=3,
            mqtt_client=client,
        )

        sensor.publish_state()

        assert _published(client, sensor.state_topic) == ["ON"]
