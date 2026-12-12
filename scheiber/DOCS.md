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
