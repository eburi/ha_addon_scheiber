"""
Decode a Bloc 9 configuration image (1194 bytes), as far as it is known.

The image is what a Bloc 9 answers to a read of identifier 0000
(docs/protocol/scheiber-bus.md, section 6):

    50    6 x 4   per output: 08 <kind> 00 0A
    74    1       number of bindings
    75    N x 8   binding: <surface u32 LE> <button> 00 <verb | output> <flag>
    1166  6 x 2   function code per output (u16 LE), FFFF = none

- Kind bit 4 (``10``): the output comes on by itself when the module starts
  (measured 2 of 2); without it the output comes back off after a power loss.
- A binding says: when surface <id> sends <button>, do <verb> to <output>.
  Verb 1 toggles and 3 switches off (measured); 2 is thought to switch on
  (**hypothesis**, reported as "verb 2", never relied on). Flag ``20``: the
  module acts on the release and dims on a hold (every AirSwitch binding);
  ``00``: it acts on the press.
- A surface is ``0400`` + the low bytes of a wired node (``04001808``
  keypad, ``04001C00`` display, ``04001FC0`` wired panel) or ``01`` + the
  serial of an AirSwitch.

Only decodes; nothing here can build an image.
"""

from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional

from .frames import MODULE_TYPES

IMAGE_LENGTH = 1194
READ_RESPONSE_SERVICE = 0x62

KIND_OFFSET = 50
BINDING_COUNT_OFFSET = 74
BINDINGS_OFFSET = 75
BINDING_SIZE = 8
MAX_BINDINGS = 130
FUNCTION_CODES_OFFSET = 1166
FUNCTION_CODE_NONE = 0xFFFF

#: The 0008 answer is image bytes 1163-1193 (bloc9-config-read-write.txt),
#: so its function codes start three bytes in.
FUNCTION_TABLE_START = 1163

KIND_ON_AFTER_START = 0x10
FLAG_ON_RELEASE = 0x20
VERBS = {1: "toggle", 3: "off"}  # 2: "on" is a hypothesis, not named


class ImageError(ValueError):
    """The bytes are not a Bloc 9 image this decoder understands."""


def strip_read_response(payload: bytes, identifier: int) -> bytes:
    """Remove the ``62 <id> 00`` header of a read answer; check it."""
    header = bytes([READ_RESPONSE_SERVICE, identifier >> 8, identifier & 0xFF, 0x00])
    if payload[:4] != header:
        raise ImageError(
            f"answer starts {payload[:4].hex()}, expected {header.hex()} "
            "(a negative answer starts 7F)"
        )
    return payload[4:]


def describe_surface(surface: int) -> Dict[str, Any]:
    """Say what a binding's surface is: a wired node or an AirSwitch."""
    if surface >> 24 == 0x01:
        return {
            "kind": "air_switch",
            "identity": f"{surface & 0xFFFFFF:06X}",
            "label": f"AirSwitch {surface & 0xFFFFFF:06X}",
        }
    if surface >> 16 == 0x0400:
        module = MODULE_TYPES.get((surface >> 8) & 0xFF)
        return {
            "kind": module["key"] if module else "wired",
            "identity": f"{surface:08X}",
            "label": module["label"] if module else f"surface {surface:08X}",
        }
    return {"kind": "unknown", "identity": f"{surface:08X}", "label": f"{surface:08X}"}


def decode_image(image: bytes) -> Dict[str, Any]:
    """Decode outputs and bindings of a 1194-byte Bloc 9 image."""
    if len(image) != IMAGE_LENGTH:
        raise ImageError(f"{len(image)} bytes; a Bloc 9 image has {IMAGE_LENGTH}")

    outputs: List[Dict[str, Any]] = []
    for index in range(6):
        record = image[KIND_OFFSET + 4 * index : KIND_OFFSET + 4 * index + 4]
        kind = record[1]
        code = struct.unpack_from("<H", image, FUNCTION_CODES_OFFSET + 2 * index)[0]
        outputs.append(
            {
                "output": f"s{index + 1}",
                "kind": kind,
                "kind_hex": f"{kind:02X}",
                "on_after_start": bool(kind & KIND_ON_AFTER_START),
                "function_code": None if code == FUNCTION_CODE_NONE else f"{code:04X}",
            }
        )

    count = image[BINDING_COUNT_OFFSET]
    if count > MAX_BINDINGS:
        raise ImageError(f"{count} bindings; the table has room for {MAX_BINDINGS}")
    bindings: List[Dict[str, Any]] = []
    for index in range(count):
        offset = BINDINGS_OFFSET + BINDING_SIZE * index
        record = image[offset : offset + BINDING_SIZE]
        surface = struct.unpack_from("<I", record, 0)[0]
        verb = record[6] >> 4
        output_index = record[6] & 0x0F
        bindings.append(
            {
                "surface": f"{surface:08X}",
                **{f"surface_{k}": v for k, v in describe_surface(surface).items()},
                "button": record[4],
                "verb": VERBS.get(verb, f"verb {verb}"),
                "verb_code": verb,
                "output": f"s{output_index + 1}" if output_index < 6 else None,
                "flag": record[7],
                "acts_on": "release" if record[7] & FLAG_ON_RELEASE else "press",
                "raw": record.hex().upper(),
            }
        )
    return {"outputs": outputs, "bindings": bindings}


def decode_function_table(data: bytes) -> List[Optional[str]]:
    """Function codes from the answer to identifier 0008."""
    start = FUNCTION_CODES_OFFSET - FUNCTION_TABLE_START
    if len(data) < start + 12:
        raise ImageError(f"{len(data)} bytes; too short for six function codes")
    codes = []
    for index in range(6):
        code = struct.unpack_from("<H", data, start + 2 * index)[0]
        codes.append(None if code == FUNCTION_CODE_NONE else f"{code:04X}")
    return codes
