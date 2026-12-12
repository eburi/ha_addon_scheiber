# Bloc9 load sensing (state byte bit 3)

Investigation date: 2026-12-12. Installation: Snowdrop, ten Bloc9, captures of
4 November to 9 December 2026.

## Finding

An output's four status bytes are `[brightness, reserved, mode, state]`. Bit 0
of the state byte is "on". **Bit 3 (`0x08`) is set while the Bloc9 senses load
current on the output**, independently of the switch.

Evidence:

- The freshwater pressure pump's output is permanently on and never changes
  state. Its bit 3 comes and goes in episodes the length of a pump run:
  184 runs in the two days replayed through the decoder (1015 raw edges),
  median 14 s, the longest six minutes.
- The automatic bilge pump outputs are permanently on as well. Bit 3 shows
  rare short pulses there (typically 3.3 s), and nothing but one
  single-frame blip on the manual bilge pump outputs, which are off.
- No other frame on the bus accompanies a bit 3 edge. The wired button panel
  has a second LED on these buttons that lights while the pump runs; the
  status frame is the only place it can read that from.
- 39 of 60 outputs that were seen on never show the bit: the threshold is
  above what a small consumer draws.

It is a yes/no signal. No frame carries a current value.

## Behaviour to design around

- **Chatter.** When the current sits at the threshold (pump start and stop, a
  small lamp or fan) the bit toggles with every status frame, up to 10 Hz.
  One output produced 74 604 edges in four hours.
- **Blips on off outputs.** The bit appears for one 0.1 s frame on outputs
  that are off (`mode 00, state 08`).
- **On change only.** A Bloc9 sends status frames on change, so a steady load
  is one frame at the start and one at the end.

## Implementation

- `Output.decode_output_frame` returns `load`. `Output` tracks a debounced
  load: set at once while the output is on, released by `check_load_release`
  (called from the device heartbeat, about 1 Hz) once the bit has been clear
  for `LOAD_RELEASE_SECONDS` (2 s), cleared at once when the output goes off.
  Load observers are separate from the state observers, so a load change never
  looks like a state change to a light or switch entity.
- `MQTTLoadSensor` publishes `binary_sensor.<entity_id>_load` per switch
  (device class `running`, enabled) and per light (device class `power`,
  disabled by default). A logical entity over several outputs is ON while any
  of them has load.
- The native integration's `core/` copy carries the same device-layer change;
  it has no load entity yet.

## Open

- The threshold in amperes is not known. A clamp meter on a lamp circuit that
  shows the bit and one that does not would give it.
- Whether the bit means anything on an output that is off (a consumer fed from
  elsewhere) is not known; it is ignored for now.
- State is not polled at start-up, so the sensor reads OFF after a restart
  until the next status frame. A remote frame on the status identifier makes a
  Bloc9 repeat it; the add-on does not send one.
