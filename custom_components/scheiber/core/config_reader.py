"""
Read one Bloc 9's configuration over ISO-TP, on demand, as the display does.

Only reading exists: every frame goes through
:meth:`ScheiberCanBus.send_isotp_frame`, which passes the four frames of a
read and nothing else (:mod:`scheiber.send_policy`). The add-on speaks as the
display's node (``04 1C 00``); whether a read collides with the display while
a person has a device page open there is not known. So the reader:

- waits until no ISO-TP frame has been seen for QUIET_SECONDS before it asks;
- aborts as soon as a frame of another transfer appears (a request to any
  module, a flow control it did not send, an answer it did not ask for);
- reads one module at a time, and only when called (never at start-up, never
  on a timer: the one caller is the setup UI's action; the MCP server does
  not offer it).
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Any, Callable, Optional

import can

from .bloc9_image import IMAGE_LENGTH, strip_read_response
from .candump import is_remote_frame
from .frames import FAMILY_ISOTP_DATA, FAMILY_ISOTP_FLOW_CONTROL, MODULE_TYPE_BLOC9
from .isotp import PCI_FLOW_CONTROL, IsoTpError, IsoTpReassembler
from .protocol import build_address_byte
from .send_policy import (
    ISOTP_READER_FLOW_CONTROL,
    ISOTP_REQUEST_CONSECUTIVE_FRAME,
    ISOTP_REQUEST_FIRST_FRAMES,
    ISOTP_REQUESTER_LOW16,
    READABLE_IDENTIFIERS,
    NotReadableError,
)

ANSWER_ID = (FAMILY_ISOTP_DATA << 16) | ISOTP_REQUESTER_LOW16  # 00041C00
READER_FLOW_CONTROL_ID = (FAMILY_ISOTP_FLOW_CONTROL << 16) | ISOTP_REQUESTER_LOW16


class ConfigurationReadError(Exception):
    """A read that was refused, collided, timed out or got a bad answer."""


class Bloc9ConfigurationReader:
    """Read identifier 0000 (the image) or 0008 of one Bloc 9."""

    #: No ISO-TP frame for this long before a read starts.
    QUIET_SECONDS = 1.0
    #: The module's flow control follows the first frame within 1 ms on the
    #: wire; allow far more.
    FLOW_CONTROL_TIMEOUT = 1.0
    #: Between two frames of the answer (20 ms apart on the wire).
    FRAME_TIMEOUT = 1.0
    #: A whole image is 171 frames in about 5 s.
    TOTAL_TIMEOUT = 20.0
    #: Flow control "wait" (31) answers accepted before giving up.
    MAX_WAITS = 5

    def __init__(
        self,
        can_bus: Any,
        logger: Optional[logging.Logger] = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.can_bus = can_bus
        self.logger = logger or logging.getLogger(__name__)
        self._clock = clock
        self._lock = threading.Lock()
        self._frames: "queue.Queue[can.Message]" = queue.Queue()

    def read(self, bus_id: int, segment_id: int = 0, identifier: int = 0x0000) -> bytes:
        """
        Read one identifier of one Bloc 9 and return its data (header removed).

        Raises:
            NotReadableError: For an identifier other than 0000 or 0008
            ConfigurationReadError: Refused (read-only, another read running),
                collided with another transfer, timed out, or a bad answer
        """
        if identifier not in READABLE_IDENTIFIERS:
            raise NotReadableError(f"identifier {identifier:04X} is not readable")
        if getattr(self.can_bus, "read_only", False):
            raise ConfigurationReadError("refused: the add-on runs in read-only mode")
        if not self._lock.acquire(blocking=False):
            raise ConfigurationReadError("another configuration read is running")

        address = (MODULE_TYPE_BLOC9 << 8) | build_address_byte(bus_id, segment_id)
        request_id = (FAMILY_ISOTP_DATA << 16) | address
        module_flow_control_id = (FAMILY_ISOTP_FLOW_CONTROL << 16) | address
        self._frames = queue.Queue()
        self.can_bus.subscribe_to_messages(self._on_message)
        try:
            self._wait_for_quiet()
            self.logger.info(
                f"Reading configuration {identifier:04X} of Bloc9 {bus_id}"
                + (f"_{segment_id}" if segment_id else "")
            )
            self._send(request_id, ISOTP_REQUEST_FIRST_FRAMES[identifier])
            self._wait_for_module_flow_control(request_id, module_flow_control_id)
            self._send(request_id, ISOTP_REQUEST_CONSECUTIVE_FRAME)
            payload = self._collect_answer(request_id, module_flow_control_id)
        finally:
            self.can_bus.unsubscribe_from_messages(self._on_message)
            self._lock.release()

        try:
            data = strip_read_response(payload, identifier)
        except ValueError as e:
            raise ConfigurationReadError(str(e)) from e
        if identifier == 0x0000 and len(data) != IMAGE_LENGTH:
            raise ConfigurationReadError(
                f"image of {len(data)} bytes; a Bloc 9 image has {IMAGE_LENGTH}"
            )
        self.logger.info(f"Read {len(data)} bytes of configuration {identifier:04X}")
        return data

    # ------------------------------------------------------------------

    def _on_message(self, msg: can.Message) -> None:
        if is_remote_frame(msg):
            return
        family = (msg.arbitration_id >> 16) & 0xFFFF
        if family in (FAMILY_ISOTP_DATA, FAMILY_ISOTP_FLOW_CONTROL):
            self._frames.put(msg)

    def _send(self, arbitration_id: int, data: bytes) -> None:
        if not self.can_bus.send_isotp_frame(arbitration_id, data):
            raise ConfigurationReadError("refused: the add-on runs in read-only mode")

    def _next(self, deadline: float) -> Optional[can.Message]:
        remaining = deadline - self._clock()
        if remaining <= 0:
            return None
        try:
            return self._frames.get(timeout=remaining)
        except queue.Empty:
            return None

    def _wait_for_quiet(self) -> None:
        deadline = self._clock() + self.QUIET_SECONDS
        msg = self._next(deadline)
        if msg is not None:
            raise ConfigurationReadError(
                "another node is reading or writing a module configuration "
                f"(0x{msg.arbitration_id:08X}); try again when it is done"
            )

    def _collision(self, msg: can.Message) -> ConfigurationReadError:
        return ConfigurationReadError(
            "another transfer appeared during the read "
            f"(0x{msg.arbitration_id:08X}#{bytes(msg.data).hex()}); read aborted"
        )

    def _wait_for_module_flow_control(
        self, request_id: int, module_flow_control_id: int
    ) -> None:
        deadline = self._clock() + self.FLOW_CONTROL_TIMEOUT
        waits = 0
        while True:
            msg = self._next(deadline)
            if msg is None:
                raise ConfigurationReadError("the module did not answer the request")
            data = bytes(msg.data)
            if msg.arbitration_id == ANSWER_ID and data[:2] == bytes([0x03, 0x7F]):
                raise ConfigurationReadError(
                    f"the module refused the read (negative answer {data.hex()})"
                )
            if msg.arbitration_id != module_flow_control_id or not data:
                raise self._collision(msg)
            if data[0] == (PCI_FLOW_CONTROL << 4):  # 30: continue
                return
            if data[0] == (PCI_FLOW_CONTROL << 4) | 0x1:  # 31: wait
                waits += 1
                if waits > self.MAX_WAITS:
                    raise ConfigurationReadError("the module kept asking to wait")
                deadline = self._clock() + self.FLOW_CONTROL_TIMEOUT
                continue
            raise ConfigurationReadError(f"module refused the request: {data.hex()}")

    def _collect_answer(self, request_id: int, module_flow_control_id: int) -> bytes:
        reassembler = IsoTpReassembler()
        end = self._clock() + self.TOTAL_TIMEOUT
        while True:
            deadline = min(end, self._clock() + self.FRAME_TIMEOUT)
            msg = self._next(deadline)
            if msg is None:
                raise ConfigurationReadError(
                    f"answer stopped after {reassembler.received} bytes"
                )
            if msg.arbitration_id != ANSWER_ID:
                raise self._collision(msg)
            try:
                payload = reassembler.feed(bytes(msg.data))
            except IsoTpError as e:
                raise ConfigurationReadError(f"bad answer: {e}") from e
            if payload is not None:
                return payload
            if reassembler.needs_flow_control:
                self._send(READER_FLOW_CONTROL_ID, ISOTP_READER_FLOW_CONTROL)
