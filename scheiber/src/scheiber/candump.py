"""
Reader for ``candump -L`` log lines.

The capture excerpts in ``docs/protocol/captures/`` and the logs the tools in
``scheiber/src/tools/`` read are in this format::

    (1795016293.594047) can-b 04001A80#01544D9B81
    (1793802396.222760) can-b 096C2380#R

``#R`` marks a remote frame (RTR): a request for the frame with that
identifier, carrying no data. A reader must never decode one as data.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, Iterator, List, Optional, Union

import can

_LINE_RE = re.compile(
    r"^\((?P<timestamp>[0-9.]+)\)\s+(?P<channel>\S+)\s+"
    r"(?P<arbitration_id>[0-9A-Fa-f]+)#(?P<payload>R\d*|[0-9A-Fa-f]*)\s*$"
)


def parse_candump_line(line: str) -> Optional[can.Message]:
    """
    Parse one ``candump -L`` line into a :class:`can.Message`.

    Returns None for blank lines, comments and lines in another format.
    A ``#R`` payload becomes a remote frame with no data.
    """
    match = _LINE_RE.match(line.strip())
    if match is None:
        return None

    arbitration_id_text = match.group("arbitration_id")
    payload = match.group("payload")
    is_remote = payload.upper().startswith("R")
    data = b"" if is_remote else bytes.fromhex(payload)
    return can.Message(
        timestamp=float(match.group("timestamp")),
        channel=match.group("channel"),
        arbitration_id=int(arbitration_id_text, 16),
        is_extended_id=len(arbitration_id_text) > 3,
        is_remote_frame=is_remote,
        data=data,
        dlc=len(data),
    )


def iter_candump(lines: Iterable[str]) -> Iterator[can.Message]:
    """Yield a message for every parseable line."""
    for line in lines:
        msg = parse_candump_line(line)
        if msg is not None:
            yield msg


def read_candump(path: Union[str, Path]) -> List[can.Message]:
    """Read a whole ``candump -L`` file."""
    with open(path, "r", encoding="utf-8") as handle:
        return list(iter_candump(handle))


def is_remote_frame(msg: can.Message) -> bool:
    """Return True if the message is a remote frame (a request without data)."""
    # ``is True``: a test double answering any attribute must not read as one.
    return getattr(msg, "is_remote_frame", False) is True
