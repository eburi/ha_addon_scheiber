# What is known about the bus and not used by the add-on

Recorded 2026-12-13, against add-on 7.5.0; struck items are built (7.6.0, 7.7.0, 7.8.0). The knowledge itself is in
[`docs/protocol/scheiber-bus.md`](../docs/protocol/scheiber-bus.md); the
capture excerpts that show each point are in
[`docs/protocol/captures/`](../docs/protocol/captures/README.md). Nothing here
is planned work; each item says what it would take and what it would risk.

## Reading more, sending nothing

| What | Where it shows | What it would give |
|---|---|---|
| ~~**Lamp frames `0402`**~~ | `airswitch-press-echo-lamp.txt`, `keypad-pump-toggle-load.txt` | Which button's function went on or off, about 40 ms before the status frame. A second source for the state, and the way to know which keypad or display button belongs to an output without a configuration — *Built in 7.6.0: decoded, shown in the setup UI's guided capture and the inspector* |
| ~~**Echo only on switch-on**~~ | same | The web UI records `0402`/`0408` as unconfirmed companion traffic. An echo names the module that reacted — but only when the press switched an output *on*: half of the presses of a discovery session are silent by design, not unbound — *Built in 7.6.0: decoded; the guided capture counts presses that switched on and no longer reads a silent press as unbound; AirSwitch discovery records the module* |
| ~~**Press versus release, and the hold**~~ | `airswitch-hold-dims.txt` | An AirSwitch binding acts on the release and a hold of more than about 0.6 s dims. An automation on the press event fires before the light changes, and fires for a hold that did not toggle — *Built in 7.6.0: `short_press` and `long_press` beside `press`* |
| ~~**State bits 2 and 6, modes `02`/`03`**~~ | `bloc9-learn-session.txt` | A blinking output in a learn session reports modes `03` and `02` with state bits 0, 3 and 6 set, every 0.6 s. These are neither on nor dimmed; a reader should hold its last state through them — *Built in 7.6.0 for the learn blink (bit 6, modes `02`/`03`): the output holds its state. Bit 2 stays a hypothesis, not used* |
| **Kind bit 4 — on after start** | `docs/protocol`, section 6 | The add-on starts from its persisted state. An output of this kind comes on by itself after every power loss and an output without it comes back off, so after a blackout the persisted state is wrong in a way the kind byte predicts |
| ~~**Bloc 9 supply voltage `0204`**~~ | — | A per-module supply reading in 0.1 V. Its drift away from the battery voltage preceded two collapses of the whole bus by hours — *Built in 7.6.0: diagnostic sensor per Bloc 9* |
| ~~**Heartbeat bytes 2–4**~~ | `bloc9-config-read-write.txt`, `bloc9-learn-session.txt` | They change when a module's configuration changes: a "this module was reconfigured" event for free — *Built in 7.6.0: diagnostic signature sensor and a reconfiguration warning* |
| **Display alarm `0012`** | `display-alarm-0012.txt` | The display's own tank and bilge alarms, as events — *7.6.0 logs it at info with its code; no entity while its meaning is a hypothesis* |
| **Clock `0008`** | `can-sd-bridge-swap.txt` | The bus clock (it is somebody's wall clock, not UTC) — *7.6.0 classifies it (no longer "unknown"); no entity* |
| ~~**Gateway relay streams `0E6x`**~~ | `gateway-service-poll-stops-relay.txt` | Tools filter them as noise. They say what the gateway is sending to NMEA 2000 — and their absence says it has stopped — *Built in 7.6.0: `gateway` device with an NMEA 2000 relay sensor* |

## Reading by asking (remote frames)

- ~~**Status at start-up.**~~ *Built in 7.7.0: `poll_state_on_start`,
  allowlist in `scheiber/src/scheiber/send_policy.py`.* A Bloc 9 answers a remote frame on `0216`, `0218`,
  `021A` (and `0204`) with the current frame. The add-on reads OFF for every
  output and every load sensor after a restart until something changes;
  three remote frames per module would settle it. This is what the
  Scheiber tool does when a device page opens, and nothing else happened on
  the bus when it did; `read_only` mode must still forbid it.
- **Never `096C`.** *7.7.0: the allowlist cannot build it and a test proves
  it.* One remote frame on the gateway's `096C` stops the relay
  to NMEA 2000 until a second poll or a power cycle. Any generic "poll every
  identifier" helper must exclude it.

## Reading the configuration (ISO-TP)

*Built in 7.8.0 behind `allow_configuration_read` (default off), on demand
from the setup UI only, no write path; not released before a bench test
(`plan/configuration-read-bench-test.md`). The kind byte is shown, not used
to correct the persisted state after a blackout.*

A read of identifier `0000` returns a module's whole image and changes
nothing (every repeated read in five weeks was identical). From the image:

- **the bindings** — which button of which surface or AirSwitch does what to
  which output. That is the mapping `button_discovery` infers from echoes,
  complete and without anyone pressing anything;
- **the function codes** — which outputs the vessel's own display shows and
  under which function, a starting point for names;
- **the kind byte** per output.

It would make set-up a read instead of a guided session. It needs an ISO-TP
reassembler (`bloc9-config-read-write.txt` is the test), about 170 frames per
module, and a decision that the add-on may speak to modules as the display
node does (requester `04 1C 00`). Not known: whether a read while the
display itself has a device page open collides.

## Never from the add-on

Image writes (`2E`), learn sessions (`000C`/`000A`/`040A`), source selection
(`0242`), SD card operations (`0802`). Each changes the installation; the
captures show how an installer's tool does it and that is all they are for.

## Not known

- The load threshold in amperes.
- What verb `2` of a binding does (**[H]** on) and what state bit 2 means.
- Why the gateway's AC stream stops for days.
- Whether the display's seven bound buttons are ever sent as presses (no
  `04001C00` press frame in five weeks; the display switches with `0236`).
