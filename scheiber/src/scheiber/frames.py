"""
Bus-wide frame families, module types and the decoders that read them.

Everything here reads; nothing builds a frame to send. The knowledge comes
from ``docs/protocol/scheiber-bus.md`` and is tested against the capture
excerpts in ``docs/protocol/captures/``.

An identifier is ``<family, 16 bits> <module type, 8 bits> <low byte>``.
The low byte is ``<marker bit 7> <address bits 6..3> <segment bits 2..0>``
on power and measuring modules; some interfaces (keypad ``1808``, display
``1C00``) do not set the marker.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import can

from .candump import is_remote_frame
from .protocol import decode_route, format_route_slug

# Module types (bits 15..8 of the identifier).
MODULE_TYPE_BLOC7 = 0x05
MODULE_TYPE_BLOC9 = 0x06
MODULE_TYPE_SOURCE_SELECTOR = 0x0B
MODULE_TYPE_CAN_SD_INTERFACE = 0x17
MODULE_TYPE_KEYPAD = 0x18
MODULE_TYPE_AIR_SWITCH_RECEIVER = 0x1A
MODULE_TYPE_DISPLAY = 0x1C
MODULE_TYPE_WIRED_PANEL = 0x1F
MODULE_TYPE_GATEWAY = 0x23

MODULE_TYPES: Dict[int, Dict[str, str]] = {
    MODULE_TYPE_BLOC7: {"key": "bloc7", "label": "Bloc 7"},
    MODULE_TYPE_BLOC9: {"key": "bloc9", "label": "Bloc 9"},
    MODULE_TYPE_SOURCE_SELECTOR: {"key": "source_selector", "label": "source selector"},
    MODULE_TYPE_CAN_SD_INTERFACE: {
        "key": "can_sd_interface",
        "label": "CAN/CAN-SD interface",
    },
    MODULE_TYPE_KEYPAD: {"key": "keypad", "label": "keypad"},
    MODULE_TYPE_AIR_SWITCH_RECEIVER: {
        "key": "air_switch_receiver",
        "label": "AirSwitch receiver",
    },
    MODULE_TYPE_DISPLAY: {"key": "display", "label": "display"},
    MODULE_TYPE_WIRED_PANEL: {"key": "wired_panel", "label": "wired button panel"},
    MODULE_TYPE_GATEWAY: {"key": "gateway", "label": "CAN/NMEA 2000 gateway"},
}

# Frame families (bits 31..16 of the identifier).
FAMILY_HEARTBEAT = 0x0000
FAMILY_SYSTEM_MODE = 0x0002
FAMILY_ISOTP_DATA = 0x0004
FAMILY_ISOTP_FLOW_CONTROL = 0x0006
FAMILY_CLOCK = 0x0008
FAMILY_LEARN_SESSION = 0x000A
FAMILY_LEARN_OPEN = 0x000C
FAMILY_IDENTIFY = 0x000E
FAMILY_DISPLAY_ALARM = 0x0012
FAMILY_MEASUREMENT = 0x0204
FAMILY_MEASUREMENT_RAW = 0x0206
FAMILY_ENGINE_STATE = 0x0214
FAMILY_STATUS_S1_S2 = 0x0216
FAMILY_STATUS_S3_S4 = 0x0218
FAMILY_STATUS_S5_S6 = 0x021A
FAMILY_OUTPUT_COMMAND = 0x0236
FAMILY_SOURCE_SELECTION = 0x0240
FAMILY_SOURCE_SELECT_COMMAND = 0x0242
FAMILY_SOURCE_PHASE = 0x0244
FAMILY_GENERATOR_COMMAND = 0x0246
FAMILY_BUTTON = 0x0400
FAMILY_LAMP = 0x0402
FAMILY_ECHO = 0x0408
FAMILY_LEARN_STEP = 0x040A
FAMILY_BINDINGS_QUERY = 0x040C
FAMILY_BINDINGS_ANSWER = 0x040E
FAMILY_LEARN_POLL = 0x0410
FAMILY_CAN_SD_STATUS = 0x0800
FAMILY_CAN_SD_COMMAND = 0x0802
FAMILY_CAN_SD_REPORT = 0x0804
FAMILY_GATEWAY_SERVICE_POLL = 0x096C
FAMILY_GATEWAY_SERVICE_ANSWER = 0x096E
FAMILY_RELAY_BATTERY = 0x0E60
FAMILY_RELAY_RAW = 0x0E62
FAMILY_RELAY_TANKS = 0x0E64
FAMILY_RELAY_AC = 0x0E66

#: The gateway's streams relayed to NMEA 2000, once a second each.
GATEWAY_RELAY_FAMILIES = (
    FAMILY_RELAY_BATTERY,
    FAMILY_RELAY_RAW,
    FAMILY_RELAY_TANKS,
    FAMILY_RELAY_AC,
)

FAMILY_NAMES: Dict[int, str] = {
    FAMILY_HEARTBEAT: "heartbeat",
    FAMILY_SYSTEM_MODE: "system_mode",
    FAMILY_ISOTP_DATA: "isotp_data",
    FAMILY_ISOTP_FLOW_CONTROL: "isotp_flow_control",
    FAMILY_CLOCK: "clock",
    FAMILY_LEARN_SESSION: "learn_session",
    FAMILY_LEARN_OPEN: "learn_open",
    FAMILY_IDENTIFY: "identify",
    FAMILY_DISPLAY_ALARM: "display_alarm",
    FAMILY_MEASUREMENT: "measurement",
    FAMILY_MEASUREMENT_RAW: "measurement_raw",
    FAMILY_ENGINE_STATE: "engine_state",
    FAMILY_STATUS_S1_S2: "status_s1_s2",
    FAMILY_STATUS_S3_S4: "status_s3_s4",
    FAMILY_STATUS_S5_S6: "status_s5_s6",
    FAMILY_OUTPUT_COMMAND: "output_command",
    FAMILY_SOURCE_SELECTION: "source_selection",
    FAMILY_SOURCE_SELECT_COMMAND: "source_select_command",
    FAMILY_SOURCE_PHASE: "source_phase",
    FAMILY_GENERATOR_COMMAND: "generator_command",
    FAMILY_BUTTON: "button",
    FAMILY_LAMP: "lamp",
    FAMILY_ECHO: "echo",
    FAMILY_LEARN_STEP: "learn_step",
    FAMILY_BINDINGS_QUERY: "bindings_query",
    FAMILY_BINDINGS_ANSWER: "bindings_answer",
    FAMILY_LEARN_POLL: "learn_poll",
    FAMILY_CAN_SD_STATUS: "can_sd_status",
    FAMILY_CAN_SD_COMMAND: "can_sd_command",
    FAMILY_CAN_SD_REPORT: "can_sd_report",
    FAMILY_GATEWAY_SERVICE_POLL: "gateway_service_poll",
    FAMILY_GATEWAY_SERVICE_ANSWER: "gateway_service_answer",
    FAMILY_RELAY_BATTERY: "relay_battery",
    FAMILY_RELAY_RAW: "relay_raw",
    FAMILY_RELAY_TANKS: "relay_tanks",
    FAMILY_RELAY_AC: "relay_ac",
}

#: Lamp frames: the button a lamp nibble stands for is its position plus two.
#: Nibbles are read low nibble first from byte 2 on (measured against
#: keypad buttons 2 and 10 and display page 1, button 2).
LAMP_BUTTON_OFFSET = 2
LAMP_LIT = 0x2
LAMP_DARK = 0x1

#: Echo frames: last byte names the kind of surface that was pressed.
ECHO_SOURCE_WIRED = 0x01
ECHO_SOURCE_AIR_SWITCH = 0x03
ECHO_SOURCES = {ECHO_SOURCE_WIRED: "wired", ECHO_SOURCE_AIR_SWITCH: "air_switch"}

#: Button byte: bit 7 is set while the button is pressed.
BUTTON_PRESSED_BIT = 0x80
BUTTON_INDEX_MASK = 0x7F

#: Supply voltage of a Bloc 9 (``0204``): one big-endian word in 0.1 V
#: (``00F5`` = 24.5 V).
SUPPLY_VOLTAGE_SCALE = 0.1


def split_identifier(arbitration_id: int) -> Dict[str, int]:
    """Split an identifier into family, module type and low byte."""
    return {
        "family": (arbitration_id >> 16) & 0xFFFF,
        "module_type": (arbitration_id >> 8) & 0xFF,
        "low_byte": arbitration_id & 0xFF,
    }


def module_type_key(module_type: int) -> Optional[str]:
    """Return the module type's key (``bloc9``, ``gateway``, ...) or None."""
    entry = MODULE_TYPES.get(module_type)
    return entry["key"] if entry else None


def classify_frame(arbitration_id: int) -> Optional[Dict[str, Any]]:
    """
    Classify an identifier by family and module type, without its payload.

    Returns None for an identifier whose family is not in the reference, and
    for one naming a module type the reference does not know unless it is a
    broadcast (low 16 bits zero, as the clock ``00080000``).
    """
    parts = split_identifier(arbitration_id)
    family_name = FAMILY_NAMES.get(parts["family"])
    if family_name is None:
        return None

    module = MODULE_TYPES.get(parts["module_type"])
    if module is None and (arbitration_id & 0xFFFF) != 0:
        return None
    route = decode_route(arbitration_id)
    return {
        "arbitration_id": f"0x{arbitration_id:08X}",
        "family": f"0x{parts['family']:04X}",
        "family_name": family_name,
        "module_type": f"0x{parts['module_type']:02X}",
        "module_key": module["key"] if module else None,
        "module_label": module["label"] if module else None,
        "route_slug": (
            format_route_slug(route["bus_id"], route["segment_id"])
            if route is not None
            else None
        ),
    }


def describe_frame(arbitration_id: int) -> str:
    """Return a short human description of an identifier for log lines."""
    classified = classify_frame(arbitration_id)
    if classified is None:
        return f"0x{arbitration_id:08X}"
    who = classified["module_label"] or f"type {classified['module_type']}"
    route = f" #{classified['route_slug']}" if classified["route_slug"] else ""
    return (
        f"{classified['family_name']} ({classified['family']}) of {who}{route} "
        f"0x{arbitration_id:08X}"
    )


def _family_of(msg: can.Message) -> int:
    return (msg.arbitration_id >> 16) & 0xFFFF


def decode_heartbeat(msg: can.Message) -> Optional[Dict[str, Any]]:
    """
    Decode a heartbeat (family ``0000``): ``08 vv xx xx xx``.

    Byte 1 is the module's generation; bytes 2-4 stay constant until the
    module's configuration changes. Bytes 1-4 together are reported as the
    configuration signature.
    """
    if is_remote_frame(msg) or _family_of(msg) != FAMILY_HEARTBEAT:
        return None
    data = bytes(msg.data)
    if len(data) < 5:
        return None
    return {
        "generation": data[1],
        "signature": data[1:5].hex().upper(),
        "configuration": data[2:5].hex().upper(),
    }


def decode_supply_voltage(msg: can.Message) -> Optional[float]:
    """Decode a Bloc 9's supply voltage (family ``0204``, two bytes, 0.1 V)."""
    if is_remote_frame(msg) or _family_of(msg) != FAMILY_MEASUREMENT:
        return None
    data = bytes(msg.data)
    if len(data) < 2:
        return None
    return round(int.from_bytes(data[0:2], "big") * SUPPLY_VOLTAGE_SCALE, 1)


def decode_lamp_frame(msg: can.Message) -> Optional[Dict[str, Any]]:
    """
    Decode a lamp frame (family ``0402``, to a surface).

    ``<page> FF`` and twelve nibbles; the one that is not zero names the
    button (its position plus two) and whether its function went on (``2``,
    lit) or off (``1``, dark). The frame's low 16 bits name the surface, so
    ``04021808`` goes to the keypad ``04001808``.
    """
    if is_remote_frame(msg) or _family_of(msg) != FAMILY_LAMP:
        return None
    data = bytes(msg.data)
    if len(data) != 8 or data[1] != 0xFF:
        return None

    lamps: List[Dict[str, Any]] = []
    for byte_index, byte in enumerate(data[2:8]):
        for half, value in enumerate((byte & 0x0F, byte >> 4)):
            if value == 0:
                continue
            position = byte_index * 2 + half
            lamps.append(
                {
                    "button": position + LAMP_BUTTON_OFFSET,
                    "value": value,
                    "lit": value == LAMP_LIT,
                }
            )

    surface_id = (FAMILY_BUTTON << 16) | (msg.arbitration_id & 0xFFFF)
    first = lamps[0] if len(lamps) == 1 else None
    return {
        "kind": "lamp",
        "arbitration_id": f"0x{msg.arbitration_id:08X}",
        "surface_id": f"0x{surface_id:08X}",
        "surface_label": _surface_label(msg.arbitration_id & 0xFFFF),
        "page": data[0],
        "button": first["button"] if first else None,
        "lit": first["lit"] if first else None,
        "lamps": lamps,
        "data_hex": data.hex().upper(),
    }


def decode_echo_frame(msg: can.Message) -> Optional[Dict[str, Any]]:
    """
    Decode an echo (family ``0408``, from the module that acted on a press).

    ``<surface, 4 bytes> <button | 80> <01 wired | 03 AirSwitch>``. A module
    sends it only when the press switched one of its outputs **on**; a press
    that switched an output off is silent, so a press without an echo is
    not evidence of an unbound button.
    """
    if is_remote_frame(msg) or _family_of(msg) != FAMILY_ECHO:
        return None
    data = bytes(msg.data)
    if len(data) != 6:
        return None

    route = decode_route(msg.arbitration_id)
    module_type = (msg.arbitration_id >> 8) & 0xFF
    source = ECHO_SOURCES.get(data[5])
    surface = data[0:4]
    result: Dict[str, Any] = {
        "kind": "echo",
        "arbitration_id": f"0x{msg.arbitration_id:08X}",
        "module_key": module_type_key(module_type),
        "route_slug": (
            format_route_slug(route["bus_id"], route["segment_id"]) if route else None
        ),
        "bus_id": route["bus_id"] if route else None,
        "segment_id": route["segment_id"] if route else None,
        "surface_hex": surface.hex().upper(),
        "button": data[4] & BUTTON_INDEX_MASK,
        "source": source,
        "source_byte": data[5],
        "data_hex": data.hex().upper(),
    }
    if source == "air_switch":
        result["identity_hex"] = surface[1:4].hex().upper()
    return result


def decode_display_alarm(msg: can.Message) -> Optional[Dict[str, Any]]:
    """
    Decode a display alarm (family ``0012``, from the display).

    ``<06|07> 00 <01 raised | 00 cleared> 02 <code, u16 LE> ...``. What the
    code means is a hypothesis (a tank read empty); decode and log only.
    """
    if is_remote_frame(msg) or _family_of(msg) != FAMILY_DISPLAY_ALARM:
        return None
    data = bytes(msg.data)
    if len(data) < 6:
        return None
    return {
        "kind": "display_alarm",
        "raised": data[2] == 0x01,
        "code": int.from_bytes(data[4:6], "little"),
        "data_hex": data.hex().upper(),
    }


def decode_clock(msg: can.Message) -> Optional[Dict[str, int]]:
    """Decode the bus clock (``00080000``): ``YY MM DD DOW HH MM SS``."""
    if is_remote_frame(msg) or _family_of(msg) != FAMILY_CLOCK:
        return None
    data = bytes(msg.data)
    if len(data) < 7:
        return None
    return {
        "year": 2000 + data[0],
        "month": data[1],
        "day": data[2],
        "weekday": data[3],
        "hour": data[4],
        "minute": data[5],
        "second": data[6],
    }


def _surface_label(low16: int) -> str:
    module = MODULE_TYPES.get((low16 >> 8) & 0xFF)
    return module["label"] if module else f"surface 0x{low16:04X}"
