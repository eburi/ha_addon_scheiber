"""
Proposals from a Bloc9's configuration image, for the setup UI.

Nothing here changes the user's configuration: the UI shows the proposals
and the user accepts one (an AirSwitch button to add) or ignores it.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def _configured_bloc9(config: Dict[str, Any], bus_id: int, segment_id: int):
    for device in config.get("devices", []):
        if (
            device.get("type") == "bloc9"
            and device.get("bus_id") == bus_id
            and device.get("segment_id", 0) == segment_id
        ):
            return device
    return None


def _configured_air_switch_button(
    config: Dict[str, Any], identity: str, index: int
) -> Optional[Dict[str, Any]]:
    for device in config.get("devices", []):
        if device.get("type") != "air_switch":
            continue
        if str(device.get("identity", "")).upper() != identity:
            continue
        button = (device.get("buttons") or {}).get(str(index))
        if button is not None:
            return button
    return None


def build_proposals(
    bus_id: int,
    segment_id: int,
    decoded: Dict[str, Any],
    editor_config: Dict[str, Any],
) -> Dict[str, Any]:
    """Turn a decoded image into what the setup UI shows."""
    route = f"{bus_id}" if segment_id == 0 else f"{bus_id}_{segment_id}"
    device = _configured_bloc9(editor_config, bus_id, segment_id) or {}
    configured_outputs = device.get("outputs", {})

    def output_name(output: Optional[str]) -> str:
        if output is None:
            return f"Bloc9 {route} output ?"
        name = (configured_outputs.get(output) or {}).get("name") or ""
        return name or f"Bloc9 {route} {output.upper()}"

    outputs: List[Dict[str, Any]] = []
    for output in decoded["outputs"]:
        outputs.append(
            {
                **output,
                "name": output_name(output["output"]),
                "after_power_loss": (
                    "comes on by itself"
                    if output["on_after_start"]
                    else "comes back off"
                ),
            }
        )

    bindings: List[Dict[str, Any]] = []
    proposed = set()
    for binding in decoded["bindings"]:
        entry = {
            **binding,
            "output_name": output_name(binding["output"]),
            "proposal": None,
        }
        if binding["surface_kind"] == "air_switch":
            index = binding["button"] & 0x7F
            identity = binding["surface_identity"]
            existing = _configured_air_switch_button(editor_config, identity, index)
            if (identity, index) in proposed:
                # The same button bound to another output: one entity covers it.
                entry["proposal"] = {
                    "type": "same_air_switch_button",
                    "identity": identity,
                    "button_index": index,
                    "configured": True,
                }
                bindings.append(entry)
                continue
            proposed.add((identity, index))
            name = f"{entry['output_name']} switch"
            entry["proposal"] = {
                "type": "air_switch_button",
                "identity": identity,
                "button_index": index,
                "configured": existing is not None,
                "name": name,
                "entity_id": _slug(f"{identity}_{index}_{name}"),
            }
        bindings.append(entry)

    return {
        "bus_id": bus_id,
        "segment_id": segment_id,
        "route_slug": route,
        "outputs": outputs,
        "bindings": bindings,
        "note": (
            "Read from the module. Nothing has been written to your configuration; "
            "add a proposal to accept it."
        ),
    }
