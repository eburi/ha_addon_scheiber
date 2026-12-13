# Capture excerpts, one per mechanism

Small `candump -L` excerpts cut from five weeks of captures on one vessel
(4 November – 13 December 2026). Each shows one mechanism of
[`../scheiber-bus.md`](../scheiber-bus.md) on
real frames, so that a decoder or a test can be built against it. The full
captures were deleted after these were cut; what is here is all that is kept.

Unless a row says otherwise the periodic traffic (heartbeats, measurements,
the gateway's relay streams, the clock) was filtered out, so the excerpts are
**not** complete bus traffic for their window. Timestamps are the capturing
machine's, in UTC epoch seconds. They are plain `.txt` files kept beside the reference on purpose:
`candump_data/` and `*.log` are ignored by this repository and `*.candump`
goes to Git LFS, and these are small enough to need neither.

| File | Window (UTC) | What it shows |
|---|---|---|
| `bloc9-config-read-write.txt` | 2026-11-18 15:30:26 – 15:33:09 | An installer's tool on the Bloc 9 at address 10: whole-image read over ISO-TP (`22 0000`, 1198 bytes to `00041C00`), remote-frame poll of the three status frames, a `0236` test of S5, the image written back (`2E`, 1202 bytes) with one function-code slot changed (`FFFF` → `4003` at image offset 1174), the acknowledgement `6E`, and a read of identifier `0008`. Includes the module's heartbeat, whose bytes 2–4 change after the write. Test material for an ISO-TP reassembler and an image decoder |
| `bloc9-learn-session.txt` | 2026-11-04 21:00:43 – 21:01:24 | A Bloc 9 at address 1 taught a keypad button: `000C`/`000A`/`0002` opening, the blinking output (modes `03`/`02`), `0410` polled by remote frame once a second, the presses, `040A` step and store, the closing broadcast, the first echo afterwards |
| `bindings-query.txt` | 2026-11-04 20:37:27 | `040C` asked for two surfaces and the sixteen `040E` answers of six modules |
| `airswitch-press-echo-lamp.txt` | 2026-11-18 15:38:13 – 15:38:21 | AirSwitch contacts pressed and released, the echo (`0408`, only when an output goes on), the lamp frames (`0402`) and the status changes — the module acts on the release |
| `airswitch-hold-dims.txt` | 2026-11-22 05:54:36 – 05:54:47 | One AirSwitch contact held 3.9 s: no toggle, the module ramps by itself up to full, pauses, and down again until the release |
| `keypad-pump-toggle-load.txt` | 2026-11-18 14:36:48 – 14:38:22 | A keypad button switching a pump output on and off twice: press, echo (on only), lamp frame, status with the load bit (`…0109`) |
| `load-bit-chatter.txt` | 2026-11-23 22:32:20 – 22:32:32 | State bit 3 toggling with every status frame on an output that stays on: a load at the sensing threshold. A reader must debounce it and must never read it as an on/off change |
| `generator-start.txt` | 2026-11-23 23:05:50 – 23:06:30 | `0246…#01` from the Scheiber display, the selector's start output for 29.9 s, run-signal bits, generator voltage arriving. All non-heartbeat frames of the selector, measurements included |
| `generator-stop.txt` | 2026-11-24 00:48:52 – 00:50:00 | `0246…#02`, the stop output for 59.9 s, the voltage going |
| `gateway-service-poll-stops-relay.txt` | 2026-11-04 14:26:33 – 14:26:42 | All frames of the gateway: the four relay streams, then one remote frame on `096C`, the two `096E` answers three seconds later — and no relay frame after the poll |
| `can-sd-bridge-swap.txt` | 2026-12-07 20:14:52 – 20:17:12 | The CAN/CAN-SD interface: the old unit's last test-pattern frames at address 0, the node coming back at address 1, its status polled, the `0802` command and the progress frames naming one module after another to 100 %. Includes the clock frames and their remote-frame polls |
| `display-alarm-0012.txt` | 18 – 23 November 2026 | Every `0012` frame of the display in a week: five raised/cleared pairs |

## What is in them

Module addresses, AirSwitch serial numbers and one module's configuration
image of one private vessel. No personal data. Do not add more than a test
needs.
