"""
Tests for load sensing on Bloc9 outputs.

Bit 3 of an output's state byte is set while the Bloc9 senses load current on
it. All frames here are from Snowdrop's bus: the freshwater pressure pump on
S2 of Bloc9 6 (permanently on, PWM mode at level 0xFE) and an automatic bilge
pump on S2 of Bloc9 5.
"""

from unittest.mock import Mock

import can

from scheiber.bloc9 import Bloc9Device
from scheiber.output import Output


def _msg(arbitration_id: int, data: str) -> can.Message:
    return can.Message(
        arbitration_id=arbitration_id, data=bytes.fromhex(data), is_extended_id=True
    )


# Bloc9 6 (address byte 0xB0), S1 off, S2 = freshwater pump.
PUMP_IDLE = _msg(0x021606B0, "00000000FE001101")
PUMP_RUNNING = _msg(0x021606B0, "00000000FE001109")
PUMP_OFF = _msg(0x021606B0, "0000000000000000")
# The load bit for one 0.1 s frame on S1, which is off.
BLIP_ON_OFF_OUTPUT = _msg(0x021606B0, "00000008FE001101")
HEARTBEAT = _msg(0x000006B0, "0817011F2B")
# Bloc9 5 (address byte 0xA8), S2 = automatic bilge pump, plain on.
BILGE_RUNNING = _msg(0x021606A8, "0000010100000109")


def _make_device():
    device = Bloc9Device(
        device_id=6,
        can_bus=Mock(),
        switches_config={
            "s1": {"name": "Spare", "entity_id": "spare"},
            "s2": {"name": "Freshwater Pump", "entity_id": "pump_freshwater"},
        },
    )
    spare, pump = device.switches
    return device, spare, pump


class TestDecode:
    def test_load_bit_is_decoded_per_output(self):
        assert Output.decode_output_frame(PUMP_RUNNING, 1)["load"] is True
        assert Output.decode_output_frame(PUMP_RUNNING, 0)["load"] is False
        assert Output.decode_output_frame(PUMP_IDLE, 1)["load"] is False

    def test_load_bit_does_not_change_the_switch_state(self):
        assert Output.get_state_from_can_message(PUMP_RUNNING, 1) == (True, 0xFE)
        assert Output.get_state_from_can_message(BLIP_ON_OFF_OUTPUT, 0) == (False, 0)
        assert Output.get_state_from_can_message(BILGE_RUNNING, 1) == (True, 0)


class TestLoadTracking:
    def test_load_is_reported_at_once(self):
        device, _, pump = _make_device()
        seen = []
        pump.subscribe_load(seen.append)

        device.process_message(PUMP_IDLE)
        assert pump.has_load() is False

        device.process_message(PUMP_RUNNING)
        assert pump.has_load() is True
        assert seen == [True]

    def test_switch_state_is_not_notified_on_a_load_change(self):
        device, _, pump = _make_device()
        device.process_message(PUMP_IDLE)
        states = []
        pump.subscribe(states.append)

        device.process_message(PUMP_RUNNING)
        device.process_message(PUMP_IDLE)

        assert states == []
        assert pump.get_state() is True

    def test_load_is_released_only_after_the_bit_stayed_clear(self):
        _, _, pump = _make_device()
        seen = []
        pump.subscribe_load(seen.append)
        running = Output.decode_output_frame(PUMP_RUNNING, 1)
        idle = Output.decode_output_frame(PUMP_IDLE, 1)

        pump._note_load_sample(running, now=100.0)
        pump._note_load_sample(idle, now=110.0)
        pump.check_load_release(now=110.0 + Output.LOAD_RELEASE_SECONDS - 0.1)
        assert pump.has_load() is True

        pump.check_load_release(now=110.0 + Output.LOAD_RELEASE_SECONDS)
        assert pump.has_load() is False
        assert seen == [True, False]

    def test_a_chattering_load_bit_is_one_episode(self):
        _, _, pump = _make_device()
        seen = []
        pump.subscribe_load(seen.append)
        running = Output.decode_output_frame(PUMP_RUNNING, 1)
        idle = Output.decode_output_frame(PUMP_IDLE, 1)

        now = 100.0
        for _ in range(50):
            pump._note_load_sample(running, now=now)
            pump._note_load_sample(idle, now=now + 0.1)
            pump.check_load_release(now=now + 0.15)
            now += 0.2

        assert seen == [True]
        pump.check_load_release(now=now + Output.LOAD_RELEASE_SECONDS)
        assert seen == [True, False]

    def test_load_bit_on_an_output_that_is_off_is_ignored(self):
        device, spare, _ = _make_device()
        seen = []
        spare.subscribe_load(seen.append)

        device.process_message(BLIP_ON_OFF_OUTPUT)

        assert spare.has_load() is False
        assert seen == []

    def test_switching_the_output_off_releases_the_load_at_once(self):
        device, _, pump = _make_device()
        device.process_message(PUMP_RUNNING)

        device.process_message(PUMP_OFF)

        assert pump.has_load() is False

    def test_heartbeat_releases_the_load(self, monkeypatch):
        device, _, pump = _make_device()
        clock = [100.0]
        monkeypatch.setattr("scheiber.output.time.monotonic", lambda: clock[0])

        device.process_message(PUMP_RUNNING)
        clock[0] += 16.0
        device.process_message(PUMP_IDLE)
        clock[0] += 1.0
        device.process_message(HEARTBEAT)
        assert pump.has_load() is True

        clock[0] += 1.0
        device.process_message(HEARTBEAT)
        assert pump.has_load() is False

    def test_automatic_bilge_pump_run_on_a_plain_on_output(self):
        device = Bloc9Device(
            device_id=5,
            can_bus=Mock(),
            switches_config={
                "s2": {"name": "Automatic Bilge Pump Stbd", "entity_id": "bilge_stbd"}
            },
        )
        bilge = device.switches[0]

        device.process_message(BILGE_RUNNING)

        assert bilge.get_state() is True
        assert bilge.has_load() is True
