import can
from scheiber_web.inspector import CanInspector


class FakeRuntimeController:
    class settings:
        can_interface = "can1"

    def subscribe_to_messages(self, _callback):
        return None

    def unsubscribe_from_messages(self, _callback):
        return None


def test_snapshot_includes_known_bloc9_state_summary():
    inspector = CanInspector(FakeRuntimeController())
    inspector.start()

    inspector._handle_message(
        can.Message(
            arbitration_id=0x0218068A,
            data=bytes([0x00, 0x00, 0x00, 0x00, 0x80, 0x00, 0x00, 0x01]),
            is_extended_id=True,
        )
    )

    entry = inspector.snapshot()["entries"][0]

    assert entry["is_known"] is True
    assert entry["known_kind"] == "bloc9_state_update"
    assert entry["known_messages"] == [
        "Bloc9 #1_2 state update",
        "S3: OFF, S4: ON, 50%",
    ]


def test_snapshot_includes_known_bloc9_command_summary():
    inspector = CanInspector(FakeRuntimeController())
    inspector.start()

    inspector._handle_message(
        can.Message(
            arbitration_id=0x02360689,
            data=bytes([0x03, 0x11, 0x00, 0x80]),
            is_extended_id=True,
        )
    )

    entry = inspector.snapshot()["entries"][0]

    assert entry["is_known"] is True
    assert entry["known_kind"] == "bloc9_command"
    assert entry["known_messages"] == [
        "Bloc9 #1_1 command",
        "S4: ON, 50%",
    ]


def test_snapshot_marks_unknown_messages():
    inspector = CanInspector(FakeRuntimeController())
    inspector.start()

    inspector._handle_message(
        can.Message(
            arbitration_id=0x123,
            data=bytes([0x01, 0x02]),
            is_extended_id=False,
        )
    )

    entry = inspector.snapshot()["entries"][0]

    assert entry["is_known"] is False
    assert entry["known_kind"] is None
    assert entry["known_messages"] == []


def test_snapshot_marks_bloc9_status_as_family_not_verified_heartbeat():
    inspector = CanInspector(FakeRuntimeController())
    inspector.start()

    inspector._handle_message(
        can.Message(
            arbitration_id=0x000006B8,
            data=bytes([0x08, 0x10, 0x05, 0xCB, 0xA5]),
            is_extended_id=True,
        )
    )

    entry = inspector.snapshot()["entries"][0]

    assert entry["is_known"] is True
    assert entry["known_kind"] == "bloc9_status"
    assert entry["known_messages"] == ["Bloc9 #7 status"]


def test_snapshot_marks_source_selector_ac_measurements():
    inspector = CanInspector(FakeRuntimeController())
    inspector.start()

    inspector._handle_message(
        can.Message(
            arbitration_id=0x02040B9A,
            data=bytes([0x00, 0x00, 0x00, 0x00, 0x00, 0xEB, 0x00, 0x32]),
            is_extended_id=True,
        )
    )

    entry = inspector.snapshot()["entries"][0]

    assert entry["known_kind"] == "source_selector_ac_measurement"
    assert entry["known_messages"] == ["SourceSelector #3_2 AC measurement"]


def test_remote_frames_are_counted_not_stored_as_data():
    inspector = CanInspector(FakeRuntimeController())
    inspector.start()
    data = bytes.fromhex("0000010100000000")
    inspector._handle_message(
        can.Message(arbitration_id=0x021A06D0, data=data, is_extended_id=True)
    )
    inspector._handle_message(
        can.Message(
            arbitration_id=0x021A06D0, is_remote_frame=True, is_extended_id=True
        )
    )

    entry = inspector.snapshot()["entries"][0]
    assert entry["remote_count"] == 1
    assert entry["count"] == 1
    assert entry["last_data"] == list(data)


def test_lamp_frames_are_described():
    inspector = CanInspector(FakeRuntimeController())
    inspector.start()
    inspector._handle_message(
        can.Message(
            arbitration_id=0x04021808,
            data=bytes.fromhex("00FF000000000200"),
            is_extended_id=True,
        )
    )
    entry = inspector.snapshot()["entries"][0]
    assert entry["is_known"] is True
    assert entry["known_kind"] == "lamp"
    assert entry["known_messages"][1] == "page 0 button 10 lit"


def test_remote_frame_seen_first_is_not_decoded_as_a_state():
    inspector = CanInspector(FakeRuntimeController())
    inspector.start()
    inspector._handle_message(
        can.Message(
            arbitration_id=0x02160688, is_remote_frame=True, is_extended_id=True
        )
    )
    entry = inspector.snapshot()["entries"][0]
    assert entry["remote_count"] == 1
    assert not any("S1" in message for message in entry["known_messages"])
    assert "remote frame only" in entry["known_messages"][-1]
    detail = inspector.detail(0x02160688)
    assert "remote frame only" in detail["known_messages"][-1]
