"""
Scheiber Module - Client-agnostic CAN bus layer.

Public API for creating and managing Scheiber CAN devices.
"""

import logging
from pathlib import Path
from typing import Optional

from .air_switch import AirSwitchDevice
from .base_device import ScheiberCanDevice
from .bloc7 import Bloc7Device
from .bloc9 import Bloc9Device
from .can_bus import ScheiberCanBus
from .config import load_runtime_config
from .gateway import GatewayDevice
from .matchers import Matcher
from .source_selector import SourceSelectorDevice
from .system import ScheiberSystem

__version__ = "5.0.0"
__all__ = [
    "create_scheiber_system",
    "ScheiberSystem",
    "ScheiberCanBus",
    "Bloc7Device",
    "Bloc9Device",
    "SourceSelectorDevice",
    "AirSwitchDevice",
    "GatewayDevice",
]


def create_scheiber_system(
    can_interface: str,
    config_path: Optional[str] = None,
    state_file: Optional[str] = None,
    log_level: str = "info",
    read_only: bool = False,
    poll_state_on_start: bool = False,
) -> ScheiberSystem:
    """
    Factory method to create configured Scheiber system.

    Args:
        can_interface: CAN interface name (e.g., 'can0', 'can1')
        config_path: Path to scheiber-config.yaml configuration file (optional)
        state_file: Path to state persistence file (optional)
        log_level: Logging level ('debug', 'info', 'warning', 'error')
        read_only: If True, no CAN messages will be sent
        poll_state_on_start: If True, read each Bloc9's and source selector's
            state by remote frame once the bus is up (ignored when read_only)

    Returns:
        Configured ScheiberSystem instance

    Raises:
        ValueError: If configuration is invalid
        FileNotFoundError: If config file doesn't exist
    """
    # Setup logging
    level_map = {
        "debug": logging.DEBUG,
        "info": logging.INFO,
        "warning": logging.WARNING,
        "error": logging.ERROR,
    }
    log_level_value = level_map.get(log_level.lower(), logging.INFO)
    logging.basicConfig(
        level=log_level_value,
        format="[%(levelname)s] %(asctime)s - %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logger = logging.getLogger(__name__)

    # Parse configuration
    config = load_runtime_config(config_path)

    # Load persisted state BEFORE creating devices
    initial_state = _load_state(state_file, logger)

    # Create CAN bus
    can_bus = ScheiberCanBus(
        interface=can_interface,
        read_only=read_only,
        logger=logging.getLogger("ScheiberCanBus"),
    )

    # Create devices from configuration with initial state
    devices = _create_devices(config, can_bus, initial_state, logger)

    # Validate unique device IDs per type
    _validate_unique_ids(devices)

    # Create system
    system = ScheiberSystem(
        can_bus=can_bus,
        devices=devices,
        state_file=state_file,
        logger=logging.getLogger("ScheiberSystem"),
        poll_state_on_start=poll_state_on_start,
    )

    logger.info(
        f"Created Scheiber system with {len(devices)} devices on {can_interface}"
    )
    return system


def _load_state(state_file: Optional[str], logger: logging.Logger) -> dict:
    """
    Load persisted state from JSON file.

    Args:
        state_file: Path to state file (None = no state)
        logger: Logger instance

    Returns:
        State dictionary (device_key -> device_state) or empty dict
    """
    if not state_file:
        return {}

    state_path = Path(state_file)
    if not state_path.exists():
        logger.info(f"No state file found: {state_file} (starting fresh)")
        return {}

    try:
        import json

        with open(state_path, "r") as f:
            state_data = json.load(f)
        logger.info(f"Loaded persisted state from: {state_file}")
        return state_data
    except Exception as e:
        logger.error(f"Failed to load state file: {e} (starting fresh)")
        return {}


def _create_devices(
    config: dict, can_bus: ScheiberCanBus, initial_state: dict, logger: logging.Logger
) -> list:
    """
    Create device instances from configuration with initial state.

    Args:
        config: Configuration dictionary
        can_bus: CAN bus instance
        initial_state: Persisted state dictionary (device_key -> device_state)
        logger: Logger instance

    Returns:
        List of device instances
    """
    devices = []
    device_configs = config.get("devices", [])

    for device_config in device_configs:
        device_type = device_config.get("type")
        if device_type == "air_switch":
            identity_hex = str(device_config.get("identity") or "").upper()
            device_id = int(identity_hex, 16) if identity_hex else None
        else:
            device_id = device_config.get("bus_id")  # Changed from "id" to "bus_id"
        segment_id = device_config.get("segment_id", 0)

        if not device_type or device_id is None:
            logger.warning(f"Invalid device config: {device_config}")
            continue

        # Extract device-specific state
        device_route = (
            identity_hex
            if device_type == "air_switch"
            else (f"{device_id}" if segment_id == 0 else f"{device_id}_{segment_id}")
        )
        device_key = f"{device_type}_{device_route}"
        device_state = initial_state.get(device_key, {})

        # Create device based on type
        if device_type == "bloc9":
            # Extract lights and switches configuration
            lights_config = device_config.get("lights", {})
            switches_config = device_config.get("switches", {})
            pulses_config = device_config.get("pulses", {})

            device = Bloc9Device(
                device_id=device_id,
                can_bus=can_bus,
                segment_id=segment_id,
                lights_config=lights_config,
                switches_config=switches_config,
                pulses_config=pulses_config,
                initial_state=device_state,
                logger=logging.getLogger(f"Bloc9.{device_route}"),
            )
            devices.append(device)

            num_lights = len(lights_config)
            num_switches = len(switches_config)
            num_pulses = len(pulses_config)
            logger.info(
                f"Created Bloc9 device: bus_id={device_id}, "
                f"segment_id={segment_id}, "
                f"{num_lights} lights, {num_switches} switches, {num_pulses} pulses"
            )
        elif device_type == "bloc7":
            device = Bloc7Device(
                device_id=device_id,
                can_bus=can_bus,
                config=device_config,
                segment_id=segment_id,
                logger=logging.getLogger(f"Bloc7.{device_route}"),
            )
            devices.append(device)
            logger.info(
                f"Created Bloc7 device: bus_id={device_id}, "
                f"segment_id={segment_id}, "
                f"{len(device.get_sensors())} sensors"
            )
        elif device_type == "source_selector":
            device = SourceSelectorDevice(
                device_id=device_id,
                can_bus=can_bus,
                config=device_config,
                segment_id=segment_id,
                logger=logging.getLogger(f"SourceSelector.{device_route}"),
            )
            devices.append(device)
            logger.info(
                f"Created SourceSelector device: bus_id={device_id}, "
                f"segment_id={segment_id}, "
                f"{len(device.get_sensors())} sensors, "
                f"{len(device.get_generators())} generator controls, "
                f"shore monitoring {'on' if device.shore else 'off'}"
            )
        elif device_type == "air_switch":
            device = AirSwitchDevice(
                device_id=device_id,
                can_bus=can_bus,
                config=device_config,
                segment_id=segment_id,
                logger=logging.getLogger(f"AirSwitch.{device_route}"),
            )
            devices.append(device)
            logger.info(
                f"Created AirSwitch device: identity={identity_hex}, "
                f"{len(device.get_air_switch_buttons())} buttons"
            )
        elif device_type == "gateway":
            device = GatewayDevice(
                device_id=device_id,
                can_bus=can_bus,
                config=device_config,
                segment_id=segment_id,
                logger=logging.getLogger(f"Gateway.{device_route}"),
            )
            devices.append(device)
            logger.info(
                f"Created Gateway device: bus_id={device_id}, "
                f"segment_id={segment_id} (NMEA 2000 relay status)"
            )
        else:
            logger.warning(f"Unknown device type: {device_type}")

    return devices


def _validate_unique_ids(devices: list) -> None:
    """
    Validate that device IDs are unique per device type.

    Args:
        devices: List of device instances

    Raises:
        ValueError: If duplicate device ID found
    """
    seen = set()
    for device in devices:
        key = (device.device_type, device.device_id, device.segment_id)
        if key in seen:
            raise ValueError(
                f"Duplicate device: {device.device_type} bus_id={device.device_id} segment_id={device.segment_id}"
            )
        seen.add(key)
