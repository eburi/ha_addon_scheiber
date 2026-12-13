"""
ISO-TP (ISO 15765-2) as the Scheiber modules speak it, for reading only.

A module's configuration is read the way the display node does it
(docs/protocol/scheiber-bus.md, section 6; bloc9-config-read-write.txt):

1. The reader sends the 8-byte request ``22 <id, 2 bytes> 00 00 04 1C 00`` to
   ``0004<module>``. Eight bytes do not fit one frame, so it goes as a first
   frame ``10 08 22 <id> 00 00 04``, the module answers flow control
   ``30 02 14`` on ``0006<module>``, and the reader sends the consecutive
   frame ``21 1C 00``.
2. The module answers on ``00041C00`` (the requester): a first frame with
   the length, then consecutive frames. The reader sends flow control
   ``30 05 14`` on ``00061C00`` after the first frame and after every five
   consecutive frames (block size 5, 20 ms apart).

:class:`IsoTpReassembler` collects an answer. The frames a reader sends are
the four fixed payloads of :mod:`scheiber.send_policy`; nothing here builds
any other.
"""

from __future__ import annotations

from typing import Optional

#: Frame types (high nibble of the first byte).
PCI_SINGLE = 0x0
PCI_FIRST = 0x1
PCI_CONSECUTIVE = 0x2
PCI_FLOW_CONTROL = 0x3

#: The block size the reader announces in its flow control (``30 05 14``).
READER_BLOCK_SIZE = 5


class IsoTpError(Exception):
    """A transfer that cannot be completed: out of sequence, too long, ..."""


class IsoTpReassembler:
    """
    Collect one multi-frame (or single-frame) answer.

    feed() returns the payload once complete. needs_flow_control is True
    after the first frame and after every READER_BLOCK_SIZE consecutive
    frames while more are due: the reader must then send its flow control.
    """

    def __init__(self, block_size: int = READER_BLOCK_SIZE):
        self.block_size = block_size
        self.length: Optional[int] = None
        self.buffer = bytearray()
        self.next_sequence = 1
        self.frames_in_block = 0
        self.needs_flow_control = False
        self.complete = False

    def feed(self, data: bytes) -> Optional[bytes]:
        if not data:
            raise IsoTpError("empty ISO-TP frame")
        if self.complete:
            raise IsoTpError("frame after the transfer completed")
        pci = data[0] >> 4
        self.needs_flow_control = False

        if pci == PCI_SINGLE:
            if self.length is not None:
                raise IsoTpError("single frame in the middle of a transfer")
            size = data[0] & 0x0F
            if size == 0 or size > len(data) - 1:
                raise IsoTpError(f"bad single frame {data.hex()}")
            self.complete = True
            return bytes(data[1 : 1 + size])

        if pci == PCI_FIRST:
            if self.length is not None:
                raise IsoTpError("second first frame")
            if len(data) < 8:
                raise IsoTpError(f"short first frame {data.hex()}")
            self.length = ((data[0] & 0x0F) << 8) | data[1]
            if self.length < 8:
                raise IsoTpError(f"first frame for {self.length} bytes")
            self.buffer.extend(data[2:8])
            self.needs_flow_control = True
            return None

        if pci == PCI_CONSECUTIVE:
            if self.length is None:
                raise IsoTpError("consecutive frame before a first frame")
            sequence = data[0] & 0x0F
            if sequence != self.next_sequence:
                raise IsoTpError(
                    f"consecutive frame {sequence} where {self.next_sequence} was due"
                )
            self.next_sequence = (self.next_sequence + 1) & 0x0F
            self.buffer.extend(data[1:])
            if len(self.buffer) >= self.length:
                self.complete = True
                return bytes(self.buffer[: self.length])
            self.frames_in_block += 1
            if self.frames_in_block >= self.block_size:
                self.frames_in_block = 0
                self.needs_flow_control = True
            return None

        raise IsoTpError(f"unexpected frame type {pci:X} in an answer")

    @property
    def received(self) -> int:
        return len(self.buffer)
