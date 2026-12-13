# Scheiber

## How it works

This add-on connects a Scheiber SocketCAN bus interface to Home Assistant using
MQTT Discovery.

At runtime it:

1. reads Scheiber CAN traffic from the configured Linux CAN interface,
2. decodes supported devices such as Bloc9 outputs,
3. publishes state and availability to MQTT topics,
4. exposes configured entities to Home Assistant through MQTT Discovery.

When the setup UI is enabled, the add-on also provides an ingress page inside
Home Assistant for:

- discovering likely Bloc9 devices from live traffic,
- guiding physical button setup with repeatable countdown-based captures,
- editing and validating `scheiber-config.yaml`,
- testing mappings before saving them,
- grouping multiple Bloc9 outputs under one logical Home Assistant light, switch, or pulse button by reusing the same `entity_id`.

## First start

1. Add the repository URL in **Settings -> Add-ons -> Add-on Store -> Repositories**.
2. Install **Scheiber**.
3. Configure MQTT access and the correct CAN interface.
4. Start the add-on.
5. Open the add-on UI in Home Assistant to discover devices and save your
   `scheiber-config.yaml`.
   Use the **Helper** tab when you want to stand in front of a real button and
   teach the add-on which Bloc9 output or logical light, switch, or pulse it controls.
6. Once configured, Home Assistant will create entities automatically through
   MQTT Discovery.

## Configuration

| Option | Description | Default |
|---|---|---|
| `can_interface` | SocketCAN interface to monitor and control. The add-on brings up only this interface (250 kbit/s) and leaves other CAN interfaces alone | `can1` |
| `mqtt_host` | MQTT broker hostname | `localhost` |
| `mqtt_port` | MQTT broker port | `1883` |
| `mqtt_user` | MQTT username | `mqtt_user` |
| `mqtt_password` | MQTT password | `mqtt` |
| `mqtt_topic_prefix` | MQTT discovery/state prefix | `homeassistant` |
| `log_level` | Logging verbosity | `info` |
| `data_dir` | Directory for persisted state and runtime data | `/data` |
| `config_file` | Scheiber entity configuration file path | `/config/scheiber-config.yaml` |
| `web_ui_enabled` | Enable the ingress setup UI | `true` |
| `mcp_server_enabled` | Enable MCP access for AI-assisted setup and CAN inspection | `false` |
| `allow_configuration_read` | Let the setup UI read a Bloc9's configuration over the bus when you ask (see "Reading a module's configuration"). Not yet bench-tested; leave off unless you are testing it | `false` |
| `poll_state_on_start` | Read each configured Bloc9's and SourceSelector's state by remote frame when the add-on starts (see "State at start-up") | `true` |

## Example `scheiber-config.yaml`

```yaml
devices:
  - type: bloc9
    bus_id: 7
    name: Salon Bloc9
    lights:
      s1:
        name: Salon Working Light
      s2:
        name: Salon Reading Light
    switches:
      s3:
        name: Water Pump
    pulses:
      s4:
        name: Flybridge Door Close
        entity_id: flybridge_door_close
  - type: bloc9
    bus_id: 8
    name: Aft Bloc9
    lights:
      s2:
        name: Underwater Light Starboard
        entity_id: underwater_light
```

Only outputs you explicitly configure are exposed to Home Assistant. If two or
more Bloc9 outputs share the same light, switch, or pulse `entity_id`, the
bridge publishes them as one logical Home Assistant entity.

## Home Assistant behavior

- Entities are created via MQTT Discovery.
- All configured entities belong to a single Scheiber device in Home Assistant.
- State is retained across restarts from the add-on data directory.
- The setup UI is available through Home Assistant ingress when
  `web_ui_enabled` is turned on.

### Load sensing

A Bloc9 reports, next to the on/off state of an output, whether load current flows on it (bit 3 of the output's state byte). The add-on publishes this as `binary_sensor.<entity_id>_load` for every configured switch and light:

- For switches the sensor is enabled and has device class `running`. On an output that is always on, such as a freshwater pressure pump or an automatic bilge pump, it is ON exactly while the pump runs. Use it for automations: a bilge pump that runs at all, a freshwater pump that runs for minutes.
- For lights the sensor has device class `power` and is disabled by default.

The load is a yes/no signal with a threshold inside the Bloc9, not a current measurement. Small consumers stay below the threshold. The sensor turns ON at once and OFF two to three seconds after the load is gone, so a signal that flickers at the threshold counts as one run. After an add-on restart it reads OFF until the Bloc9 sends its next status frame.

### State at start-up

A Bloc9 sends an output's status only when it changes. Without help, every output and load sensor would show its persisted state (or OFF) after a restart until it next changes.

With `poll_state_on_start: true` (the default) the add-on first shows the persisted state as before, then asks each configured Bloc9 and SourceSelector for its current status, the way the Scheiber service tool does when it opens a device page: one remote frame per status, 4 per Bloc9 and 6 per SourceSelector, 50 ms apart. The answers arrive within milliseconds and correct the persisted state, so within about a second per four modules the lights, switches and load sensors in Home Assistant show what the boat really does. An output that was switched by hand while the add-on was down shows its real state at once. The same poll runs again after the setup UI applies a changed configuration, and for one Bloc9 when one of its outputs recovers from a stale report.

The poll changes nothing on the modules; it is a request to report. It is never sent in read-only mode. Only the identifiers in `scheiber/src/scheiber/send_policy.py` can be polled, and the gateway's `0x096C` (which stops its relay to NMEA 2000) can never be. Set the option to `false` to keep the add-on from sending anything but your commands.

### Reading a module's configuration

With `allow_configuration_read: true` each configured Bloc9 card in the setup UI has a button "Read this module's configuration". Pressed, the add-on reads the module's configuration image over the bus the way the Scheiber display does (about 170 frames, five seconds) and shows, as proposals:

- which button of which keypad, display, wired panel or AirSwitch does what to which output, and whether the module acts on the press or the release (the mapping the AirSwitch discovery otherwise learns from presses);
- each output's kind, and whether it comes on by itself after a power loss or comes back off;
- each output's function code, the code under which the Scheiber display lists it.

An AirSwitch binding that is not yet in your configuration can be added with one click ("Add AirSwitch button"). Nothing else is written, to your configuration or to the module: the add-on cannot write a module's configuration at all.

The read happens only when you press the button, one module at a time; never at start-up and never on a timer. It is refused in read-only mode. The MCP server does not offer it.

**Not yet tested on a boat.** The add-on reads as the display's own node (`1C00`). It waits for a second of silence on the configuration families before it asks and stops the read as soon as another transfer appears, but whether a read collides with the display while someone has a device page open there is not known. Until it has been bench-tested, leave the option off. What to watch for in a test is in `plan/configuration-read-bench-test.md`.

### AirSwitch buttons

Each configured AirSwitch button is an `event` entity with three event types:

- `press` when the contact closes, as before 7.6.0. It comes before any light changes, and also for a hold.
- `short_press` when the contact opens again within 0.6 s. A Bloc9 toggles a bound output on the release, so this is the event that matches what the boat does.
- `long_press` once the contact has been held for 0.6 s. A Bloc9 dims a bound light from that moment instead of toggling it.

A hold gives `press` then `long_press` and no `short_press`.

### Module diagnostics

Without any configuration the add-on publishes, in the diagnostic category:

- `sensor.scheiber_bloc9_<bus>_supply_voltage` for every configured Bloc9: the module's own supply voltage in 0.1 V steps, sent by the Bloc9 when it changes. On a healthy system it follows the battery; a supply that sags away from the battery voltage preceded two collapses of the whole bus by hours. It stays empty until the Bloc9 sends its first reading.
- `sensor.scheiber_<type>_<bus>_configuration_signature` for every configured Bloc9, Bloc7, SourceSelector and gateway: bytes 1-4 of the module's heartbeat in hex. When bytes 2-4 change the add-on logs a warning that the module was reconfigured; in five weeks of captures they changed after an installer's tool wrote a module's configuration and at the end of a learn session, and at no other time.

### CAN/NMEA 2000 gateway

Add a device of type `gateway` (the setup UI proposes it when it hears the gateway's heartbeat) and the add-on publishes `binary_sensor.scheiber_gateway_<bus>_nmea2000_relay`, device class `running`:

- ON while the gateway relays Scheiber's batteries, tanks and AC to NMEA 2000 (its `0x0E60`-`0x0E66` streams, once a second).
- OFF when no relay frame has come for 5 s while the gateway's heartbeat goes on. A service tool that opens the gateway's page sends a poll that stops the relay until a second poll or a power cycle, and tank and battery readings vanish from NMEA 2000 meanwhile. The add-on logs a warning when it sees that poll.
- Unavailable while the gateway is not heard at all.

The AC stream alone has been seen missing for days while the others ran; the sensor stays ON as long as any stream arrives. The add-on sends nothing to the gateway.

### Learn sessions

While an installer teaches a button, the output being taught blinks (modes `02`/`03`). The add-on holds the output's last state and its load sensor through the blink instead of switching it every 0.6 s, and logs when the blink starts and ends.

## Safety notes

- Start by exposing only non-critical outputs.
- Keep emergency, navigation, and safety-critical circuits out of Home Assistant.
- The optional MCP server exposes configuration editing and live CAN inspection;
  enable it only temporarily during setup or reverse engineering.
- If `web_ui_enabled` is off, the management runtime is not started, so MCP
  access is not available.

## Support

- Project repository: <https://github.com/eburi/ha_addon_scheiber>
- Issues: <https://github.com/eburi/ha_addon_scheiber/issues>
