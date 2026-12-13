"""Flask application factory for the Scheiber setup UI."""

from __future__ import annotations

import logging
from typing import Optional

from flask import Flask, abort, jsonify, render_template, request

from scheiber.config import (
    ConfigValidationError,
    load_editor_state,
    validate_editor_config,
)
from scheiber.config_reader import ConfigurationReadError

from .air_switch_discovery import AirSwitchDiscoveryService
from .bloc7_candidates import build_bloc7_candidate_snapshot
from .config_ops import ConfigApplyError, apply_editor_config
from .configuration_proposals import build_proposals
from .discovery import Bloc9DiscoveryService
from .frontend_heartbeat import FrontendHeartbeatMonitor
from .inspector import CanInspector
from .interactions import InteractionDiscoveryService
from .mcp import MCPRequestError, ScheiberMCPServer
from .runtime import BridgeRuntimeController, RuntimeSettings
from .setup_helper import SetupHelperService


class _IngressPathMiddleware:
    """WSGI middleware that reads HA's X-Ingress-Path header and sets SCRIPT_NAME.

    Flask creates its URL adapter (used by url_for) when the request context is
    pushed, before before_request hooks run.  SCRIPT_NAME must therefore be set
    at the WSGI layer so that url_for('static', ...) generates correctly prefixed
    URLs like /0289ae68_scheiber/static/styles.css instead of /static/styles.css.
    """

    def __init__(self, wsgi_app):
        self._wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        ingress_path = environ.get("HTTP_X_INGRESS_PATH", "").rstrip("/")
        if ingress_path:
            environ["SCRIPT_NAME"] = ingress_path
            # Strip the prefix from PATH_INFO if HA hasn't already done so.
            path_info = environ.get("PATH_INFO", "")
            if path_info.startswith(ingress_path):
                environ["PATH_INFO"] = path_info[len(ingress_path) :] or "/"
        return self._wsgi_app(environ, start_response)


def create_app(
    settings: RuntimeSettings,
    runtime_controller: Optional[BridgeRuntimeController] = None,
    discovery_service: Optional[Bloc9DiscoveryService] = None,
    inspector: Optional[CanInspector] = None,
    frontend_monitor: Optional[FrontendHeartbeatMonitor] = None,
    setup_helper: Optional[SetupHelperService] = None,
    interaction_discovery: Optional[InteractionDiscoveryService] = None,
    air_switch_discovery: Optional[AirSwitchDiscoveryService] = None,
) -> Flask:
    """Create the Scheiber web application."""
    app = Flask(__name__)
    app.logger.setLevel(getattr(logging, settings.log_level.upper(), logging.INFO))
    app.wsgi_app = _IngressPathMiddleware(app.wsgi_app)

    runtime_controller = runtime_controller or BridgeRuntimeController(settings)
    discovery_service = discovery_service or Bloc9DiscoveryService(runtime_controller)
    inspector = inspector or CanInspector(runtime_controller)
    frontend_monitor = frontend_monitor or FrontendHeartbeatMonitor(logger=app.logger)
    setup_helper = setup_helper or SetupHelperService(runtime_controller)
    interaction_discovery = interaction_discovery or InteractionDiscoveryService(
        runtime_controller,
        log_file_path=settings.interactions_log_file,
    )
    air_switch_discovery = air_switch_discovery or AirSwitchDiscoveryService(
        runtime_controller,
        state_file_path=settings.air_switch_discovery_state_file,
    )
    frontend_monitor.add_idle_callback(discovery_service.stop)
    frontend_monitor.add_idle_callback(inspector.stop)
    frontend_monitor.add_idle_callback(setup_helper.stop)
    frontend_monitor.add_idle_callback(interaction_discovery.stop)
    mcp_server = (
        ScheiberMCPServer(settings, runtime_controller, inspector)
        if settings.mcp_server_enabled
        else None
    )

    app.config["SCHEIBER_SETTINGS"] = settings
    app.config["RUNTIME_CONTROLLER"] = runtime_controller
    app.config["DISCOVERY_SERVICE"] = discovery_service
    app.config["INSPECTOR"] = inspector
    app.config["FRONTEND_MONITOR"] = frontend_monitor
    app.config["MCP_SERVER"] = mcp_server
    app.config["SETUP_HELPER"] = setup_helper
    app.config["INTERACTION_DISCOVERY"] = interaction_discovery
    app.config["AIR_SWITCH_DISCOVERY"] = air_switch_discovery

    def require_web_ui() -> None:
        if not settings.web_ui_enabled:
            abort(404)

    def resolve_mcp_protocol_version(payload=None, response_payload=None) -> str | None:
        request_version = request.headers.get("MCP-Protocol-Version")
        if (
            isinstance(payload, dict)
            and payload.get("method") == "initialize"
            and isinstance(response_payload, dict)
        ):
            result = response_payload.get("result")
            if isinstance(result, dict):
                response_version = result.get("protocolVersion")
                if isinstance(response_version, str):
                    return response_version

        if mcp_server is not None and mcp_server.supports_protocol_version(
            request_version
        ):
            return request_version
        if mcp_server is not None:
            return mcp_server.latest_protocol_version()
        return None

    @app.before_request
    def handle_options_preflight():
        """Return early for OPTIONS preflights (Chrome Private Network Access)."""
        if request.method == "OPTIONS":
            return "", 204

    @app.after_request
    def add_private_network_access(response):
        """Add headers required for Chrome's Private Network Access policy.

        Chrome treats HTTP (non-secure) pages as 'public' context and .local
        mDNS addresses as 'local' — public→local fetches are blocked unless the
        server responds with Access-Control-Allow-Private-Network: true.
        """
        origin = request.headers.get("Origin", "*")
        if request.method == "OPTIONS":
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = (
                "Content-Type, Access-Control-Request-Private-Network"
            )
        response.headers["Access-Control-Allow-Private-Network"] = "true"
        return response

    @app.get("/")
    def index():
        require_web_ui()
        return render_template("index.html")

    @app.get("/api/status")
    def get_status():
        require_web_ui()
        config_state = load_editor_state(settings.config_path)
        return jsonify(
            {
                "runtime": runtime_controller.get_status(),
                "frontend": frontend_monitor.snapshot(),
                "config": {
                    "status": config_state["status"],
                    "path": config_state["path"],
                    "revision": config_state["revision"],
                    "diagnostics": config_state["diagnostics"],
                },
            }
        )

    @app.get("/api/config")
    def get_config():
        require_web_ui()
        return jsonify(load_editor_state(settings.config_path))

    @app.post("/api/frontend/heartbeat")
    def frontend_heartbeat():
        require_web_ui()
        payload = request.get_json(silent=True) or {}
        client_id = str(payload.get("client_id") or "").strip()
        if not client_id:
            return (
                jsonify({"error": "client_id is required", "code": "invalid_request"}),
                400,
            )

        return jsonify(
            frontend_monitor.heartbeat(
                client_id, page=str(payload.get("page") or "").strip() or None
            )
        )

    @app.post("/api/frontend/disconnect")
    def frontend_disconnect():
        require_web_ui()
        payload = request.get_json(silent=True) or {}
        client_id = str(payload.get("client_id") or "").strip()
        if not client_id:
            return (
                jsonify({"error": "client_id is required", "code": "invalid_request"}),
                400,
            )

        return jsonify(frontend_monitor.disconnect(client_id))

    @app.post("/api/config/validate")
    def validate_config():
        require_web_ui()
        payload = request.get_json(silent=True) or {}
        try:
            normalized_config, warnings = validate_editor_config(payload.get("config"))
        except ConfigValidationError as exc:
            return (
                jsonify(
                    {
                        "valid": False,
                        "config": None,
                        "diagnostics": {
                            "errors": exc.errors,
                            "warnings": exc.warnings,
                        },
                    }
                ),
                422,
            )

        return jsonify(
            {
                "valid": True,
                "config": normalized_config,
                "diagnostics": {"errors": [], "warnings": warnings},
            }
        )

    @app.post("/api/config/apply")
    def apply_config():
        require_web_ui()
        payload = request.get_json(silent=True) or {}
        try:
            result = apply_editor_config(
                settings.config_path,
                runtime_controller,
                payload.get("config"),
                base_revision=payload.get("base_revision"),
            )
        except ConfigApplyError as exc:
            return jsonify(exc.to_response()), exc.status_code

        return jsonify(result)

    @app.get("/api/discovery")
    def get_discovery():
        require_web_ui()
        return jsonify(discovery_service.snapshot())

    @app.post("/api/discovery/start")
    def start_discovery():
        require_web_ui()
        try:
            snapshot = discovery_service.start()
        except RuntimeError as exc:
            return jsonify({"error": str(exc), "code": "runtime_not_running"}), 409
        return jsonify(snapshot)

    @app.post("/api/discovery/stop")
    def stop_discovery():
        require_web_ui()
        return jsonify(discovery_service.stop())

    @app.get("/api/discovery/bloc7")
    def get_bloc7_discovery():
        require_web_ui()
        if not runtime_controller.has_live_runtime():
            return (
                jsonify(
                    {"error": "Bridge is not running", "code": "runtime_not_running"}
                ),
                409,
            )
        start_if_needed = request.args.get("start_if_needed", "true").lower() != "false"
        return jsonify(
            build_bloc7_candidate_snapshot(inspector, start_if_needed=start_if_needed)
        )

    @app.post("/api/discovery/control")
    def discovery_control():
        """Send a live CAN command to a Bloc9 output for testing purposes."""
        require_web_ui()
        if not runtime_controller.has_live_runtime():
            return (
                jsonify(
                    {"error": "Bridge is not running", "code": "runtime_not_running"}
                ),
                409,
            )

        payload = request.get_json(silent=True) or {}
        bus_id = payload.get("bus_id")
        segment_id = payload.get("segment_id", 0)
        if segment_id is None:
            segment_id = 0
        switch_nr = payload.get("switch_nr")
        on = payload.get("on", False)
        brightness = payload.get("brightness")
        role = payload.get("role")

        if bus_id is None or switch_nr is None:
            return jsonify({"error": "bus_id and switch_nr are required"}), 400

        if role is None:
            normalized_role = None
        elif isinstance(role, str):
            normalized_role = role.strip().lower() or None
        else:
            return (
                jsonify(
                    {"error": "role must be 'light', 'switch', 'pulse', or omitted"}
                ),
                400,
            )

        if normalized_role not in {None, "light", "switch", "pulse"}:
            return (
                jsonify(
                    {"error": "role must be 'light', 'switch', 'pulse', or omitted"}
                ),
                400,
            )

        allowed_brightness = brightness if normalized_role == "light" else None

        try:
            can_id = runtime_controller.send_bloc9_command(
                int(bus_id),
                int(switch_nr),
                bool(on),
                int(allowed_brightness) if allowed_brightness is not None else None,
                int(segment_id),
            )
        except RuntimeError as exc:
            return jsonify({"error": str(exc), "code": "runtime_not_running"}), 409
        except ValueError as exc:
            return jsonify({"error": str(exc), "code": "invalid_request"}), 400
        except Exception as exc:
            return jsonify({"error": str(exc), "code": "send_failed"}), 500

        return jsonify(
            {
                "sent": True,
                "bus_id": int(bus_id),
                "segment_id": int(segment_id),
                "switch_nr": int(switch_nr),
                "can_id": f"0x{can_id:08X}",
            }
        )

    @app.post("/api/bloc9/configuration-read")
    def read_bloc9_configuration():
        """Read one configured Bloc9's configuration, on the user's request."""
        require_web_ui()
        payload = request.get_json(silent=True) or {}
        try:
            bus_id = int(payload["bus_id"])
            segment_id = int(payload.get("segment_id") or 0)
        except (KeyError, TypeError, ValueError):
            return (
                jsonify({"error": "bus_id is required", "code": "invalid_request"}),
                400,
            )
        try:
            decoded = runtime_controller.read_bloc9_configuration(bus_id, segment_id)
        except PermissionError as exc:
            return (
                jsonify({"error": str(exc), "code": "configuration_read_disabled"}),
                403,
            )
        except ValueError as exc:
            return jsonify({"error": str(exc), "code": "invalid_request"}), 400
        except (RuntimeError, ConfigurationReadError) as exc:
            return (
                jsonify({"error": str(exc), "code": "configuration_read_failed"}),
                409,
            )
        except Exception as exc:  # the bus went away mid-read (a reload)
            app.logger.error(f"Configuration read failed: {exc}")
            return (
                jsonify({"error": str(exc), "code": "configuration_read_failed"}),
                409,
            )
        editor_state = load_editor_state(settings.config_path)
        return jsonify(
            build_proposals(bus_id, segment_id, decoded, editor_state.get("config", {}))
        )

    @app.get("/api/setup-helper")
    def get_setup_helper():
        require_web_ui()
        return jsonify(setup_helper.snapshot())

    @app.post("/api/setup-helper/session")
    def start_setup_helper_session():
        require_web_ui()
        payload = request.get_json(silent=True) or {}
        try:
            snapshot = setup_helper.start_session(
                payload.get("name"),
                entity_id=payload.get("entity_id"),
                role=payload.get("role", "light"),
            )
        except RuntimeError as exc:
            return jsonify({"error": str(exc), "code": "runtime_not_running"}), 409
        except ValueError as exc:
            return jsonify({"error": str(exc), "code": "invalid_request"}), 400
        return jsonify(snapshot)

    @app.post("/api/setup-helper/run")
    def run_setup_helper():
        require_web_ui()
        payload = request.get_json(silent=True) or {}
        try:
            snapshot = setup_helper.arm_run(payload.get("action"))
        except RuntimeError as exc:
            return jsonify({"error": str(exc), "code": "session_required"}), 409
        except ValueError as exc:
            return jsonify({"error": str(exc), "code": "invalid_request"}), 400
        return jsonify(snapshot)

    @app.post("/api/setup-helper/stop")
    def stop_setup_helper():
        require_web_ui()
        return jsonify(setup_helper.stop())

    @app.get("/api/interactions")
    def get_interactions():
        require_web_ui()
        payload = interaction_discovery.snapshot()
        payload["recent_sessions"] = interaction_discovery.recent_sessions()
        return jsonify(payload)

    @app.post("/api/interactions/start")
    def start_interactions():
        require_web_ui()
        payload = request.get_json(silent=True) or {}
        try:
            snapshot = interaction_discovery.start(
                payload.get("location", ""), payload.get("button_count")
            )
        except RuntimeError as exc:
            return jsonify({"error": str(exc), "code": "runtime_not_running"}), 409
        except ValueError as exc:
            return jsonify({"error": str(exc), "code": "invalid_request"}), 400
        return jsonify(snapshot)

    @app.post("/api/interactions/next-step")
    def next_interactions_step():
        require_web_ui()
        try:
            snapshot = interaction_discovery.next_step()
        except RuntimeError as exc:
            return jsonify({"error": str(exc), "code": "no_active_session"}), 409
        except ValueError as exc:
            return jsonify({"error": str(exc), "code": "invalid_request"}), 400
        return jsonify(snapshot)

    @app.post("/api/interactions/previous-step")
    def previous_interactions_step():
        require_web_ui()
        try:
            snapshot = interaction_discovery.previous_step()
        except RuntimeError as exc:
            return jsonify({"error": str(exc), "code": "no_active_session"}), 409
        except ValueError as exc:
            return jsonify({"error": str(exc), "code": "invalid_request"}), 400
        return jsonify(snapshot)

    @app.post("/api/interactions/finish")
    def finish_interactions():
        require_web_ui()
        try:
            snapshot = interaction_discovery.finish()
        except RuntimeError as exc:
            return jsonify({"error": str(exc), "code": "no_active_session"}), 409
        snapshot["recent_sessions"] = interaction_discovery.recent_sessions()
        return jsonify(snapshot)

    @app.post("/api/interactions/stop")
    def stop_interactions():
        require_web_ui()
        return jsonify(interaction_discovery.stop())

    @app.get("/api/air-switch/discovery")
    def get_air_switch_discovery():
        require_web_ui()
        return jsonify(air_switch_discovery.snapshot())

    @app.post("/api/air-switch/discovery/start")
    def start_air_switch_discovery():
        require_web_ui()
        try:
            return jsonify(air_switch_discovery.start())
        except RuntimeError as exc:
            return jsonify({"error": str(exc), "code": "runtime_not_running"}), 409

    @app.post("/api/air-switch/discovery/stop")
    def stop_air_switch_discovery():
        require_web_ui()
        return jsonify(air_switch_discovery.stop())

    @app.post("/api/air-switch/config/apply")
    def apply_air_switch_config():
        require_web_ui()
        payload = request.get_json(silent=True) or {}
        updates = payload.get("air_switches") or []
        if not isinstance(updates, list):
            return (
                jsonify(
                    {"error": "air_switches must be a list", "code": "invalid_request"}
                ),
                400,
            )

        state = load_editor_state(settings.config_path)
        if state.get("status") == "invalid":
            return (
                jsonify(
                    {
                        "error": "Existing configuration is invalid",
                        "code": "validation_failed",
                        "diagnostics": state.get("diagnostics", {}),
                    }
                ),
                422,
            )

        config = state.get("config") or {"schema_version": 1, "devices": []}
        next_config = {**config, "devices": list(config.get("devices", []))}
        for update in updates:
            if not isinstance(update, dict):
                return (
                    jsonify(
                        {
                            "error": "Each AirSwitch update must be an object",
                            "code": "invalid_request",
                        }
                    ),
                    400,
                )
            identity = str(update.get("identity") or "").strip().upper()
            if not identity:
                return (
                    jsonify(
                        {"error": "identity is required", "code": "invalid_request"}
                    ),
                    400,
                )
            device = next(
                (
                    item
                    for item in next_config["devices"]
                    if item.get("type") == "air_switch"
                    and item.get("identity") == identity
                ),
                None,
            )
            if device is None:
                device = {
                    "type": "air_switch",
                    "identity": identity,
                    "name": update.get("name") or f"AirSwitch {identity}",
                    "description": update.get("description") or "",
                    "buttons": {},
                }
                next_config["devices"].append(device)
            else:
                if update.get("name") is not None:
                    device["name"] = update.get("name")
                if update.get("description") is not None:
                    device["description"] = update.get("description")
                device["buttons"] = dict(device.get("buttons") or {})

            for index, button in (update.get("buttons") or {}).items():
                if not isinstance(button, dict):
                    return (
                        jsonify(
                            {
                                "error": "Each button update must be an object",
                                "code": "invalid_request",
                            }
                        ),
                        400,
                    )
                device["buttons"][str(index)] = {
                    "name": button.get("name") or "",
                    "published": bool(button.get("published", True)),
                }
                if button.get("entity_id"):
                    device["buttons"][str(index)]["entity_id"] = button["entity_id"]

        try:
            result = apply_editor_config(
                settings.config_path,
                runtime_controller,
                next_config,
                base_revision=payload.get("base_revision"),
            )
        except ConfigApplyError as exc:
            return jsonify(exc.to_response()), exc.status_code
        return jsonify(result)

    @app.post("/api/setup-helper/apply")
    def apply_setup_helper_findings():
        require_web_ui()
        payload = request.get_json(silent=True) or {}
        role = str(payload.get("role") or "").strip().lower()
        entity_id = str(payload.get("entity_id") or "").strip()
        output_name = str(payload.get("output_name") or "").strip()
        selected_outputs = payload.get("outputs") or []
        device_names = payload.get("device_names") or {}
        if role not in {"light", "switch", "pulse"}:
            return jsonify({"error": "role must be 'light', 'switch', or 'pulse'"}), 400
        if not entity_id:
            return jsonify({"error": "entity_id is required"}), 400
        if not output_name:
            return jsonify({"error": "output_name is required"}), 400
        if not isinstance(selected_outputs, list) or not selected_outputs:
            return (
                jsonify(
                    {"error": "outputs must contain at least one discovered output"}
                ),
                400,
            )

        config_state = load_editor_state(settings.config_path)
        next_config = config_state["config"]
        devices = next_config.setdefault("devices", [])

        def route_slug(bus_id: int, segment_id: int = 0) -> str:
            return f"{bus_id}" if segment_id == 0 else f"{bus_id}_{segment_id}"

        for output in selected_outputs:
            try:
                bus_id = int(output["bus_id"])
                segment_id = int(output.get("segment_id", 0))
                output_key = str(output["output_name"])
            except (KeyError, TypeError, ValueError):
                return (
                    jsonify(
                        {
                            "error": "Each output needs bus_id, segment_id, and output_name"
                        }
                    ),
                    400,
                )

            device = next(
                (
                    entry
                    for entry in devices
                    if entry.get("type") == "bloc9"
                    and int(entry.get("bus_id")) == bus_id
                    and int(entry.get("segment_id", 0)) == segment_id
                ),
                None,
            )
            if device is None:
                device = {
                    "type": "bloc9",
                    "bus_id": bus_id,
                    "segment_id": segment_id,
                    "name": "",
                    "description": "",
                    "outputs": {},
                }
                devices.append(device)

            name_override = str(
                device_names.get(route_slug(bus_id, segment_id))
                or device_names.get(f"{bus_id}:{segment_id}")
                or ""
            ).strip()
            if name_override and not device.get("name"):
                device["name"] = name_override

            device_outputs = device.setdefault("outputs", {})
            existing_output = device_outputs.get(output_key, {})
            device_outputs[output_key] = {
                "enabled": True,
                "role": role,
                "name": output_name,
                "entity_id": entity_id,
                "initial_brightness": (
                    existing_output.get("initial_brightness")
                    if role == "light"
                    else None
                ),
            }

        try:
            result = apply_editor_config(
                settings.config_path,
                runtime_controller,
                next_config,
                base_revision=payload.get("base_revision"),
            )
        except ConfigApplyError as exc:
            return jsonify(exc.to_response()), exc.status_code

        return jsonify(result)

    @app.get("/inspect")
    def inspect_page():
        require_web_ui()
        return render_template(
            "inspect.html", embedded=request.args.get("embedded") == "1"
        )

    @app.get("/api/inspect")
    def get_inspect():
        require_web_ui()
        return jsonify(inspector.snapshot())

    @app.post("/api/inspect/start")
    def start_inspect():
        require_web_ui()
        if not runtime_controller.has_live_runtime():
            return (
                jsonify(
                    {"error": "Bridge is not running", "code": "runtime_not_running"}
                ),
                409,
            )
        return jsonify(inspector.start())

    @app.post("/api/inspect/stop")
    def stop_inspect():
        require_web_ui()
        return jsonify(inspector.stop())

    @app.get("/api/inspect/detail/<hex_id>")
    def get_inspect_detail(hex_id):
        require_web_ui()
        try:
            arb_id = int(hex_id, 16)
        except ValueError:
            abort(400)
        result = inspector.detail(arb_id)
        if result is None:
            abort(404)
        return jsonify(result)

    @app.get("/mcp")
    def mcp_get():
        if mcp_server is None:
            abort(404)

        response = app.response_class(status=405)
        response.headers["Allow"] = "OPTIONS, POST"
        protocol_version = resolve_mcp_protocol_version()
        if protocol_version is not None:
            response.headers["MCP-Protocol-Version"] = protocol_version
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.delete("/mcp")
    def mcp_delete():
        if mcp_server is None:
            abort(404)

        response = app.response_class(status=405)
        response.headers["Allow"] = "OPTIONS, POST"
        protocol_version = resolve_mcp_protocol_version()
        if protocol_version is not None:
            response.headers["MCP-Protocol-Version"] = protocol_version
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/mcp")
    def mcp():
        if mcp_server is None:
            abort(404)

        payload = request.get_json(silent=True)
        if payload is None:
            error = MCPRequestError(
                -32700,
                "Request body must be valid JSON",
                http_status=400,
            )
            response = jsonify(error.to_response())
            response.status_code = error.http_status
            protocol_version = resolve_mcp_protocol_version()
            if protocol_version is not None:
                response.headers["MCP-Protocol-Version"] = protocol_version
            response.headers["Cache-Control"] = "no-store"
            return response

        try:
            handled = mcp_server.handle_request(payload)
        except MCPRequestError as exc:
            response = jsonify(exc.to_response())
            response.status_code = exc.http_status
            protocol_version = resolve_mcp_protocol_version(payload)
            if protocol_version is not None:
                response.headers["MCP-Protocol-Version"] = protocol_version
            response.headers["Cache-Control"] = "no-store"
            return response

        if handled is None:
            response = app.response_class(status=202)
            protocol_version = resolve_mcp_protocol_version(payload)
            if protocol_version is not None:
                response.headers["MCP-Protocol-Version"] = protocol_version
            response.headers["Cache-Control"] = "no-store"
            return response

        response, status_code = handled
        flask_response = jsonify(response)
        flask_response.status_code = status_code
        protocol_version = resolve_mcp_protocol_version(payload, response)
        if protocol_version is not None:
            flask_response.headers["MCP-Protocol-Version"] = protocol_version
        flask_response.headers["Cache-Control"] = "no-store"
        return flask_response

    return app
