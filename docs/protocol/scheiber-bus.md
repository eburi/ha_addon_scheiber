# The Scheiber CAN bus — what is known

A reference for whoever works on this add-on. It collects what was learnt
from five weeks of passive captures on one installation (a catamaran with ten
Bloc 9, two Bloc 7, a source selector, a CAN/NMEA 2000 gateway, a keypad, a
display, an AirSwitch receiver, a wired button panel and a CAN/CAN-SD
interface), 4 November to 13 December 2026, while an installer's tool
reconfigured the system. Nothing here comes from Scheiber documentation.

Every statement is tagged **[M]** measured on the wire or **[H]** hypothesis.
Small capture excerpts that show each mechanism are in
[`captures/`](captures/README.md). What the
add-on does not use yet is listed in
[`plan/protocol-knowledge-gaps.md`](../../plan/protocol-knowledge-gaps.md).

The bus is 250 kbit/s, extended (29-bit) identifiers.

## 1. The identifier

```
bits 31..16   family        what the frame is
bits 15..8    module type   05 Bloc 7, 06 Bloc 9, 0B source selector, ...
bit  7        marker        1 on power and measuring modules, 0 on some interfaces
bits 6..3     address       the DIP switch value
bits 2..0     segment
```

`021A06D0` = family `021A`, type `06`, marker 1, address 10, segment 0. **[M]**

A family is either *from* the module named in the low bytes (status,
measurements, heartbeat) or *to* it (commands, configuration requests). A CAN
frame names no sender: a command from the display, from this add-on and from
an installer's tool are identical on the wire. **[M]**

### Module types seen

| Type | What | Heartbeat byte 1 |
|---|---|---|
| `05` | Bloc 7 (measuring) | `10` |
| `06` | Bloc 9 (six outputs) | `11`, `16` or `17` — three generations, all behave alike here |
| `0B` | source selector | `0F` |
| `17` | CAN/CAN-SD interface (the bridge that holds the SD card) **[M role, 2026-12-07]** | `10` |
| `18` | keypad (wired control surface with lamps), marker 0 | `0F` |
| `1A` | AirSwitch radio receiver | `01` |
| `1C` | display / the node an installer's tool speaks through, marker 0 | `09` |
| `1F` | wired button panel | `0B` |
| `23` | CAN/NMEA 2000 gateway | `12` |

### Heartbeat — family `0000`

Once a second from every node: `08 vv xx xx xx`. Byte 1 is the generation,
bytes 2–4 are constant until the module's configuration changes — after an
image write and after a learn session they changed, and at no other time
**[M]**. A changed heartbeat is therefore a cheap sign that somebody
reconfigured a module. **[H]** a checksum of the configuration.

## 2. Bloc 9 outputs

### Status — families `0216` (S1/S2), `0218` (S3/S4), `021A` (S5/S6)

Eight bytes, two halves of four: `<level> 00 <mode> <state>`.

- **mode**: `00` off, `01` on, `11` dimmed to `<level>`; `02`/`03` only while
  an output blinks in a learn session. Full brightness is `00 00 01 01`,
  never a level; the highest level seen is `FE`. **[M]**
- **state bit 0**: on. **[M]**
- **state bit 3** (`08`): load current sensed, independent of the switch. A
  pump on a permanently-on output shows it for the length of each run. It
  chatters at up to 10 Hz when the current sits at the threshold and can show
  for one 0.1 s frame on an output that is off. No frame carries a current.
  **[M]**; the threshold in amperes is unknown.
- **state bit 2**: eight frames in five weeks, on a pump output while it was
  being worked on. **[H]** a protection state.
- **state bit 6**: only in a learn session's blink — with modes `02`/`03`,
  and on the mode `01` frames (`0141`, `0149`) sent there after a press
  (`bloc9-learn-session.txt`). **[M]**
- Sent **on change only**, at most once per 100.8 ms per pair. A steady state
  is silent. **[M]**
- A module answers a **remote frame** (RTR) on `0204`, `0216`, `0218` or
  `021A` with the current frame. That is how a tool reads the state when a
  device page opens, and the only way to learn a state without waiting for a
  change. **[M]**
- An output switched by hand at the module reports exactly like a commanded
  one, with nothing before it on the bus. **[M]**
- An output remembers its last dimmed level and returns to it at the next
  on. **[M]**

### Command — family `0236`, to the module

`<output index 0..5> <mode> 00 <level>`: mode `00` off, `01` on, `11` dim to
level. The status answers within 100 ms. The Scheiber display switches with
this same frame. A commanded fade is a stream of `11` commands (this add-on
sends one every 20 ms). **[M]**

### Supply voltage — family `0204`, two bytes

The module's own supply in 0.1 V, one big-endian word (`00F5` = 24.5 V),
sent on change. No capture excerpt holds one. On a healthy system it
tracks the battery; a supply that sags away from the battery voltage (read
by a Bloc 7) preceded two collapses of the whole bus by hours. **[M]**

## 3. Buttons

### Press and release — family `0400`, from the surface

- Wired surface: `00 00 00 01 <button | 80>` pressed, the same without bit 7
  released.
- AirSwitch receiver (`04001A8x`): `01 <serial, 3 bytes> <contact | 80>`,
  release without bit 7. Contacts `81`–`84`.

### What a module does with it

Each Bloc 9 holds a table of bindings (section 6). For a press that matches:

- **Binding flag `00`**: the module acts on the **press** frame, about 48 ms
  later (48 of 50). **[M]**
- **Binding flag `20`** (every AirSwitch binding): it acts on the **release**
  (168 of 169; in `airswitch-press-echo-lamp.txt` contact 1, which switches
  three outputs off, acted 38 ms after the press, before the release); held longer than 0.5–0.7 s it **dims instead**: the module
  ramps by itself, one status every 0.1 s, ×1.16 a step up and ×0.87 down,
  turning round at the ends, and stops where the finger lifts. **[M]**
- Verbs: `1` toggle, `3` off; `2` **[H]** on.

### Echo — family `0408`, from the module that acted

`<surface, 4 bytes> <button | 80> <01 wired | 03 AirSwitch>`. **Sent only
when the press switches an output on** (115 of 115; 0 of 100 presses that
switched off). A press without an echo is not an unbound press. **[M]**

### Lamp — family `0402`, to the surface

`<page> FF` and twelve nibbles of which one is non-zero: its position is the
button (index + 2), its value `2` lit, `1` dark. The nibbles are read low
nibble first from byte 2: keypad button 2 is `…02 00…` in byte 2, button 10
`…02 00` in byte 6 (`keypad-pump-toggle-load.txt`, `bloc9-learn-session.txt`). Sent by the Bloc 9 whenever
an output bound to that button goes on or off, whatever the cause, a median
38 ms *before* the output's own status frame. The lamps of a keypad and the
tiles of the display are kept by the modules, not by the surfaces. **[M
decode, H sender]**

A keypad button's second lamp (a pump running) is the surface reading state
bit 3 from the status frame; no separate frame exists. **[M]**

## 4. Source selector (type `0B`)

- `0204`: four words — generator volts, generator hertz, shore volts, shore
  hertz. `0206` word 0: a 12 V battery in 0.1 V **[H]** the generator's
  starter battery.
- `0214`: bit 0 generator AC present, bit 4 the generator's run signal.
  `0244`: bit 0 mirrors it, bit 1 output 1 on, bit 2 output 2 on.
  `0216`: its two outputs, in the Bloc 9 format.
- **`0246#01` starts the generator, `0246#02` stops it.** The selector
  closes output 1 for 29.9 s on a start and output 2 for 59.9 s on a stop,
  by itself. This is what the Scheiber display sends (owner's noted presses,
  3 starts and 3 stops). **[M]**
- `0242#02`/`#04` selects a source, `0240` reports the selection, `01` while
  changing over. **[H]**, two frames from an installer's tool.

## 5. Bloc 7 and the gateway

- Bloc 7 `0204`: four words, the calibrated outputs of inputs 1–4 (on this
  vessel fuel %, water %, –, battery 0.1 V). `0206`: raw words.
- The gateway (`23`) relays to NMEA 2000 once a second, Scheiber → NMEA only:

| Stream | Payload | Becomes |
|---|---|---|
| `0E60` | `00 0A <slot> <u16>` battery voltages | PGN 127508 |
| `0E64` | `00 05 00/01 <a> <b>` water / fuel tanks, percent | PGN 127505 |
| `0E66` | `00 04 00/01 00 <V> <Hz>` shore and generator AC | PGN 127503 |
| `0E62` | `00 04 <n>` a raw Bloc 7 word | not relayed |

  Decoded against the source modules' own frames (above 99.9 % agreement)
  and against the NMEA 2000 side. **[M]**
- **Hazard: `096C<gateway>` polled by remote frame stops the relay.** It is
  the poll of a service tool's gateway page (answered by two `096E` frames
  listing the NMEA 2000 addresses the gateway hears). After each of seven
  polls all relay streams stopped at once and stayed off — once for 23 hours
  — until a second poll completed or the system was power-cycled. Tanks and
  batteries vanish from NMEA 2000 meanwhile. **Never send it.** **[M]**
- The AC stream `0E66` can be absent for days while the others run (twice in
  five weeks, once starting at the swap of the CAN/CAN-SD interface) and
  returned by itself. Why is not known.

## 6. Module configuration

### Reading and writing an image — ISO-TP on families `0004` / `0006`

`0004<module>` carries a request *to* the module, `0006<module>` its flow
control; the answer goes to the requester on `0004<requester>` (the display
node, `00041C00`). Payloads start with a UDS-style service byte:

- read: `22 <id, 2 bytes> 00 00 04 1C 00` → `62 <id> 00` + data. Identifier
  `0000` is the whole image, `0008` the function-code table at its end.
- write: `2E 00 00 00 00 04 1C 00` + image → single frame `6E 00 00 00`
  about six seconds later.
- Flow control: modules answer `30 02 14`, the tool `30 05 14`.
- The read request is eight bytes and so is sent as a first frame
  `10 08 22 <id> 00 00 04` and, after the module's flow control, a
  consecutive frame `21 1C 00`. The tool sends its flow control after the
  answer's first frame and after every fifth consecutive frame (35 for a
  whole image). The answer to `0008` (35 bytes) is `62 00 08 00` and image
  bytes 1163–1193. **[M]**

Image sizes: Bloc 9 1194 bytes, Bloc 7 625, source selector 353, gateway
1024 (empty), keypad 1170. Repeated reads are identical; reading changes
nothing. **[M]**

### Bloc 9 image

| Offset | Content |
|---|---|
| 50 | six records `08 <kind> 00 0A`, one per output |
| 74 | number of bindings |
| 75 | bindings, eight bytes each, room for 130 |
| 1166 | six function codes (u16 LE), `FFFF` = none |

- **Binding**: `<surface, u32 LE> <button> 00 <action> <flag>`. Surface is
  `0400` + the low identifier bytes of a wired node (`04001808` keypad,
  `04001C00` display, `04001FC0` wired panel) or `01` + an AirSwitch's serial.
  Action: high nibble the verb, low nibble the output index. Flag `00` or
  `20` (section 3). 126 of 126 echoes in the captures come from a module
  whose table holds that surface and button. **[M]**
- **Kind**: bit 4 (`10`) = the output comes on by itself when the module
  starts (measured 2 of 2); outputs without it come back off after a power
  loss — a fridge circuit on a kind `01` output is off after every blackout.
  `03` is the unconfigured default, `05` is on the pumps, `00` on dimmable
  cabin lights; the low bits do not decide whether an output can be dimmed.
  **[M]** for bit 4.
- **Function code** `40xx`: the system's name for the thing on the output,
  shared across module types — one code per function (navigation light,
  anchor light, freshwater pump, a cabin, "AUX", …). The display lists an
  output under its code; an output without a code is on no screen. Making a
  spare output a switch on the display was a two-byte write of this slot.
  **[M]**

### Other images

A Bloc 7 holds six calibration curves (type, enable, count, then points
`<raw u16> <value i16>`) and a table of codes for its inputs; the source
selector the same and two output codes; the keypad three codes and **no**
table of what its buttons do — a button means what the Bloc 9 listening to
it were taught. **[M]**

### Bindings on the bus — `040C` / `040E`

`040C0000#<surface> FF` asks every module for its bindings of that surface.
Each answers `040E<module>#<surface> <button> <page> <four nibbles>`: one
nibble per output (page `00` S1–S4, page `01` S5–S6), the verb or `F`. The
display asks after a module was identified (`000E<module>` by remote frame)
or a learn session ended. **[M]**

### Teaching a button — the learn session

Seen once, complete: `000C<module>#03` and `000A<others>#04` open it; the
module blinks its first output (modes `03`/`02`); the tool polls
`0410<module>` once a second, which answers `<verb> 00` and one flag per
output; **the button to be bound is simply pressed** while the output
blinks (a second press cycles the verb); `040A<module>#00` moves to the next
output, `040A<module>#02` stores; `000A<all>#00` closes. The module learns
the surface and button — and so an AirSwitch's serial — by hearing the
press. **[M for a keypad button, H for an AirSwitch]**

## 7. Other frames

- **Clock** `00080000`: `YY MM DD DOW HH MM SS`, twice a minute. Answered
  when polled by remote frame.
- **Display alarm** `00121C00#<06|07> 00 <01 raised | 00 cleared> 02 <code LE>`
  (the first byte is `07` on the third pair of `display-alarm-0012.txt`):
  raised while the tank with that function code read empty. **[M three
  pairs, H meaning]**
- **`00020000`**: `#04` and `#00` around a learn session, `#02` once 1.3 s
  before a power cut. **[H]** a system-wide mode.
- **CAN/CAN-SD interface** (type `17`): `0800<node>` is its status —
  `40 …` idle, `42 <percent> 00 <module low bytes> 81 …` busy, `C2` on the
  last step; `0802<node>#02…` is a command that made it walk through nine
  modules to 100 % in a quarter of a second without reading them
  **[H]** going through the per-module configuration files on its SD card.
  A unit that sent `55AA…` test patterns five times a second and polled the
  clock four times a second for a month was, by the installer's account,
  failing to serve its SD card; after it was swapped (or reset) the node came
  back at another address, silent. **[M frames, H meaning]**
- **What a device page of the tool polls** (remote frames): Bloc 9 `0204`,
  `0216`, `0218`, `021A`; Bloc 7 `0204`, `0206`, `0214`, `0216`; source
  selector `0204`, `0206`, `0214`, `0216`, `0240`, `0244`; gateway `096C`
  (see the hazard above).
- **The display does not enumerate on the bus.** The heartbeats name the
  modules, the lamp frames keep its tiles, and an image is read only when a
  device page is opened. **[M]**

## 8. What must never be sent without knowing exactly why

| Frame | Effect |
|---|---|
| `096C<gateway>` remote frame | stops the NMEA 2000 relay until a second poll or a power cycle |
| ISO-TP write `2E` | replaces a module's whole configuration |
| `000C` / `000A` / `040A` | opens, steps or stores a learn session |
| `0242<selector>` | changes the AC source |
| `0802<bridge>` | starts an SD card operation |
| `0246<selector>` | starts or stops the generator — only behind the add-on's own safeguards |
