"""Read the capture excerpts of docs/protocol/captures/ for tests."""

from pathlib import Path
from typing import List

import can

from scheiber.candump import read_candump

CAPTURES_DIR = Path(__file__).resolve().parents[4] / "docs" / "protocol" / "captures"


def capture(name: str) -> List[can.Message]:
    """Return every frame of one capture excerpt, remote frames included."""
    return read_candump(CAPTURES_DIR / name)
