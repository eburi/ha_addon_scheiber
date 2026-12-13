"""
Tests for the diagnostic sensors and the gateway's relay status.
"""

import json
from unittest.mock import Mock

import can
from can_mqtt_bridge.diagnostic_sensor import MQTTBinaryStatus, MQTTDiagnosticSensor

from scheiber.bloc9 import Bloc9Device
from scheiber.gateway import GatewayDevice


def _published(client, topic):
    return [c.args[1] for c in client.publish.call_args_list if c.args[0] == topic]


def test_supply_voltage_sensor_discovery_and_state():
    device = Bloc9Device(device_id=1, can_bus=Mock())
    client = Mock()
    sensor = MQTTDiagnosticSensor(device.supply_voltage, client, "ha")
    sensor.publish_discovery()

    config = json.loads(
        _published(client, "ha/sensor/scheiber_bloc9_1_supply_voltage/config")[0]
    )
    assert config["entity_category"] == "diagnostic"
    assert config["device_class"] == "voltage"
    assert config["unit_of_measurement"] == "V"
    assert config["state_class"] == "measurement"
    assert config["default_entity_id"] == "sensor.scheiber_bloc9_1_supply_voltage"

    device.process_message(
        can.Message(arbitration_id=0x02040688, data=bytes.fromhex("00F5"))
    )
    assert _published(client, sensor.state_topic) == ["24.5"]


def test_configuration_signature_sensor_is_text():
    device = Bloc9Device(device_id=1, can_bus=Mock())
    client = Mock()
    sensor = MQTTDiagnosticSensor(device.configuration_signature, client, "ha")
    sensor.publish_discovery()
    config = json.loads(client.publish.call_args_list[0].args[1])
    assert "state_class" not in config
    assert "unit_of_measurement" not in config

    device.process_message(
        can.Message(arbitration_id=0x00000688, data=bytes.fromhex("08170114AB"))
    )
    assert _published(client, sensor.state_topic) == ["170114AB"]


def test_relay_status_publishes_on_off_and_goes_unavailable():
    clock = {"now": 0.0}
    gateway = GatewayDevice(device_id=0, can_bus=Mock(), clock=lambda: clock["now"])
    client = Mock()
    status = MQTTBinaryStatus(gateway.relay, client, "ha")
    status.publish_discovery()
    config = json.loads(
        _published(client, "ha/binary_sensor/scheiber_gateway_0_nmea2000_relay/config")[
            0
        ]
    )
    assert config["device_class"] == "running"
    assert config["name"] == "Gateway 0 NMEA 2000 relay"

    gateway.process_message(
        can.Message(arbitration_id=0x0E602380, data=bytes.fromhex("000A020105FFFFFF"))
    )
    assert _published(client, status.state_topic) == ["ON"]

    for second in range(1, 7):
        clock["now"] = float(second)
        gateway.process_message(
            can.Message(arbitration_id=0x00002380, data=bytes.fromhex("08120128FC"))
        )
    assert _published(client, status.state_topic) == ["ON", "OFF"]

    gateway.check_timeouts(60.0)
    assert _published(client, status.availability_topic)[-1] == "offline"
