"""Scheiber SourceSelector monitoring and generator-control device."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from .base_device import ScheiberCanDevice
from .bloc7 import SENSOR_TYPES, SensorOutput, ValueConfig, create_sensor_output
from .diagnostics import ConfigurationSignature
from .generator import FREQUENCY_MAX_HZ, FREQUENCY_MIN_HZ, GeneratorControl
from .matchers import Matcher
from .protocol import (
    SOURCE_SELECTOR_AC_PREFIX,
    SOURCE_SELECTOR_SELECT_COMMAND_PREFIX,
    SOURCE_SELECTOR_SELECTION_CHANGING,
    SOURCE_SELECTOR_SELECTION_PREFIX,
    SOURCE_SELECTOR_STATUS_PREFIX,
    build_address_byte,
)

logger = logging.getLogger(__name__)


class ShoreMonitor:
    """
    Built-in voltage and frequency sensors for the selector's shore input.

    The AC measurement frame ``0x02040Bxx`` carries four big-endian words:
    generator volts, generator hertz, shore volts, shore hertz. The first two
    belong to :class:`GeneratorControl`; this class decodes the last two.
    Reporting only, it never sends.
    """

    def __init__(
        self,
        device_id: int,
        name: str,
        entity_id: str,
        segment_id: int = 0,
        logger: Optional[logging.Logger] = None,
    ):
        self.name = name
        self.entity_id = entity_id
        self.logger = logger or logging.getLogger(f"{__name__}.{entity_id}")
        self.ac_measurement_id = SOURCE_SELECTOR_AC_PREFIX | build_address_byte(
            device_id, segment_id
        )

        matcher = Matcher(pattern=self.ac_measurement_id, mask=0xFFFFFFFF)
        big16 = {"bit_length": 16, "endian": "big", "scale": 1.0}
        self.voltage_sensor = create_sensor_output(
            "voltage",
            f"{name} voltage",
            f"{entity_id}_voltage",
            matcher,
            ValueConfig(start_byte=4, **big16),
        )
        self.frequency_sensor = create_sensor_output(
            "frequency",
            f"{name} frequency",
            f"{entity_id}_frequency",
            matcher,
            ValueConfig(start_byte=6, **big16),
        )

    def get_matchers(self) -> List[Matcher]:
        return [self.voltage_sensor.matcher]

    def get_sensors(self) -> List[SensorOutput]:
        return [self.voltage_sensor, self.frequency_sensor]

    def process_message(self, msg: Any) -> bool:
        """Decode the shore half of an AC measurement frame."""
        if msg.arbitration_id != self.ac_measurement_id:
            return False
        data = bytes(msg.data)
        if len(data) < 8:
            self.logger.warning(
                f"Short AC measurement frame from source selector: {data.hex()}"
            )
            return True
        voltage = float(int.from_bytes(data[4:6], "big"))
        frequency = float(int.from_bytes(data[6:8], "big"))
        if frequency != 0.0 and not (FREQUENCY_MIN_HZ <= frequency <= FREQUENCY_MAX_HZ):
            self.logger.debug(f"Ignoring shore frequency transient {frequency} Hz")
            return True
        self.voltage_sensor.set_value(round(voltage, 2))
        self.frequency_sensor.set_value(round(frequency, 2))
        return True


class SourceSelectorDevice(ScheiberCanDevice):
    """SourceSelector sensor container with optional generator control.

    Source selectors switch high-power AC sources. By default this class
    exposes measurements only and has no command-sending API. When the
    configuration carries a ``generator`` section the node is the one wired to
    the generator's remote start/stop lines, and a :class:`GeneratorControl`
    is attached that can send the start and stop command frames (unless the
    section says ``control: false``). A ``shore`` section adds the shore
    input's voltage and frequency through a :class:`ShoreMonitor`.

    The node's source selection (``0x02400Bxx``) is logged and nothing more:
    its meaning rests on two observations. The select command
    (``0x02420Bxx``) is never sent.
    """

    def __init__(
        self,
        device_id: int,
        can_bus: Any,
        config: Dict[str, Any],
        segment_id: int = 0,
        logger=None,
    ):
        super().__init__(
            device_id, "source_selector", can_bus, segment_id=segment_id, logger=logger
        )
        self._sensors: List[SensorOutput] = []
        self._generator: Optional[GeneratorControl] = None
        self._shore: Optional[ShoreMonitor] = None
        self._selection: Optional[int] = None
        address = build_address_byte(device_id, segment_id)
        self.selection_id = SOURCE_SELECTOR_SELECTION_PREFIX | address
        self.select_command_id = SOURCE_SELECTOR_SELECT_COMMAND_PREFIX | address
        self.heartbeat_id = SOURCE_SELECTOR_STATUS_PREFIX | address
        self.configuration_signature = ConfigurationSignature(
            "source_selector",
            self.route_slug,
            f"SourceSelector {self.route_slug}",
            logger=self.logger,
        )

        for sensor_config in config.get("sensors", []) or []:
            sensor_type = sensor_config.get("sensor_type", "voltage")
            if sensor_type not in SENSOR_TYPES:
                raise ValueError(
                    f"Unsupported SourceSelector sensor_type: {sensor_type}"
                )
            matcher = Matcher(**sensor_config["matcher"])
            value_config = ValueConfig(**sensor_config["value_config"])
            entity_id = sensor_config.get(
                "entity_id", sensor_config["name"].lower().replace(" ", "_")
            )
            self._sensors.append(
                create_sensor_output(
                    sensor_type,
                    sensor_config["name"],
                    entity_id,
                    matcher,
                    value_config,
                )
            )

        generator_config = config.get("generator")
        if generator_config:
            name = generator_config.get("name") or "Generator"
            entity_id = generator_config.get("entity_id") or name.lower().replace(
                " ", "_"
            )
            self._generator = GeneratorControl(
                device_id=device_id,
                segment_id=segment_id,
                name=name,
                entity_id=entity_id,
                send_message_func=self._send_can_message,
                logger=self.logger.getChild("generator"),
                control_enabled=generator_config.get("control", True) is not False,
            )

        shore_config = config.get("shore")
        if shore_config:
            name = shore_config.get("name") or "Shore power"
            entity_id = shore_config.get("entity_id") or name.lower().replace(" ", "_")
            self._shore = ShoreMonitor(
                device_id=device_id,
                segment_id=segment_id,
                name=name,
                entity_id=entity_id,
                logger=self.logger.getChild("shore"),
            )

    def _send_can_message(self, arbitration_id: int, data: bytes) -> None:
        """Route generator commands through the bus wrapper (honours read_only)."""
        self.can_bus.send_message(arbitration_id, data)

    def get_matchers(self) -> List[Matcher]:
        """Return all matchers from configured sensors and the generator control."""
        matchers = [sensor.matcher for sensor in self._sensors]
        if self._generator is not None:
            matchers.extend(self._generator.get_matchers())
        if self._shore is not None:
            matchers.extend(self._shore.get_matchers())
        if self._generator is not None or self._shore is not None:
            matchers.extend(
                Matcher(pattern=arbitration_id, mask=0xFFFFFFFF)
                for arbitration_id in (self.selection_id, self.select_command_id)
            )
        matchers.append(Matcher(pattern=self.heartbeat_id, mask=0xFFFFFFFF))
        return matchers

    def get_sensors(self) -> List[SensorOutput]:
        """Return configured sensors plus the generator's built-in measurements."""
        sensors = list(self._sensors)
        if self._generator is not None:
            sensors.extend(self._generator.get_sensors())
        if self._shore is not None:
            sensors.extend(self._shore.get_sensors())
        return sensors

    def get_diagnostic_sensors(self) -> List:
        """Return the configuration signature."""
        return [self.configuration_signature]

    def get_generators(self) -> List[GeneratorControl]:
        """Return the generator control when this node drives a generator."""
        return [self._generator] if self._generator is not None else []

    @property
    def generator(self) -> Optional[GeneratorControl]:
        return self._generator

    @property
    def shore(self) -> Optional[ShoreMonitor]:
        return self._shore

    @property
    def selection(self) -> Optional[int]:
        """Raw source-selection byte last reported by the node, if any."""
        return self._selection

    def process_message(self, msg: Any):
        """Process an incoming CAN message by checking all configured sensors."""
        if msg.arbitration_id == self.heartbeat_id:
            self.configuration_signature.process_heartbeat(msg)
            return
        for sensor in self._sensors:
            sensor.process_message(msg)
        if self._generator is not None:
            self._generator.process_message(msg)
        if self._shore is not None:
            self._shore.process_message(msg)
        if msg.arbitration_id == self.selection_id and len(msg.data) > 0:
            self._selection = msg.data[0]
            what = (
                "changing over"
                if self._selection == SOURCE_SELECTOR_SELECTION_CHANGING
                else "selected"
            )
            self.logger.info(
                f"Source selection 0x{self._selection:02X} ({what}) reported by node"
            )
        elif msg.arbitration_id == self.select_command_id and len(msg.data) > 0:
            self.logger.info(
                f"Source select command 0x{msg.data[0]:02X} seen on bus "
                f"(not sent by this add-on)"
            )

    def restore_from_state(self, state: Dict[str, Any]) -> None:
        """Restore sensor values from persisted state."""
        for sensor in self.get_sensors():
            sensor_key = sensor.entity_id
            if sensor_key in state:
                sensor.value = state[sensor_key]
                self.logger.debug(f"Restored {sensor.name} = {sensor.value}")

    def store_to_state(self) -> Dict[str, Any]:
        """Store current sensor values for persistence."""
        state = {}
        for sensor in self.get_sensors():
            if sensor.value is not None:
                state[sensor.entity_id] = sensor.value
        return state
