"""
What this add-on may put on the bus besides its commands.

- The one list of identifiers it may poll by remote frame (POLLABLE).
- The frame families it never sends as data (NEVER_SENT_FAMILIES).
- The four ISO-TP frames of a configuration read, and no other
  (check_isotp_frame).

A remote frame (RTR) asks a module for the frame with that identifier. A
Bloc 9 and a source selector answer with the frame they would send on a
change; that is how the Scheiber tool reads the state when a device page
opens (docs/protocol/scheiber-bus.md, sections 2 and 7).

Not every remote frame is harmless: one on the gateway's ``096C`` stops its
relay to NMEA 2000 until a second poll or a power cycle (section 5). So
:meth:`ScheiberCanBus.send_remote_frame` sends only what :func:`check_pollable`
accepts, and this allowlist is the only place that decides it. Nothing else
in the add-on builds a remote frame.
"""

from __future__ import annotations

from typing import Dict, FrozenSet, Tuple

from .frames import (
    FAMILY_CAN_SD_COMMAND,
    FAMILY_ENGINE_STATE,
    FAMILY_GATEWAY_SERVICE_POLL,
    FAMILY_ISOTP_DATA,
    FAMILY_ISOTP_FLOW_CONTROL,
    FAMILY_LEARN_OPEN,
    FAMILY_LEARN_POLL,
    FAMILY_LEARN_SESSION,
    FAMILY_LEARN_STEP,
    FAMILY_MEASUREMENT,
    FAMILY_MEASUREMENT_RAW,
    FAMILY_SOURCE_PHASE,
    FAMILY_SOURCE_SELECT_COMMAND,
    FAMILY_SOURCE_SELECTION,
    FAMILY_STATUS_S1_S2,
    FAMILY_STATUS_S3_S4,
    FAMILY_STATUS_S5_S6,
    MODULE_TYPE_BLOC9,
    MODULE_TYPE_GATEWAY,
    MODULE_TYPE_SOURCE_SELECTOR,
)
from .protocol import build_address_byte, decode_route

#: (module type, family) pairs that may be polled, and nothing else. These are
#: exactly the polls of the Scheiber tool's device pages measured on the wire,
#: answered by the frame the module sends on a change.
POLLABLE: Dict[int, Tuple[int, ...]] = {
    MODULE_TYPE_BLOC9: (
        FAMILY_STATUS_S1_S2,
        FAMILY_STATUS_S3_S4,
        FAMILY_STATUS_S5_S6,
        FAMILY_MEASUREMENT,
    ),
    MODULE_TYPE_SOURCE_SELECTOR: (
        FAMILY_MEASUREMENT,
        FAMILY_MEASUREMENT_RAW,
        FAMILY_ENGINE_STATE,
        FAMILY_STATUS_S1_S2,
        FAMILY_SOURCE_SELECTION,
        FAMILY_SOURCE_PHASE,
    ),
}

POLLABLE_PAIRS: FrozenSet[Tuple[int, int]] = frozenset(
    (module_type, family)
    for module_type, families in POLLABLE.items()
    for family in families
)

#: Never polled, whatever the list above says: stops the NMEA 2000 relay.
FORBIDDEN_PAIRS: FrozenSet[Tuple[int, int]] = frozenset(
    {(MODULE_TYPE_GATEWAY, FAMILY_GATEWAY_SERVICE_POLL)}
)

assert not (POLLABLE_PAIRS & FORBIDDEN_PAIRS)

#: Families never sent as data, in any mode: each changes the installation
#: (docs/protocol/scheiber-bus.md, section 8). Learn sessions open, step and
#: store (000A, 000C, 040A) and are polled (0410); 0242 changes the AC
#: source; 0802 starts an SD card operation; 096C stops the gateway's relay.
NEVER_SENT_FAMILIES: FrozenSet[int] = frozenset(
    {
        FAMILY_LEARN_SESSION,
        FAMILY_LEARN_OPEN,
        FAMILY_LEARN_STEP,
        FAMILY_LEARN_POLL,
        FAMILY_SOURCE_SELECT_COMMAND,
        FAMILY_CAN_SD_COMMAND,
        FAMILY_GATEWAY_SERVICE_POLL,
    }
)


class NeverSentError(ValueError):
    """Raised for a data frame of a family this add-on never sends."""


def check_sendable(arbitration_id: int) -> int:
    """Return the identifier if a data frame may carry it; raise if not."""
    family = (arbitration_id >> 16) & 0xFFFF
    if family in (FAMILY_ISOTP_DATA, FAMILY_ISOTP_FLOW_CONTROL):
        raise NeverSentError(
            f"0x{arbitration_id:08X}: ISO-TP goes through send_isotp_frame() only"
        )
    if family in NEVER_SENT_FAMILIES:
        raise NeverSentError(
            f"0x{arbitration_id:08X}: family 0x{family:04X} changes the "
            "installation and is never sent by this add-on"
        )
    return arbitration_id


class NotPollableError(ValueError):
    """Raised for an identifier the allowlist does not permit to poll."""


def check_pollable(arbitration_id: int) -> int:
    """
    Return the identifier if it may be polled; raise NotPollableError if not.

    It must be a 29-bit identifier whose (module type, family) is in
    POLLABLE, never ``096C`` of any module, and carry a module address
    (marker bit set).
    """
    if not 0 <= arbitration_id <= 0x1FFFFFFF:
        raise NotPollableError(f"Not a 29-bit identifier: 0x{arbitration_id:X}")
    family = (arbitration_id >> 16) & 0xFFFF
    module_type = (arbitration_id >> 8) & 0xFF
    if (
        family == FAMILY_GATEWAY_SERVICE_POLL
        or (module_type, family) in FORBIDDEN_PAIRS
    ):
        raise NotPollableError(
            f"0x{arbitration_id:08X}: a remote frame on 096C stops the gateway's "
            "relay to NMEA 2000; never sent"
        )
    if (module_type, family) not in POLLABLE_PAIRS:
        raise NotPollableError(
            f"0x{arbitration_id:08X}: family 0x{family:04X} of module type "
            f"0x{module_type:02X} is not on the poll allowlist"
        )
    if decode_route(arbitration_id) is None:
        raise NotPollableError(f"0x{arbitration_id:08X}: no module address")
    return arbitration_id


def build_poll_identifier(
    module_type: int, family: int, bus_id: int, segment_id: int = 0
) -> int:
    """Build the identifier to poll; raise NotPollableError if not allowed."""
    arbitration_id = (
        (family << 16) | (module_type << 8) | build_address_byte(bus_id, segment_id)
    )
    return check_pollable(arbitration_id)


def poll_identifiers(module_type: int, bus_id: int, segment_id: int = 0):
    """Every identifier of one module that may be polled, in list order."""
    return [
        build_poll_identifier(module_type, family, bus_id, segment_id)
        for family in POLLABLE.get(module_type, ())
    ]


# ---------------------------------------------------------------------------
# Reading a module's configuration (ISO-TP), and nothing else
# ---------------------------------------------------------------------------

#: The node the display reads modules as; the add-on reads as the same node.
ISOTP_REQUESTER_LOW16 = 0x1C00

#: Data identifiers a reader may ask for: the whole image and the
#: function-code table at its end.
READABLE_IDENTIFIERS: FrozenSet[int] = frozenset({0x0000, 0x0008})

#: The one service the reader uses: UDS-style "read data by identifier".
READ_SERVICE = 0x22

#: Every payload the reader may ever send, and on which family. The request
#: ``22 <id> 00 00 04 1C 00`` is eight bytes and so goes as a first frame and
#: one consecutive frame; ``30 05 14`` is the reader's flow control. There is
#: no other: a write (service 2E) cannot be expressed in this list.
ISOTP_REQUEST_FIRST_FRAMES: Dict[int, bytes] = {
    identifier: bytes(
        [0x10, 0x08, READ_SERVICE, identifier >> 8, identifier & 0xFF, 0x00, 0x00, 0x04]
    )
    for identifier in sorted(READABLE_IDENTIFIERS)
}
ISOTP_REQUEST_CONSECUTIVE_FRAME = bytes([0x21, 0x1C, 0x00])
ISOTP_READER_FLOW_CONTROL = bytes([0x30, 0x05, 0x14])


class NotReadableError(ValueError):
    """Raised for an ISO-TP frame the configuration reader may not send."""


def check_isotp_frame(arbitration_id: int, data: bytes) -> None:
    """
    Accept only the reader's own frames; raise NotReadableError otherwise.

    To a Bloc9 (``0004 06 <address>``): a read request's first frame for
    identifier 0000 or 0008, or its consecutive frame. On ``00061C00``: the
    reader's flow control. Anything else, a write first of all, is refused.
    """
    data = bytes(data)
    family = (arbitration_id >> 16) & 0xFFFF
    module_type = (arbitration_id >> 8) & 0xFF
    if family == FAMILY_ISOTP_DATA and module_type == MODULE_TYPE_BLOC9:
        if decode_route(arbitration_id) is None:
            raise NotReadableError(f"0x{arbitration_id:08X}: no module address")
        if data in ISOTP_REQUEST_FIRST_FRAMES.values():
            return
        if data == ISOTP_REQUEST_CONSECUTIVE_FRAME:
            return
        raise NotReadableError(
            f"0x{arbitration_id:08X}#{data.hex()}: only a read (22) of 0000 or 0008"
        )
    if (
        family == FAMILY_ISOTP_FLOW_CONTROL
        and (arbitration_id & 0xFFFF) == ISOTP_REQUESTER_LOW16
    ):
        if data == ISOTP_READER_FLOW_CONTROL:
            return
        raise NotReadableError(f"0x{arbitration_id:08X}#{data.hex()}: not 30 05 14")
    raise NotReadableError(
        f"0x{arbitration_id:08X}: not a configuration read frame of this add-on"
    )
