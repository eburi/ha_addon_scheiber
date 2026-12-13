"""Frame decoders of 7.6.0, tested against docs/protocol/captures/."""

import logging
from unittest.mock import MagicMock

import can

from scheiber.bloc9 import Bloc9Device
from scheiber.candump import parse_candump_line
from scheiber.diagnostics import ConfigurationSignature
from scheiber.frames import (
    FAMILY_BUTTON,
    FAMILY_ECHO,
    FAMILY_LAMP,
    classify_frame,
    decode_clock,
    decode_display_alarm,
    decode_echo_frame,
    decode_heartbeat,
    decode_lamp_frame,
    decode_supply_voltage,
)
from scheiber.tests.capture_files import CAPTURES_DIR, capture


def _family(msg):
    return msg.arbitration_id >> 16


def _wired_presses(frames):
    """(timestamp, button) of every wired press frame (bit 7 set)."""
    return [
        (msg.timestamp, msg.data[4] & 0x7F)
        for msg in frames
        if _family(msg) == FAMILY_BUTTON
        and len(msg.data) == 5
        and msg.data[0] == 0
        and msg.data[4] & 0x80
    ]


class TestCandump:
    def test_remote_frames_are_parsed_as_remote(self):
        msg = parse_candump_line("(1793802396.222760) can-b 096C2380#R")
        assert msg.is_remote_frame is True
        assert msg.arbitration_id == 0x096C2380
        assert bytes(msg.data) == b""

    def test_data_frames_keep_their_payload(self):
        msg = parse_candump_line("(1795016293.594047) can-b 04001A80#01544D9B81")
        assert msg.is_remote_frame is False
        assert msg.is_extended_id is True
        assert bytes(msg.data) == bytes.fromhex("01544D9B81")
        assert msg.timestamp == 1795016293.594047

    def test_every_capture_line_parses(self):
        for path in CAPTURES_DIR.glob("*.txt"):
            lines = [line for line in path.read_text().splitlines() if line.strip()]
            assert len(capture(path.name)) == len(lines), path.name

    def test_no_decoder_reads_a_remote_frame_as_data(self):
        remote = [
            msg
            for path in CAPTURES_DIR.glob("*.txt")
            for msg in capture(path.name)
            if msg.is_remote_frame
        ]
        assert remote, "the captures contain remote frames"
        for msg in remote:
            assert decode_heartbeat(msg) is None
            assert decode_lamp_frame(msg) is None
            assert decode_echo_frame(msg) is None
            assert decode_supply_voltage(msg) is None
            assert decode_clock(msg) is None


class TestLampFrames:
    def test_keypad_lamp_names_the_pressed_button(self):
        frames = capture("keypad-pump-toggle-load.txt")
        presses = _wired_presses(frames)
        lamps = [decode_lamp_frame(m) for m in frames if _family(m) == FAMILY_LAMP]
        assert len(lamps) == len(presses) == 4
        for (_, button), lamp in zip(presses, lamps):
            assert lamp["surface_id"] == "0x04001808"
            assert lamp["page"] == 0
            assert lamp["button"] == button == 10

    def test_keypad_lamp_follows_the_output_on_and_off(self):
        frames = capture("keypad-pump-toggle-load.txt")
        lamps = [decode_lamp_frame(m) for m in frames if _family(m) == FAMILY_LAMP]
        # The pump goes on, off, on, off.
        assert [lamp["lit"] for lamp in lamps] == [True, False, True, False]

    def test_lamp_comes_before_the_status_frame(self):
        frames = capture("keypad-pump-toggle-load.txt")
        for index, msg in enumerate(frames):
            if _family(msg) != FAMILY_LAMP:
                continue
            status = next(m for m in frames[index:] if _family(m) == 0x0216)
            assert 0 < status.timestamp - msg.timestamp < 0.1

    def test_learn_session_lamp_names_button_two(self):
        frames = capture("bloc9-learn-session.txt")
        presses = _wired_presses(frames)
        assert {button for _, button in presses} == {2}
        lamps = [decode_lamp_frame(m) for m in frames if _family(m) == FAMILY_LAMP]
        assert lamps
        assert {lamp["button"] for lamp in lamps} == {2}
        assert {lamp["surface_id"] for lamp in lamps} == {"0x04001808"}
        # The blink is mirrored on the lamp: lit and dark in turn.
        assert {lamp["lit"] for lamp in lamps} == {True, False}

    def test_display_lamps_from_an_airswitch_press(self):
        frames = capture("airswitch-press-echo-lamp.txt")
        lamps = [decode_lamp_frame(m) for m in frames if _family(m) == FAMILY_LAMP]
        assert {lamp["surface_id"] for lamp in lamps} == {"0x04001C00"}
        assert {(lamp["page"], lamp["button"]) for lamp in lamps} == {(1, 2)}


class TestEchoFrames:
    def test_airswitch_echo_names_the_contact(self):
        frames = capture("airswitch-press-echo-lamp.txt")
        for index, msg in enumerate(frames):
            echo = decode_echo_frame(msg)
            if echo is None:
                continue
            press = frames[index - 1]
            assert echo["source"] == "air_switch"
            assert echo["identity_hex"] == press.data[1:4].hex().upper()
            assert echo["button"] == press.data[4] & 0x7F
            assert echo["route_slug"] == "4"
            assert echo["module_key"] == "bloc9"

    def test_echo_only_when_the_press_switched_an_output_on(self):
        frames = capture("airswitch-press-echo-lamp.txt")
        presses = [
            index
            for index, msg in enumerate(frames)
            if _family(msg) == FAMILY_BUTTON and msg.data[4] & 0x80
        ]
        assert len(presses) == 8
        echoed = switched_on = 0
        for position, index in enumerate(presses):
            end = presses[position + 1] if position + 1 < len(presses) else len(frames)
            window = frames[index:end]
            has_echo = any(_family(m) == FAMILY_ECHO for m in window)
            turned_on = any(
                _family(m) in (0x0216, 0x0218, 0x021A) and m.data[2] & 0x01
                for m in window
            )
            echoed += has_echo
            switched_on += turned_on
            assert has_echo == turned_on
        # Contact 1 switches everything off: silent, and still bound.
        assert echoed == switched_on == 5

    def test_wired_echo(self):
        frames = capture("keypad-pump-toggle-load.txt")
        echoes = [decode_echo_frame(m) for m in frames if _family(m) == FAMILY_ECHO]
        assert len(echoes) == 2
        for echo in echoes:
            assert echo["source"] == "wired"
            assert echo["surface_hex"] == "04001808"
            assert echo["button"] == 10
            assert echo["route_slug"] == "6"


class TestHeartbeatSignature:
    def test_signature_changes_after_the_image_write(self, caplog):
        frames = capture("bloc9-config-read-write.txt")
        signature = ConfigurationSignature("bloc9", "10", "Bloc9 10")
        signatures = []
        with caplog.at_level(logging.WARNING):
            for msg in frames:
                if msg.arbitration_id == 0x000006D0 and signature.process_heartbeat(
                    msg
                ):
                    if not signatures or signatures[-1] != signature.value:
                        signatures.append(signature.value)
        assert len(signatures) == 2
        assert signatures[0][:2] == signatures[1][:2]  # same generation
        assert "reconfigured" in caplog.text

    def test_signature_changes_at_the_end_of_a_learn_session(self, caplog):
        signature = ConfigurationSignature("bloc9", "1", "Bloc9 1")
        with caplog.at_level(logging.WARNING):
            for msg in capture("bloc9-learn-session.txt"):
                if msg.arbitration_id == 0x00000688:
                    signature.process_heartbeat(msg)
        assert signature.value == "1701CB63"
        assert "from 0114AB to 01CB63" in caplog.text

    def test_steady_heartbeat_logs_nothing(self, caplog):
        signature = ConfigurationSignature("gateway", "0", "Gateway 0")
        with caplog.at_level(logging.WARNING):
            for msg in capture("gateway-service-poll-stops-relay.txt"):
                if msg.arbitration_id == 0x00002380:
                    signature.process_heartbeat(msg)
        assert signature.value == "120128FC"
        assert caplog.text == ""


class TestOtherFrames:
    def test_supply_voltage(self):
        # No Bloc 9 0204 frame is in the captures; 00F5 = 24.5 V is the
        # reading the research notes give.
        msg = can.Message(arbitration_id=0x02040688, data=bytes.fromhex("00F5"))
        assert decode_supply_voltage(msg) == 24.5

    def test_bloc9_reports_its_supply_voltage(self):
        device = Bloc9Device(device_id=1, can_bus=MagicMock())
        device.process_message(
            can.Message(arbitration_id=0x02040688, data=bytes.fromhex("00F7"))
        )
        assert device.supply_voltage.get_value() == 24.7
        assert device.supply_voltage.entity_id == "scheiber_bloc9_1_supply_voltage"

    def test_display_alarms(self):
        alarms = [decode_display_alarm(m) for m in capture("display-alarm-0012.txt")]
        assert len(alarms) == 10
        assert [a["raised"] for a in alarms] == [True, False] * 5
        assert {a["code"] for a in alarms} == {0x000C, 0x000D, 0x2001}

    def test_clock(self):
        clock = next(
            decode_clock(m)
            for m in capture("can-sd-bridge-swap.txt")
            if m.arbitration_id == 0x00080000 and not m.is_remote_frame
        )
        assert (clock["year"], clock["month"], clock["day"]) == (2026, 12, 7)

    def test_every_identifier_in_the_captures_is_classified(self):
        for path in CAPTURES_DIR.glob("*.txt"):
            for msg in capture(path.name):
                assert classify_frame(msg.arbitration_id) is not None, (
                    path.name,
                    f"0x{msg.arbitration_id:08X}",
                )

    def test_module_types_are_named(self):
        assert classify_frame(0x00001788)["module_key"] == "can_sd_interface"
        assert classify_frame(0x00001808)["module_key"] == "keypad"
        assert classify_frame(0x00121C00)["module_key"] == "display"
        assert classify_frame(0x0E602380)["module_key"] == "gateway"
        assert classify_frame(0x08021788)["family_name"] == "can_sd_command"
