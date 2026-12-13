"""Reading a Bloc 9's configuration (7.8.0), against bloc9-config-read-write.txt."""

import ast
from pathlib import Path
from unittest.mock import MagicMock

import can
import pytest

from scheiber.bloc9_image import (
    IMAGE_LENGTH,
    ImageError,
    decode_function_table,
    decode_image,
    strip_read_response,
)
from scheiber.can_bus import ScheiberCanBus
from scheiber.config_reader import Bloc9ConfigurationReader, ConfigurationReadError
from scheiber.isotp import IsoTpError, IsoTpReassembler
from scheiber.send_policy import (
    ISOTP_READER_FLOW_CONTROL,
    NeverSentError,
    NotReadableError,
    check_isotp_frame,
)
from scheiber.tests.capture_files import capture

SRC_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = SRC_ROOT.parents[1]
CAPTURE = "bloc9-config-read-write.txt"
MODULE = 0x06D0  # Bloc 9, address 10


def _frames():
    return [m for m in capture(CAPTURE) if not m.is_remote_frame]


def _transfers(arbitration_id):
    """Reassembled payloads sent on one identifier, in order."""
    payloads, reassembler = [], None
    for msg in _frames():
        if msg.arbitration_id != arbitration_id:
            continue
        data = bytes(msg.data)
        if data[0] >> 4 in (0, 1):
            reassembler = IsoTpReassembler()
        if reassembler is None or data[0] >> 4 == 3:
            continue
        payload = reassembler.feed(data)
        if payload is not None:
            payloads.append(payload)
            reassembler = None
    return payloads


def _reads():
    """Answers to reads (62); the write's acknowledgement (6E) is left out."""
    return [p for p in _transfers(0x00041C00) if p[0] == 0x62]


def _image_before_and_after():
    reads = _reads()
    write = next(p for p in _transfers(0x00040000 | MODULE) if p[0] == 0x2E)
    return strip_read_response(reads[0], 0x0000), write[8:]


class TestIsoTp:
    def test_whole_image_read_reassembles(self):
        reads = _reads()
        assert [len(p) for p in reads] == [1198, 35]
        assert bytes.fromhex("6E000000") in _transfers(0x00041C00)
        assert reads[0][:4] == bytes.fromhex("62000000")
        assert reads[1][:4] == bytes.fromhex("62000800")

    def test_request_reassembles_to_the_read_service(self):
        requests = _transfers(0x00040000 | MODULE)
        assert requests[0] == bytes.fromhex("2200000000041C00")
        assert requests[-1] == bytes.fromhex("2200080000041C00")

    def test_flow_control_after_first_frame_and_every_five(self):
        reassembler = IsoTpReassembler()
        due = 0
        for msg in _frames():
            if msg.arbitration_id != 0x00041C00:
                continue
            reassembler.feed(bytes(msg.data))
            due += reassembler.needs_flow_control
            if reassembler.complete:
                break
        # The tool sent 35 flow controls in the first read, all 30 05 14.
        assert due == 35
        assert {bytes(m.data) for m in _frames() if m.arbitration_id == 0x00061C00} == {
            ISOTP_READER_FLOW_CONTROL
        }

    def test_out_of_sequence_is_an_error(self):
        reassembler = IsoTpReassembler()
        reassembler.feed(bytes.fromhex("14AE620000000A00"))
        with pytest.raises(IsoTpError):
            reassembler.feed(bytes.fromhex("2200000000000000"))


class TestImage:
    def test_function_code_written_by_the_tool(self):
        before, after = _image_before_and_after()
        assert len(before) == len(after) == IMAGE_LENGTH
        assert decode_image(before)["outputs"][4]["function_code"] is None
        assert decode_image(after)["outputs"][4]["function_code"] == "4003"
        assert [i for i in range(IMAGE_LENGTH) if before[i] != after[i]] == [
            1174,
            1175,
        ]

    def test_read_after_the_write_is_the_written_image(self):
        _, after = _image_before_and_after()
        table = strip_read_response(_reads()[1], 0x0008)
        assert table == after[1163:]
        assert decode_function_table(table) == [
            o["function_code"] for o in decode_image(after)["outputs"]
        ]

    def test_outputs_and_bindings(self):
        decoded = decode_image(_image_before_and_after()[1])
        outputs = decoded["outputs"]
        assert [o["kind_hex"] for o in outputs] == ["01", "10", "00", "01", "03", "03"]
        assert [o["on_after_start"] for o in outputs] == [
            False,
            True,
            False,
            False,
            False,
            False,
        ]
        bindings = decoded["bindings"]
        assert len(bindings) == 5
        air = [b for b in bindings if b["surface_kind"] == "air_switch"]
        assert [
            (b["surface_identity"], b["button"], b["verb"], b["output"]) for b in air
        ] == [("54451F", 0x81, "toggle", "s1")]
        assert air[0]["acts_on"] == "release"
        display = [b for b in bindings if b["surface_kind"] == "display"]
        assert [
            (b["button"], b["verb"], b["output"], b["acts_on"]) for b in display
        ] == [(8, "toggle", "s2", "press")]
        assert {b["surface_kind"] for b in bindings} == {
            "air_switch",
            "display",
            "keypad",
            "wired_panel",
        }

    def test_wrong_length_or_header_is_refused(self):
        with pytest.raises(ImageError):
            decode_image(bytes(100))
        with pytest.raises(ImageError):
            strip_read_response(bytes.fromhex("7F2231"), 0x0000)


class TestNoWrite:
    def test_only_the_four_reader_frames_pass(self):
        check_isotp_frame(0x000406D0, bytes.fromhex("1008220000000004"))
        check_isotp_frame(0x000406D0, bytes.fromhex("1008220008000004"))
        check_isotp_frame(0x000406D0, bytes.fromhex("211C00"))
        check_isotp_frame(0x00061C00, bytes.fromhex("300514"))

    @pytest.mark.parametrize(
        "arbitration_id,data",
        [
            # The tool's write from the capture, first frame and a CF.
            (0x000406D0, "14B22E0000000004"),
            (0x000406D0, "211C000A00000000"),
            (0x000406D0, "102E2E0000000004"),
            (0x000406D0, "072E000000041C00"),
            # Reads of other identifiers or with another service.
            (0x000406D0, "1008220001000004"),
            (0x000406D0, "1008310000000004"),
            (0x000406D0, "0622000000041C"),
            # Flow control of the module, or another block size.
            (0x000606D0, "300214"),
            (0x00061C00, "300214"),
            # Another module type or requester.
            (0x00040B88, "1008220000000004"),
            (0x00040580, "1008220000000004"),
            (0x00041C00, "1008220000000004"),
        ],
    )
    def test_anything_else_is_refused(self, arbitration_id, data):
        with pytest.raises(NotReadableError):
            check_isotp_frame(arbitration_id, bytes.fromhex(data))
        bus = ScheiberCanBus("can9")
        bus.bus = MagicMock()
        with pytest.raises(NotReadableError):
            bus.send_isotp_frame(arbitration_id, bytes.fromhex(data))
        bus.bus.send.assert_not_called()

    def test_isotp_cannot_go_through_send_message(self):
        bus = ScheiberCanBus("can9")
        bus.bus = MagicMock()
        for arbitration_id in (0x000406D0, 0x00061C00):
            with pytest.raises(NeverSentError):
                bus.send_message(arbitration_id, bytes.fromhex("1008220000000004"))
        bus.bus.send.assert_not_called()

    def test_read_only_sends_nothing(self):
        bus = ScheiberCanBus("can9", read_only=True)
        bus.bus = MagicMock()
        assert (
            bus.send_isotp_frame(0x000406D0, bytes.fromhex("1008220000000004")) is False
        )
        bus.bus.send.assert_not_called()
        with pytest.raises(ConfigurationReadError):
            Bloc9ConfigurationReader(bus).read(10)
        bus.bus.send.assert_not_called()

    def test_reader_refuses_other_identifiers(self):
        with pytest.raises(NotReadableError):
            Bloc9ConfigurationReader(MagicMock(read_only=False)).read(10, identifier=1)

    def test_no_code_names_the_write_service(self):
        # Neither 0x2E nor a "2E..." hex string appears in the device layer,
        # the setup UI or the integration's copy: no function builds a write.
        roots = [
            SRC_ROOT / "scheiber",
            SRC_ROOT / "scheiber_web",
            REPO_ROOT / "custom_components" / "scheiber",
        ]
        hexdigits = set("0123456789ABCDEF")
        for root in roots:
            for path in root.rglob("*.py"):
                if "tests" in path.parts:
                    continue
                tree = ast.parse(path.read_text())
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Constant):
                        continue
                    value = node.value
                    if isinstance(value, int) and not isinstance(value, bool):
                        assert value != 0x2E, f"{path}:{node.lineno} uses 0x2E"
                    if isinstance(value, bytes):
                        assert value[:1] != bytes([0x2E]), f"{path}:{node.lineno}"
                    if isinstance(value, str):
                        text = value.upper()
                        spells = text.startswith("2E") and set(text) <= hexdigits
                        assert not spells, f"{path}:{node.lineno} spells a write"


class ReplayBus:
    """Answers the reader as the module did in the capture."""

    read_only = False

    def __init__(self, identifier=0x0000, corrupt=False, intruder=False):
        frames = _frames()
        first = next(
            i
            for i, m in enumerate(frames)
            if m.arbitration_id == 0x00040000 | MODULE
            and bytes(m.data)[2:5] == bytes([0x22, identifier >> 8, identifier & 0xFF])
        )
        self.module_flow_control = next(
            m for m in frames[first:] if m.arbitration_id == 0x00060000 | MODULE
        )
        answer, self.expected = [], []
        for msg in frames[first:]:
            if msg.arbitration_id in (0x00040000 | MODULE, 0x00061C00):
                self.expected.append((msg.arbitration_id, bytes(msg.data)))
            if msg.arbitration_id == 0x00041C00:
                answer.append(msg)
                if len(answer) > 1 and bytes(msg.data)[0] >> 4 != 2:
                    answer.pop()
                    break
        reassembler = IsoTpReassembler()
        self.answer = []
        for msg in answer:
            self.answer.append(msg)
            if reassembler.feed(bytes(msg.data)) is not None:
                break
        flow_controls = sum(
            1 for _, data in self.expected if data == ISOTP_READER_FLOW_CONTROL
        )
        self.expected = self.expected[: 2 + flow_controls]
        if corrupt:
            self.answer[3] = can.Message(
                arbitration_id=0x00041C00, data=bytes.fromhex("2900000000000000")
            )
        self.intruder = intruder
        self.sent = []
        self.callbacks = []

    def subscribe_to_messages(self, callback):
        self.callbacks.append(callback)

    def unsubscribe_from_messages(self, callback):
        self.callbacks.remove(callback)

    def _deliver(self, msg):
        for callback in list(self.callbacks):
            callback(msg)

    def send_isotp_frame(self, arbitration_id, data):
        check_isotp_frame(arbitration_id, data)
        self.sent.append((arbitration_id, bytes(data)))
        data = bytes(data)
        if data[0] == 0x10:
            self._deliver(self.module_flow_control)
        elif data[0] == 0x21:
            self._deliver(self.answer.pop(0))
            if self.intruder:
                self._deliver(
                    can.Message(
                        arbitration_id=0x00040688,
                        data=bytes.fromhex("1008220000000004"),
                    )
                )
        else:
            for _ in range(5):
                if self.answer:
                    self._deliver(self.answer.pop(0))
        return True


def _reader(bus):
    reader = Bloc9ConfigurationReader(bus)
    reader.QUIET_SECONDS = 0.01
    return reader


class TestReader:
    def test_reads_the_image_with_exactly_the_tools_frames(self):
        bus = ReplayBus()
        image = _reader(bus).read(10)
        assert len(image) == IMAGE_LENGTH
        assert bus.sent == bus.expected
        assert len(bus.sent) == 2 + 35
        assert decode_image(image)["outputs"][4]["function_code"] is None

    def test_reads_the_function_table(self):
        bus = ReplayBus(identifier=0x0008)
        table = _reader(bus).read(10, identifier=0x0008)
        assert decode_function_table(table)[4] == "4003"
        assert bus.sent == bus.expected

    def test_bad_sequence_aborts(self):
        with pytest.raises(ConfigurationReadError):
            _reader(ReplayBus(corrupt=True)).read(10)

    def test_another_transfer_aborts(self):
        bus = ReplayBus(intruder=True)
        with pytest.raises(ConfigurationReadError, match="another transfer"):
            _reader(bus).read(10)
        # The flow control for the first frame went out before the intruder
        # was read; nothing after it.
        assert [data for _, data in bus.sent] == [
            bytes.fromhex("1008220000000004"),
            bytes.fromhex("211C00"),
            ISOTP_READER_FLOW_CONTROL,
        ]

    def test_traffic_before_the_read_refuses_it(self):
        bus = ReplayBus()
        reader = _reader(bus)
        reader.QUIET_SECONDS = 0.5
        real_subscribe = bus.subscribe_to_messages

        def subscribe(callback):
            real_subscribe(callback)
            callback(can.Message(arbitration_id=0x00041C00, data=bytes.fromhex("2100")))

        bus.subscribe_to_messages = subscribe
        with pytest.raises(ConfigurationReadError, match="another node"):
            reader.read(10)
        assert bus.sent == []

    def test_silent_module_times_out(self):
        bus = ReplayBus()
        bus.module_flow_control = None
        bus._deliver = lambda msg: None
        reader = _reader(bus)
        reader.FLOW_CONTROL_TIMEOUT = 0.05
        with pytest.raises(ConfigurationReadError, match="did not answer"):
            reader.read(10)
        assert len(bus.sent) == 1


def test_flow_control_wait_is_bounded():
    bus = ReplayBus()
    wait = can.Message(arbitration_id=0x000606D0, data=bytes.fromhex("310214"))
    bus.module_flow_control = wait
    original = bus._deliver

    def deliver(msg):
        original(msg)
        if msg is wait:
            for _ in range(10):
                original(wait)

    bus._deliver = deliver
    with pytest.raises(ConfigurationReadError, match="wait"):
        _reader(bus).read(10)
    assert len(bus.sent) == 1


def test_negative_answer_is_reported_as_refusal():
    bus = ReplayBus()
    bus.module_flow_control = can.Message(
        arbitration_id=0x00041C00, data=bytes.fromhex("037F2231")
    )
    with pytest.raises(ConfigurationReadError, match="refused"):
        _reader(bus).read(10)
