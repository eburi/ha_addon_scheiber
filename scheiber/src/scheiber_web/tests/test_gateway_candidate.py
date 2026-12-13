"""The setup UI's discovery proposes the gateway when it hears its heartbeat."""

from scheiber_web.bloc7_candidates import build_bloc7_candidate_snapshot
from scheiber_web.inspector import CanInspector

from scheiber.tests.capture_files import capture


class FakeRuntimeController:
    class settings:
        can_interface = "can1"

    def subscribe_to_messages(self, _callback):
        return None

    def unsubscribe_from_messages(self, _callback):
        return None


def test_gateway_heartbeat_is_proposed():
    inspector = CanInspector(FakeRuntimeController())
    inspector.start()
    for msg in capture("gateway-service-poll-stops-relay.txt"):
        inspector._handle_message(msg)

    snapshot = build_bloc7_candidate_snapshot(inspector, start_if_needed=False)
    [proposal] = snapshot["module_candidates"]
    assert proposal["device_type"] == "gateway"
    assert proposal["bus_id"] == 0
    assert proposal["route_slug"] == "0"
    assert len(proposal["relay_streams_seen"]) == 4


def test_no_gateway_no_proposal():
    inspector = CanInspector(FakeRuntimeController())
    inspector.start()
    for msg in capture("keypad-pump-toggle-load.txt"):
        inspector._handle_message(msg)
    snapshot = build_bloc7_candidate_snapshot(inspector, start_if_needed=False)
    assert snapshot["module_candidates"] == []
