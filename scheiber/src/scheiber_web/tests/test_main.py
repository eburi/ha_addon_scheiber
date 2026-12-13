import scheiber_web.__main__ as web_main


class FakeRuntimeController:
    def __init__(self, settings):
        self.settings = settings
        self.started = False

    def start(self):
        self.started = True


class FakeApp:
    def __init__(self):
        self.run_calls = []

    def run(self, **kwargs):
        self.run_calls.append(kwargs)


def test_main_defaults_to_network_binding(monkeypatch):
    fake_app = FakeApp()
    captured = {}

    def fake_create_app(settings, runtime_controller):
        captured["settings"] = settings
        captured["runtime_controller"] = runtime_controller
        return fake_app

    monkeypatch.setattr(web_main, "BridgeRuntimeController", FakeRuntimeController)
    monkeypatch.setattr(web_main, "create_app", fake_create_app)

    exit_code = web_main.main(["--can-interface", "can1", "--mqtt-host", "localhost"])

    assert exit_code == 0
    assert captured["settings"].host == "0.0.0.0"
    assert captured["runtime_controller"].started is True
    assert fake_app.run_calls == [
        {
            "host": "0.0.0.0",
            "port": 8099,
            "threaded": True,
            "use_reloader": False,
        }
    ]


def test_main_allows_explicit_host_override(monkeypatch):
    fake_app = FakeApp()
    captured = {}

    def fake_create_app(settings, runtime_controller):
        captured["settings"] = settings
        captured["runtime_controller"] = runtime_controller
        return fake_app

    monkeypatch.setattr(web_main, "BridgeRuntimeController", FakeRuntimeController)
    monkeypatch.setattr(web_main, "create_app", fake_create_app)

    exit_code = web_main.main(
        [
            "--can-interface",
            "can1",
            "--mqtt-host",
            "localhost",
            "--host",
            "0.0.0.0",
        ]
    )

    assert exit_code == 0
    assert captured["settings"].host == "0.0.0.0"
    assert captured["runtime_controller"].started is True
    assert fake_app.run_calls == [
        {
            "host": "0.0.0.0",
            "port": 8099,
            "threaded": True,
            "use_reloader": False,
        }
    ]


def test_main_supports_mcp_without_web_ui(monkeypatch):
    fake_app = FakeApp()
    captured = {}

    def fake_create_app(settings, runtime_controller):
        captured["settings"] = settings
        captured["runtime_controller"] = runtime_controller
        return fake_app

    monkeypatch.setattr(web_main, "BridgeRuntimeController", FakeRuntimeController)
    monkeypatch.setattr(web_main, "create_app", fake_create_app)

    exit_code = web_main.main(
        [
            "--can-interface",
            "can1",
            "--mqtt-host",
            "localhost",
            "--disable-web-ui",
            "--enable-mcp-server",
        ]
    )

    assert exit_code == 0
    assert captured["settings"].web_ui_enabled is False
    assert captured["settings"].mcp_server_enabled is True
    assert captured["runtime_controller"].started is True


def test_build_settings_derives_state_and_interactions_log_from_data_dir():
    args = web_main.build_parser().parse_args(
        [
            "--can-interface",
            "can1",
            "--mqtt-host",
            "localhost",
            "--data-dir",
            "/data",
        ]
    )

    settings = web_main.build_settings(args)

    assert settings.state_file == "/data/scheiber_state.json"
    assert settings.interactions_log_file == "/data/interactions_log.jsonl"
    assert settings.air_switch_discovery_state_file == "/data/air_switch_discovery.json"


def test_build_settings_leaves_interactions_log_unset_without_data_dir():
    args = web_main.build_parser().parse_args(
        ["--can-interface", "can1", "--mqtt-host", "localhost"]
    )

    settings = web_main.build_settings(args)

    assert settings.state_file is None
    assert settings.interactions_log_file is None
    assert settings.air_switch_discovery_state_file is None


def test_poll_state_on_start_defaults_on_and_can_be_switched_off():
    parser = web_main.build_parser()
    base = ["--can-interface", "can1", "--mqtt-host", "localhost"]
    assert web_main.build_settings(parser.parse_args(base)).poll_state_on_start
    off = parser.parse_args(base + ["--no-poll-state-on-start"])
    assert web_main.build_settings(off).poll_state_on_start is False


def test_poll_option_is_aligned_with_config_yaml_and_run_sh():
    from pathlib import Path

    import yaml

    addon = Path(__file__).resolve().parents[3]
    manifest = yaml.safe_load((addon / "config.yaml").read_text())
    assert manifest["options"]["poll_state_on_start"] is True
    assert manifest["schema"]["poll_state_on_start"] == "bool?"
    run_sh = (addon / "run.sh").read_text()
    assert "bashio::config 'poll_state_on_start' 'true'" in run_sh
    assert run_sh.count('"${POLL_STATE_ARG}"') == 2
    assert "--no-poll-state-on-start" in run_sh


def test_allow_configuration_read_defaults_off_and_is_aligned():
    from pathlib import Path

    import yaml

    parser = web_main.build_parser()
    base = ["--can-interface", "can1", "--mqtt-host", "localhost"]
    assert (
        web_main.build_settings(parser.parse_args(base)).allow_configuration_read
        is False
    )
    on = parser.parse_args(base + ["--allow-configuration-read"])
    assert web_main.build_settings(on).allow_configuration_read is True

    addon = Path(__file__).resolve().parents[3]
    manifest = yaml.safe_load((addon / "config.yaml").read_text())
    assert manifest["options"]["allow_configuration_read"] is False
    assert manifest["schema"]["allow_configuration_read"] == "bool?"
    run_sh = (addon / "run.sh").read_text()
    assert "bashio::config 'allow_configuration_read' 'false'" in run_sh
    assert "CMD+=(--allow-configuration-read)" in run_sh
