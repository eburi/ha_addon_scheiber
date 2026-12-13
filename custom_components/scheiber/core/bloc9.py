"""
Bloc9 device implementation.

Manages 6 dimmable light outputs (S1-S6) using the Bloc9 CAN protocol.
"""

import logging
import time
from typing import Any, Dict, List, Optional

import can

from .base_device import ScheiberCanDevice
from .candump import is_remote_frame
from .diagnostics import ConfigurationSignature, supply_voltage_value
from .discovery import build_bloc9_address_byte
from .frames import FAMILY_MEASUREMENT, decode_supply_voltage
from .light import DimmableLight
from .matchers import Matcher
from .pulse import PulseOutput
from .switch import Switch


class Bloc9Device(ScheiberCanDevice):
    """
    Bloc9 device with 6 dimmable light outputs (S1-S6).

    CAN Protocol:
    - Command ID: 0x02360600 | ((device_id << 3) | 0x80)
    - Data format: [switch_nr, mode_byte, 0x00, brightness_byte]
    - Mode byte: 0x00=OFF, 0x01=ON, 0x11=PWM dimming
    - Switch numbers: 0-5 (for S1-S6)

    Dimming threshold:
    - Brightness 0-2: OFF (no PWM)
    - Brightness 3-252: PWM dimming
    - Brightness 253-255: Full ON (no PWM)
    """

    # Dimming threshold (prevent LED flickering at extremes)
    DIMMING_THRESHOLD = 2

    def __init__(
        self,
        device_id: int,
        can_bus,
        segment_id: int = 0,
        lights_config: Optional[Dict[str, Dict[str, Any]]] = None,
        switches_config: Optional[Dict[str, Dict[str, Any]]] = None,
        pulses_config: Optional[Dict[str, Dict[str, Any]]] = None,
        initial_state: Optional[Dict[str, Any]] = None,
        logger: Optional[logging.Logger] = None,
    ):
        """
        Initialize Bloc9 device.

        Args:
            device_id: Device bus ID
            segment_id: Segment ID (0 = local/native)
            can_bus: ScheiberCanBus instance
            lights_config: Dict mapping output names (s1-s6) to light config
            switches_config: Dict mapping output names (s1-s6) to switch config
            pulses_config: Dict mapping output names (s1-s6) to pulse config
            initial_state: Previously persisted state dictionary (outputs -> state)
            logger: Optional logger
        """
        super().__init__(device_id, "bloc9", can_bus, segment_id, logger)

        # Extract persisted state for outputs
        self._initial_state = initial_state or {}

        # Track all outputs (mix of switches and lights)
        self.switches: List[Switch] = []
        self.lights: List[DimmableLight] = []
        self.pulses: List[PulseOutput] = []

        # Map output names to switch numbers
        output_map = {f"s{i+1}": i for i in range(6)}

        # Matcher-to-output mapping for direct dispatch
        # Will be built by get_matchers() when called
        self._matcher_to_outputs: Dict[int, List] = {}

        # Create lights for configured outputs
        if lights_config:
            for output_name, config in lights_config.items():
                switch_nr = output_map.get(output_name.lower())
                if switch_nr is None:
                    self.logger.warning(f"Invalid output name: {output_name}")
                    continue

                name = config.get("name", output_name)
                entity_id = config.get("entity_id", name.lower().replace(" ", "_"))

                # Get persisted state for this output
                # Try entity_id first (new format), fall back to output_name (old format s1-s6)
                output_state = self._initial_state.get(entity_id)
                if output_state is None:
                    output_state = self._initial_state.get(output_name, {})
                    if output_state:
                        self.logger.debug(
                            f"Using legacy state key '{output_name}' for {entity_id}"
                        )
                else:
                    output_state = output_state or {}
                persisted_brightness = output_state.get("brightness")
                persisted_state = output_state.get("state")

                # Config-based initial_brightness (DANGEROUS - sends CAN on startup)
                config_brightness = config.get("initial_brightness")

                light = DimmableLight(
                    device_id=device_id,
                    switch_nr=switch_nr,
                    name=name,
                    entity_id=entity_id,
                    send_command_func=self._send_switch_command,
                    segment_id=segment_id,
                    logger=logging.getLogger(f"Bloc9.{self.route_slug}.{output_name}"),
                )

                # Initialize with persisted state (no CAN command sent)
                if persisted_brightness is not None:
                    light._brightness = persisted_brightness
                    light._state = (
                        persisted_state
                        if persisted_state is not None
                        else (persisted_brightness > 0)
                    )
                    self.logger.info(
                        f"Initialized {name} from persisted state: brightness={persisted_brightness}, state={light._state}"
                    )
                # Fallback to config-based initial brightness (DANGEROUS - will send CAN)
                elif config_brightness is not None:
                    self.logger.warning(
                        f"Using config initial_brightness={config_brightness} for {name} "
                        f"(this will send CAN command on startup)"
                    )
                    light._brightness = config_brightness
                    light._state = config_brightness > 0
                else:
                    self.logger.debug(f"Initialized {name} with default state: OFF")

                self.lights.append(light)

        # Create switches for configured outputs
        if switches_config:
            for output_name, config in switches_config.items():
                switch_nr = output_map.get(output_name.lower())
                if switch_nr is None:
                    self.logger.warning(f"Invalid output name: {output_name}")
                    continue

                name = config.get("name", output_name)
                entity_id = config.get("entity_id", name.lower().replace(" ", "_"))

                # Get persisted state for this output
                # Try entity_id first (new format), fall back to output_name (old format s1-s6)
                output_state = self._initial_state.get(entity_id)
                if output_state is None:
                    output_state = self._initial_state.get(output_name, {})
                    if output_state:
                        self.logger.debug(
                            f"Using legacy state key '{output_name}' for {entity_id}"
                        )
                else:
                    output_state = output_state or {}
                persisted_state = output_state.get("state")

                switch = Switch(
                    device_id=device_id,
                    switch_nr=switch_nr,
                    name=name,
                    entity_id=entity_id,
                    send_command_func=self._send_switch_command,
                    segment_id=segment_id,
                    logger=logging.getLogger(f"Bloc9.{self.route_slug}.{output_name}"),
                )

                # Initialize with persisted state (no CAN command sent)
                if persisted_state is not None:
                    switch._state = persisted_state
                    self.logger.info(
                        f"Initialized {name} from persisted state: state={persisted_state}"
                    )
                else:
                    self.logger.debug(f"Initialized {name} with default state: OFF")

                self.switches.append(switch)

        if pulses_config:
            for output_name, config in pulses_config.items():
                switch_nr = output_map.get(output_name.lower())
                if switch_nr is None:
                    self.logger.warning(f"Invalid output name: {output_name}")
                    continue

                name = config.get("name", output_name)
                entity_id = config.get("entity_id", name.lower().replace(" ", "_"))
                pulse = PulseOutput(
                    device_id=device_id,
                    switch_nr=switch_nr,
                    name=name,
                    entity_id=entity_id,
                    send_command_func=self._send_switch_command,
                    segment_id=segment_id,
                    logger=logging.getLogger(f"Bloc9.{self.route_slug}.{output_name}"),
                )
                self.pulses.append(pulse)

        self._stale_recovery_observers: List = []

        # Diagnostics every Bloc9 reports without configuration
        label = f"Bloc9 {self.route_slug}"
        self.supply_voltage = supply_voltage_value("bloc9", self.route_slug, label)
        self.configuration_signature = ConfigurationSignature(
            "bloc9", self.route_slug, label, logger=self.logger
        )
        self.supply_voltage_id = (FAMILY_MEASUREMENT << 16) | 0x0600
        self.supply_voltage_id |= build_bloc9_address_byte(
            self.device_id, self.segment_id
        )

        # Build matcher-to-outputs mapping for message dispatch
        self.get_matchers()

    def get_matchers(self) -> List[Matcher]:
        """
        Return all matchers for Bloc9 messages.

        Delegates to individual lights and switches to get their matchers,
        builds a mapping from matcher pattern to outputs for direct dispatch,
        then adds heartbeat and command echo matchers.
        """
        matchers = []
        self._matcher_to_outputs = {}  # Clear and rebuild

        # Collect matchers from all lights
        for light in self.lights:
            for matcher in light.get_matchers():
                pattern = matcher.pattern
                if pattern not in self._matcher_to_outputs:
                    self._matcher_to_outputs[pattern] = []
                    matchers.append(matcher)
                self._matcher_to_outputs[pattern].append(light)

        # Collect matchers from all switches
        for switch in self.switches:
            for matcher in switch.get_matchers():
                pattern = matcher.pattern
                if pattern not in self._matcher_to_outputs:
                    self._matcher_to_outputs[pattern] = []
                    matchers.append(matcher)
                self._matcher_to_outputs[pattern].append(switch)

        for pulse in self.pulses:
            for matcher in pulse.get_matchers():
                pattern = matcher.pattern
                if pattern not in self._matcher_to_outputs:
                    self._matcher_to_outputs[pattern] = []
                    matchers.append(matcher)
                self._matcher_to_outputs[pattern].append(pulse)

        # Add heartbeat matcher (low-priority status)
        heartbeat_pattern = 0x00000600 | build_bloc9_address_byte(
            self.device_id, self.segment_id
        )
        matchers.append(Matcher(pattern=heartbeat_pattern, mask=0xFFFFFFFF))

        # Add command matcher (identify our own commands as known, not "unknown")
        command_id = 0x02360600 | build_bloc9_address_byte(
            self.device_id, self.segment_id
        )
        matchers.append(Matcher(pattern=command_id, mask=0xFFFFFFFF))

        # Add supply voltage matcher (0x0204, the module's own supply)
        matchers.append(Matcher(pattern=self.supply_voltage_id, mask=0xFFFFFFFF))

        return matchers

    def process_message(self, msg: can.Message) -> None:
        """
        Process incoming CAN message.

        Dispatches to outputs based on matcher-to-output mapping.

        Args:
            msg: CAN message
        """
        # A remote frame asks for a frame; it carries no data to decode.
        if is_remote_frame(msg):
            return

        # Check if this is heartbeat (low-priority status)
        heartbeat_pattern = 0x00000600 | build_bloc9_address_byte(
            self.device_id, self.segment_id
        )
        if msg.arbitration_id == heartbeat_pattern:
            self._process_status(msg)
            return

        # Check if this is command echo (ignore)
        command_id = 0x02360600 | build_bloc9_address_byte(
            self.device_id, self.segment_id
        )
        if msg.arbitration_id == command_id:
            return

        if msg.arbitration_id == self.supply_voltage_id:
            voltage = decode_supply_voltage(msg)
            if voltage is not None:
                self.supply_voltage.set_value(voltage)
            return

        # Direct dispatch: look up outputs by arbitration ID
        outputs = self._matcher_to_outputs.get(msg.arbitration_id, [])
        if outputs:
            self._process_switch_change(msg, outputs)
        else:
            self.logger.debug(
                f"No outputs for arbitration_id 0x{msg.arbitration_id:08X}"
            )

    def _check_stale_recovery(self) -> None:
        """Expire stale-setpoint reports on all outputs of this device."""
        recovered = False
        for output in (*self.lights, *self.switches, *self.pulses):
            try:
                recovered = output.check_stale_recovery() or recovered
            except Exception as e:  # pragma: no cover - defensive
                self.logger.error(f"Stale recovery check failed for {output}: {e}")
        if recovered:
            # A recovered output goes silent: its real state is not known
            # until the module is asked again.
            for callback in list(self._stale_recovery_observers):
                try:
                    callback(self)
                except Exception as e:
                    self.logger.error(f"Error in stale recovery observer: {e}")

    def subscribe_stale_recovery(self, callback) -> None:
        """Call callback(device) when an output of this device leaves stale."""
        if callback not in self._stale_recovery_observers:
            self._stale_recovery_observers.append(callback)

    def _check_load_release(self) -> None:
        """Release sensed loads whose load bit has stayed clear."""
        for output in (*self.lights, *self.switches, *self.pulses):
            try:
                output.check_load_release()
            except Exception as e:  # pragma: no cover - defensive
                self.logger.error(f"Load release check failed for {output}: {e}")

    def get_stale_outputs(self) -> List[str]:
        """Return entity IDs of outputs currently reporting a stale setpoint."""
        return [
            output.entity_id
            for output in (*self.lights, *self.switches, *self.pulses)
            if output.is_stale()
        ]

    def _process_switch_change(self, msg: can.Message, outputs: List) -> None:
        """
        Process switch state change message and dispatch to matched outputs.

        Uses direct dispatch: each output processes the CAN message itself.
        """
        if len(msg.data) < 8:
            self.logger.warning(
                f"Switch change message too short: {len(msg.data)} bytes, expected 8"
            )
            return

        # Log the actual CAN message being processed
        self.logger.debug(
            f"Processing state change: ID=0x{msg.arbitration_id:08X} Data={msg.data.hex()}"
        )

        # Direct dispatch: each output knows how to process the message
        for output in outputs:
            output.process_matching_message(msg)

    def _process_status(self, msg: can.Message) -> None:
        """
        Process low-priority status message (heartbeat).

        This message is periodic and doesn't contain state changes.
        Use it to publish device info to MQTT.
        """
        self.configuration_signature.process_heartbeat(msg)

        # The heartbeat is the only reliable periodic signal from a Bloc9: output
        # status frames are sent on change only, so a recovered output goes silent
        # rather than announcing itself. Use this ~1 Hz tick to expire stale reports.
        self._check_stale_recovery()
        # The same tick releases a sensed load: a chattering load bit must stay
        # clear for a while before the load is reported gone.
        self._check_load_release()

        # Build output info dict - include all 6 outputs
        outputs = {}

        # Initialize all as unknown
        for i in range(1, 7):
            outputs[f"s{i}"] = "unknown"

        # Fill in configured lights
        for light in self.lights:
            output_name = f"s{light.switch_nr + 1}"
            outputs[output_name] = light.name

        # Fill in configured switches
        for switch in self.switches:
            output_name = f"s{switch.switch_nr + 1}"
            outputs[output_name] = switch.name

        for pulse in self.pulses:
            output_name = f"s{pulse.switch_nr + 1}"
            outputs[output_name] = pulse.name

        # Notify observers with device info
        device_info = {
            "device_type": "bloc9",
            "bus_id": self.device_id,
            "segment_id": self.segment_id,
            "route_slug": self.route_slug,
            "outputs": outputs,
        }
        self._notify_observers({"device_info": device_info})

    def _send_switch_command(
        self, switch_nr: int, state: bool, brightness: Optional[int] = None
    ) -> None:
        """
        Send switch command via CAN bus.

        Args:
            switch_nr: Switch number (0-5)
            state: Desired state
            brightness: Desired brightness (0-255)
        """
        # Construct CAN ID
        can_id = 0x02360600 | build_bloc9_address_byte(self.device_id, self.segment_id)

        # Determine brightness
        brightness = brightness if brightness is not None else (255 if state else 0)

        # Apply dimming threshold logic
        if brightness <= self.DIMMING_THRESHOLD:
            # Low brightness = OFF (no PWM)
            data = bytes([switch_nr, 0x00, 0x00, 0x00])
            self.logger.debug(f"S{switch_nr+1} -> OFF (brightness={brightness})")
        elif brightness >= (255 - self.DIMMING_THRESHOLD):
            # High brightness = full ON (no PWM)
            data = bytes([switch_nr, 0x01, 0x00, 0x00])
            self.logger.debug(f"S{switch_nr+1} -> ON (brightness={brightness})")
        else:
            # Middle range = PWM dimming
            brightness_byte = max(1, min(254, brightness))
            data = bytes([switch_nr, 0x11, 0x00, brightness_byte])
            self.logger.debug(f"S{switch_nr+1} -> PWM brightness={brightness_byte}")

        # Send via CAN bus
        try:
            self.can_bus.send_message(can_id, data)
        except Exception as e:
            self.logger.error(f"Failed to send command: {e}")

    def get_lights(self) -> List[DimmableLight]:
        """Return list of all lights (S1-S6)."""
        return self.lights

    def get_switches(self) -> List[Switch]:
        """Return list of all switches."""
        return self.switches

    def get_pulses(self) -> List[PulseOutput]:
        """Return list of all pulse outputs."""
        return self.pulses

    def get_diagnostic_sensors(self) -> List:
        """Return the supply voltage and the configuration signature."""
        return [self.supply_voltage, self.configuration_signature]

    def restore_from_state(self, state: Dict[str, Any]) -> None:
        """
        Restore device state from persisted data.

        NOTE: This method is now deprecated since state is loaded BEFORE device creation.
        Kept for backward compatibility.

        Delegates to individual lights and switches.

        Args:
            state: Dictionary with output states keyed by entity_id
        """
        # Restore lights
        for light in self.lights:
            if light.entity_id in state:
                light.restore_from_state(state[light.entity_id])
                self.logger.debug(f"Restored light {light.entity_id}")

        # Restore switches
        for switch in self.switches:
            if switch.entity_id in state:
                switch.restore_from_state(state[switch.entity_id])
                self.logger.debug(f"Restored switch {switch.entity_id}")

    def store_to_state(self) -> Dict[str, Any]:
        """
        Return current state for persistence.

        Delegates to individual lights and switches.

        Returns:
            Dictionary with output states keyed by entity_id
        """
        state = {}

        # Store lights
        for light in self.lights:
            state[light.entity_id] = light.store_to_state()

        # Store switches
        for switch in self.switches:
            state[switch.entity_id] = switch.store_to_state()

        return state
