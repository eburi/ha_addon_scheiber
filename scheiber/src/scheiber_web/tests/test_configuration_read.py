"""The on-demand configuration read of 7.8.0 in the runtime and the setup UI."""

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from scheiber_web.app import create_app
from scheiber_web.configuration_proposals import build_proposals
from scheiber_web.runtime import BridgeRuntimeController, RuntimeSettings

from scheiber.bloc9_image import decode_image
from scheiber.tests.test_config_read import ReplayBus, _image_before_and_after

SRC_ROOT = Path(__file__).resolve().parents[2]


def _controller(tmp_path, allow=True, read_only=False, bus=None):
    bus = bus or ReplayBus()
    device = object()

    def get_device(device_type, bus_id, segment_id=0):
        return device if (device_type, bus_id, segment_id) == ("bloc9", 10, 0) else None

    system = SimpleNamespace(can_bus=bus, get_device=get_device)
    settings = RuntimeSettings(
        can_interface="can9",
        mqtt_host="localhost",
        config_path=str(tmp_path / "scheiber-config.yaml"),
        allow_configuration_read=allow,
        read_only=read_only,
    )
    controller = BridgeRuntimeController(settings)
    controller._bridge = SimpleNamespace(system=system)
    return controller, bus


@pytest.fixture(autouse=True)
def quick_reader(monkeypatch):
    from scheiber.config_reader import Bloc9ConfigurationReader

    monkeypatch.setattr(Bloc9ConfigurationReader, "QUIET_SECONDS", 0.01)


def test_runtime_reads_one_configured_bloc9(tmp_path):
    controller, bus = _controller(tmp_path)
    decoded = controller.read_bloc9_configuration(10)
    assert decoded["outputs"][1]["on_after_start"] is True
    assert bus.sent == bus.expected


def test_refused_when_the_option_is_off(tmp_path):
    controller, bus = _controller(tmp_path, allow=False)
    with pytest.raises(PermissionError):
        controller.read_bloc9_configuration(10)
    assert bus.sent == []


def test_refused_in_read_only_mode(tmp_path):
    controller, bus = _controller(tmp_path, read_only=True)
    with pytest.raises(RuntimeError, match="read-only"):
        controller.read_bloc9_configuration(10)
    assert bus.sent == []


def test_refused_for_a_bloc9_that_is_not_configured(tmp_path):
    controller, bus = _controller(tmp_path)
    with pytest.raises(ValueError):
        controller.read_bloc9_configuration(3)
    assert bus.sent == []


def test_option_defaults_off():
    assert (
        RuntimeSettings(can_interface="can1", mqtt_host="h").allow_configuration_read
        is False
    )


def test_proposals_from_the_image():
    decoded = decode_image(_image_before_and_after()[1])
    config = {
        "devices": [
            {
                "type": "bloc9",
                "bus_id": 10,
                "segment_id": 0,
                "outputs": {"s1": {"name": "Saloon"}},
            }
        ]
    }
    proposals = build_proposals(10, 0, decoded, config)
    [air] = [b for b in proposals["bindings"] if b["proposal"]]
    assert air["proposal"] == {
        "type": "air_switch_button",
        "identity": "54451F",
        "button_index": 1,
        "configured": False,
        "name": "Saloon switch",
        "entity_id": "54451f_1_saloon_switch",
    }
    assert proposals["outputs"][1]["after_power_loss"] == "comes on by itself"
    assert proposals["outputs"][4]["function_code"] == "4003"

    config["devices"].append(
        {"type": "air_switch", "identity": "54451F", "buttons": {"1": {"name": "x"}}}
    )
    proposals = build_proposals(10, 0, decoded, config)
    assert [b for b in proposals["bindings"] if b["proposal"]][0]["proposal"][
        "configured"
    ]


def _app(tmp_path, runtime):
    config_path = tmp_path / "scheiber-config.yaml"
    config_path.write_text("devices:\n  - type: bloc9\n    bus_id: 10\n")
    runtime.settings.config_path = str(config_path)
    return create_app(
        runtime.settings,
        runtime_controller=runtime,
        discovery_service=MagicMock(),
        inspector=MagicMock(),
        frontend_monitor=MagicMock(),
        setup_helper=MagicMock(),
        interaction_discovery=MagicMock(),
    ).test_client()


def test_endpoint_returns_proposals(tmp_path):
    controller, _ = _controller(tmp_path)
    response = _app(tmp_path, controller).post(
        "/api/bloc9/configuration-read", json={"bus_id": 10}
    )
    assert response.status_code == 200
    body = response.get_json()
    assert body["route_slug"] == "10"
    assert len(body["bindings"]) == 5


def test_endpoint_is_forbidden_when_off(tmp_path):
    controller, bus = _controller(tmp_path, allow=False)
    response = _app(tmp_path, controller).post(
        "/api/bloc9/configuration-read", json={"bus_id": 10}
    )
    assert response.status_code == 403
    assert bus.sent == []


def test_a_read_happens_only_from_the_runtime_action():
    # Never at start-up, never on a timer: the reader is made and called in
    # one place, BridgeRuntimeController.read_bloc9_configuration().
    places = []
    for path in SRC_ROOT.rglob("*.py"):
        if ".venv" in path.parts or "tests" in path.parts:
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", getattr(node.func, "attr", None))
                if name in {"Bloc9ConfigurationReader", "read_bloc9_configuration"}:
                    places.append(f"{path.relative_to(SRC_ROOT).as_posix()}")
    assert sorted(places) == ["scheiber_web/app.py", "scheiber_web/runtime.py"]


def test_one_proposal_per_airswitch_button():
    decoded = {
        "outputs": [],
        "bindings": [
            {
                "surface_kind": "air_switch",
                "surface_identity": "54451F",
                "button": 0x81,
                "output": output,
            }
            for output in ("s1", "s2")
        ],
    }
    proposals = build_proposals(10, 0, decoded, {"devices": []})
    kinds = [b["proposal"]["type"] for b in proposals["bindings"]]
    assert kinds == ["air_switch_button", "same_air_switch_button"]
