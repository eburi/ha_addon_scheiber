"""The start-up state poll of 7.7.0 and what may never be sent."""

import ast
from pathlib import Path
from unittest.mock import MagicMock

import can
import pytest

from scheiber.bloc7 import Bloc7Device
from scheiber.bloc9 import Bloc9Device
from scheiber.can_bus import ScheiberCanBus
from scheiber.frames import MODULE_TYPES
from scheiber.gateway import GatewayDevice
from scheiber.send_policy import (
    POLLABLE_PAIRS,
    NeverSentError,
    NotPollableError,
    build_poll_identifier,
    check_pollable,
)
from scheiber.source_selector import SourceSelectorDevice
from scheiber.state_poll import FRAME_SPACING_SECONDS, StatePoller
from scheiber.system import ScheiberSystem
from scheiber.tests.capture_files import capture

SRC_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = SRC_ROOT.parents[1]

#: The lists of the brief and of docs/protocol/scheiber-bus.md, section 7.
EXPECTED_POLLABLE = {
    (0x06, 0x0216),
    (0x06, 0x0218),
    (0x06, 0x021A),
    (0x06, 0x0204),
    (0x0B, 0x0204),
    (0x0B, 0x0206),
    (0x0B, 0x0214),
    (0x0B, 0x0216),
    (0x0B, 0x0240),
    (0x0B, 0x0244),
}


def _bus(read_only=False):
    bus = ScheiberCanBus("can9", read_only=read_only)
    # Kept apart: stop() drops bus.bus.
    bus.bus = bus.raw = MagicMock()
    return bus


def _sent(bus):
    return [call.args[0] for call in bus.raw.send.call_args_list]


class TestAllowlist:
    def test_allowlist_is_exactly_the_measured_polls(self):
        assert POLLABLE_PAIRS == EXPECTED_POLLABLE

    def test_only_allowlisted_pairs_pass_for_every_family(self):
        module_types = set(MODULE_TYPES) | {0x00, 0xFF}
        for module_type in module_types:
            for family in range(0x10000):
                arbitration_id = (family << 16) | (module_type << 8) | 0x80
                allowed = (module_type, family) in EXPECTED_POLLABLE
                if allowed:
                    assert check_pollable(arbitration_id) == arbitration_id
                else:
                    with pytest.raises(NotPollableError):
                        check_pollable(arbitration_id)

    def test_096C_cannot_be_built_for_any_module_or_address(self):
        for module_type in range(0x100):
            for low_byte in range(0x100):
                with pytest.raises(NotPollableError):
                    check_pollable(0x096C0000 | (module_type << 8) | low_byte)
            for bus_id in range(16):
                with pytest.raises(NotPollableError):
                    build_poll_identifier(module_type, 0x096C, bus_id)

    def test_identifier_without_a_module_address_is_refused(self):
        with pytest.raises(NotPollableError):
            check_pollable(0x02160650)  # marker bit clear

    def test_beyond_29_bits_is_refused(self):
        with pytest.raises(NotPollableError):
            check_pollable(0x2_0216_0688)


class TestSendRemoteFrame:
    def test_sends_a_remote_frame_without_data(self):
        bus = _bus()
        assert bus.send_remote_frame(0x021606D0) is True
        [msg] = _sent(bus)
        assert msg.is_remote_frame is True
        assert msg.is_extended_id is True
        assert msg.arbitration_id == 0x021606D0
        assert msg.dlc == 0
        assert bytes(msg.data) == b""

    def test_refused_in_read_only_mode(self):
        bus = _bus(read_only=True)
        assert bus.send_remote_frame(0x021606D0) is False
        bus.bus.send.assert_not_called()

    def test_096C_is_never_sent(self):
        for read_only in (False, True):
            bus = _bus(read_only=read_only)
            with pytest.raises(NotPollableError):
                bus.send_remote_frame(0x096C2380)
            bus.bus.send.assert_not_called()

    def test_identifiers_off_the_list_are_never_sent(self):
        bus = _bus()
        for arbitration_id in (0x000E06D0, 0x04100688, 0x00080000, 0x02360688):
            with pytest.raises(NotPollableError):
                bus.send_remote_frame(arbitration_id)
        bus.bus.send.assert_not_called()

    @pytest.mark.parametrize(
        "arbitration_id",
        [
            0x096C2380,  # gateway service poll
            0x000C0688,  # learn session open
            0x000A06C0,  # learn session
            0x040A0688,  # learn step / store
            0x04100688,  # learn poll
            0x02420B88,  # source selection
            0x08021788,  # CAN/CAN-SD command
        ],
    )
    def test_never_sent_families_are_refused_as_data(self, arbitration_id):
        bus = _bus()
        with pytest.raises(NeverSentError):
            bus.send_message(arbitration_id, b"\x00")
        bus.bus.send.assert_not_called()

    @staticmethod
    def _source_files():
        return [
            path
            for root in (SRC_ROOT, REPO_ROOT / "custom_components")
            for path in root.rglob("*.py")
            if ".venv" not in path.parts and "tests" not in path.parts
        ]

    def test_no_other_code_builds_a_remote_frame(self):
        # Only the bus wrapper builds a remote frame to send; the candump
        # reader builds them from log lines and never sends. Looks for the
        # keyword, an assignment to the attribute and the RTR flag of raw
        # sockets.
        allowed = {
            SRC_ROOT / "scheiber" / "can_bus.py",
            SRC_ROOT / "scheiber" / "candump.py",
            REPO_ROOT / "custom_components" / "scheiber" / "core" / "can_bus.py",
            REPO_ROOT / "custom_components" / "scheiber" / "core" / "candump.py",
        }
        offenders = []
        for path in self._source_files():
            source = path.read_text()
            tree = ast.parse(source, filename=str(path))
            for node in ast.walk(tree):
                builds = (
                    isinstance(node, ast.keyword) and node.arg == "is_remote_frame"
                ) or (
                    isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign))
                    and any(
                        isinstance(target, ast.Attribute)
                        and target.attr == "is_remote_frame"
                        for target in (
                            node.targets
                            if isinstance(node, ast.Assign)
                            else [node.target]
                        )
                    )
                )
                if builds and path not in allowed:
                    offenders.append(f"{path}:{node.value.lineno}")
            if "CAN_RTR_FLAG" in source and "send" in source.replace("sendall", ""):
                # can_record_raw.py only reads the flag of received frames.
                if path.name != "can_record_raw.py":
                    offenders.append(f"{path}: raw RTR flag")
        assert offenders == []

    def test_only_the_bus_wrapper_sends(self):
        # Any ``<x>.send(...)`` call in the add-on and the integration: only
        # ScheiberCanBus may make one (MQTT goes through publish()).
        senders = set()
        for path in self._source_files():
            tree = ast.parse(path.read_text(), filename=str(path))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"send", "send_periodic", "sendto"}
                ):
                    senders.add(path.relative_to(REPO_ROOT).as_posix())
        assert senders == {
            "scheiber/src/scheiber/can_bus.py",
            "custom_components/scheiber/core/can_bus.py",
        }


def _devices():
    return [
        Bloc9Device(device_id=10, can_bus=MagicMock()),
        SourceSelectorDevice(device_id=1, can_bus=MagicMock(), config={}),
        GatewayDevice(device_id=0, can_bus=MagicMock()),
        Bloc7Device(device_id=0, can_bus=MagicMock(), config={}),
    ]


class TestStatePoller:
    def _poller(self, read_only=False):
        bus = _bus(read_only=read_only)
        sleeps = []
        poller = StatePoller(bus, sleep=sleeps.append)
        return bus, poller, sleeps

    def test_polls_each_bloc9_and_selector_once_spaced(self):
        bus, poller, sleeps = self._poller()
        poller.start = lambda devices: [poller.request(d, "test") for d in devices]
        poller.start(_devices())
        assert poller.run_pending() == 10
        assert [msg.arbitration_id for msg in _sent(bus)] == [
            0x021606D0,
            0x021806D0,
            0x021A06D0,
            0x020406D0,
            0x02040B88,
            0x02060B88,
            0x02140B88,
            0x02160B88,
            0x02400B88,
            0x02440B88,
        ]
        assert all(msg.is_remote_frame for msg in _sent(bus))
        assert sleeps == [FRAME_SPACING_SECONDS] * 10
        assert FRAME_SPACING_SECONDS == 0.05

    def test_gateway_and_bloc7_are_never_polled(self):
        bus, poller, _ = self._poller()
        poller.request(GatewayDevice(device_id=0, can_bus=MagicMock()), "test")
        poller.request(Bloc7Device(device_id=0, can_bus=MagicMock(), config={}), "test")
        assert poller.run_pending() == 0
        bus.bus.send.assert_not_called()

    def test_read_only_polls_nothing(self):
        bus, poller, _ = self._poller(read_only=True)
        poller.start(_devices())
        poller.request(_devices()[0], "test")
        assert poller.run_pending() == 0
        bus.bus.send.assert_not_called()

    def test_a_waiting_poll_is_not_queued_twice(self):
        bus, poller, _ = self._poller()
        device = _devices()[0]
        poller.request(device, "first")
        poller.request(device, "second")
        assert poller.run_pending() == 4

    def test_thread_sends_and_stops(self):
        bus = _bus()
        poller = StatePoller(bus, spacing=0.0)
        poller.start(_devices())
        for _ in range(200):
            if bus.bus.send.call_count == 10:
                break
            poller._stop.wait(0.01)
        thread = poller._thread
        poller.stop()
        assert bus.bus.send.call_count == 10
        assert thread is not None and not thread.is_alive()


class TestSystemPoll:
    def _system(self, read_only=False, poll=True):
        bus = _bus(read_only=read_only)
        bus.start_listening = MagicMock()
        device = Bloc9Device(
            device_id=10,
            can_bus=bus,
            switches_config={"s2": {"name": "Spare", "entity_id": "spare"}},
            initial_state={"spare": {"state": False}},
        )
        system = ScheiberSystem(can_bus=bus, devices=[device], poll_state_on_start=poll)
        return bus, device, system

    def _wait_for(self, bus, count):
        import time

        for _ in range(200):
            if bus.raw.send.call_count >= count:
                return
            time.sleep(0.01)

    def test_poll_after_start_and_answers_correct_persisted_state(self):
        bus, device, system = self._system()
        spare = device.get_switches()[0]
        assert spare.get_state() is False  # persisted state, loaded first
        system.start()
        self._wait_for(bus, 4)
        system.stop()
        assert [m.arbitration_id for m in _sent(bus)][:3] == [
            0x021606D0,
            0x021806D0,
            0x021A06D0,
        ]
        # The module answers as in bloc9-config-read-write.txt; the answers
        # take the normal decode path.
        frames = capture("bloc9-config-read-write.txt")
        start = next(i for i, m in enumerate(frames) if m.is_remote_frame)
        for msg in frames[start : start + 6]:
            system._on_can_message(msg)
        assert spare.get_state() is True

    def test_read_only_never_polls(self):
        bus, device, system = self._system(read_only=True)
        system.start()
        system.stop()
        bus.raw.send.assert_not_called()

    def test_option_off_never_polls(self):
        bus, device, system = self._system(poll=False)
        system.start()
        system.stop()
        bus.raw.send.assert_not_called()

    def test_output_back_from_stale_is_polled_again(self):
        bus, device, system = self._system()
        system.start()
        self._wait_for(bus, 4)
        spare = device.get_switches()[0]
        phantom = can.Message(
            arbitration_id=0x021606D0, data=bytes.fromhex("0000000040001000")
        )
        for t in (0.0, 1.0, 2.0):
            spare._note_stale_sample(
                spare.decode_output_frame(phantom, spare.switch_nr), now=t
            )
        assert spare.is_stale()
        spare._stale_last_seen = -1000.0
        heartbeat = can.Message(
            arbitration_id=0x000006D0, data=bytes.fromhex("081100E0AE")
        )
        system._on_can_message(heartbeat)
        assert not spare.is_stale()
        self._wait_for(bus, 8)
        system.stop()
        assert bus.raw.send.call_count == 8
