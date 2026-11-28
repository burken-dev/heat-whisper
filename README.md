# HeatWhisper

Heat Whisper is a software that lets you read and control your heat pump locally. The main focus is to integrate Nibe heatpumps from the F-series to Home Assistant. It is possible to configure Heat Whisper to communicate over MQTT to support other systems apart from Home Assistant.

This project doesn't include any logic for smart control itself, the purpose is instead to expose any supported register to be read or written to by the smart home system of your choice. If you are running e.g. Home Assistant you can set up your control logic based on electricity prices, weather forecast, solar production and whatever you like.

The project is based on ESPHome and emulates Nibe's own Modbus 40-unit by communicating with the heat pump over RS485.

## Works with

HeatWhisper is a zero-logic local bridge designed to plug directly into external energy optimizers and smart home platforms:

- **[Home Assistant](https://www.home-assistant.io/)** — Native [ESPHome](https://esphome.io/) API with zero-config discovery and automatic per-device Noise encryption.
- **[EnergyWizard](https://github.com/murre87/energywizard)** ([setup guide](docs/integrations/energywizard.md)) — Can consume the model-supported default sensors; using `curve_offset: number.heatwhisper_heat_offset_s1` requires CONTROL mode and an explicit writable selection.
- **[EffektGuard](https://github.com/enoch85/EffektGuard)** ([setup guide](docs/integrations/effektguard.md)) — Can consume the default outdoor, supply, return, room, degree-minute, electrical-addition, and priority sensors; offset control requires explicit opt-in.
- **[EMHASS](https://github.com/davidusb-geek/emhass)** ([setup guide](docs/integrations/emhass.md)) — Expose temperature/power sensors by default; automate heat offset, hot water comfort mode, or additive heating only after HA pairing and CONTROL enablement.
- **[MQTT](https://mqtt.org/) / [Node-RED](https://nodered.org/)** — Opt-in MQTT broker support in `packages/base.yaml` with automatic Home Assistant discovery and per-entity state topics.

**EEPROM protection:** HeatWhisper deduplicates no-op writes (comparing against the pump's last known register state) and coalesces rapid pending updates in firmware, protecting your NIBE EEPROM when external optimizers resend identical setpoints on 1–5 minute loops.

You can support the project by:
* Joining as a developer
* Using one of the affiliate-links to purchase a compatible board
* Using my Tibber link: https://invite.tibber.com/bdh8hhil if you're thinking about switching to them

# Supported boards

Boards: ESP32-S3 RS485-CAN (`heatwhisper_esp32_s3_rs485.yaml`), ESP32 (`heatwhisper_esp32.yaml`), and Raspberry Pi Pico W (`heatwhisper_pico_w.yaml`).

Recommended board is the Waveshare ESP32-S3 with RS485/CAN, it requires no soldering and no addons and is as close to plug n' play as you can get. You get the device, connect it to a computer using USB, flash the board directly from the web and wire it as instructed below and you're all set!

You can support the project by using an affiliate link to purchase your esp-board:
- https://link.amazon/B0dxQyUfV (Recommended Waveshare ESP32-S3 With RS485)

*As an Amazon Associate, I earn from qualifying purchases*

Or go to Amazon/AliExpress or any other place where you can find ESP32 boards and look for "waveshare esp32-s3 rs485".

For other ESP32-boards or Raspberry pi pico W you need to get a RS485 HAT as well as a converter for handling 12V to board input voltage.

## Supported heat pumps

Brand: **NIBE** F-series.

Auto-detected from the pump's announcement frame — no model setting needed. If your model is not listed, the bridge still runs with ten conservative default sensors and no writable controls.

| Family | Models |
|---|---|
| F ground-source | F1145, F1155, F1245, F1255, F1345, F1355 |
| F exhaust-air | F370, F470, F730, F750 |
| Indoor modules | VVM225, VVM310, VVM320, VVM325, VVM500 |

The default firmware catalog compiles **NIBE F/VVM stable** only (exactly the 15 models in the table above) and offers those same 15 models in the runtime picker. All other brands/models (including `SMO40`, `VVMS320`, `S1255`, `Thermia_Genesis`, `Lambda_EUL`, `Daikin_Altherma3`, `Mitsubishi_Ecodan`, `Dimplex_WPM`, etc.) and Modbus-RTU are experimental and require `experimental_models: true`.

## What you need
Prerequisites
- NIBE pump with a free RS485 port
- Home Assistant (or other smart home system that works with ESPHome or has MQTT-support)

Hardware
- [Waveshare ESP32-S3 with RS485](https://link.amazon/B0dxQyUfV) (affiliate link) - This device includes everything you need!

OR

- ESP32, ESP32-S3, or Raspberry Pi Pico W
- RS485-to-TTL transceiver (pump RS485 A/B → transceiver → MCU UART, 9600 8N1)
- Voltage converter 12v -> board input voltage

| Board | TX | RX | Flashing |
|---|---|---|---|
| ESP32 (`esp32dev`) | GPIO17 | GPIO16 | `esphome run` or web flasher |
| ESP32-S3 RS485-CAN (`esp32-s3-devkitc-1`) | GPIO17 | GPIO18 (EN GPIO21) | `esphome run` or web flasher |
| Pico W (`rpipicow`) | GPIO4 | GPIO5 | `firmware.uf2` via USB mass-storage (BOOTSEL) |

Optional `flow_control_pin` under `heatwhisper:` (e.g. GPIO18) for DIY transceivers needing manual direction control. Without it, an auto-direction transceiver is assumed. This is separate from the ESP32-S3 RS485-CAN package, which sets UART-level `flow_control_pin: GPIO21` in `packages/esp32_s3_rs485.yaml` (onboard transceiver needs manual DE — not auto-direction).

## Getting started (single flash, no secrets file)

### 1. Flash from the browser

Go to the GitHub Pages flasher [Stable](https://burken-dev.github.io/heat-whisper/) or [Beta](https://burken-dev.github.io/heat-whisper/beta/), connect to the board using USB and click "Connect". The manifest picks ESP32 vs ESP32-S3 automatically. After flashing, click **Configure Wi-Fi** (Improv over USB). There is no fallback AP or captive portal; if Wi-Fi setup is skipped, repeat Improv over USB.

Local build instead: `esphome run heatwhisper_esp32_s3_rs485.yaml` (or `heatwhisper_esp32.yaml`). No `secrets.yaml` needed — the universal image uses Home Assistant runtime API encryption (`api: encryption: {}` + `provisioning:`), has no open native/web upload OTA, and keeps port 80 locked until you explicitly unlock it from Home Assistant. Power users who prefer static compile-time secrets and encrypted native OTA can switch to `packages/security_hardened.yaml` (see Security & Hardening).

### 2. Wire it up

![Wiring Waveshare ESP32-S3-RS485-CAN to NIBE F750 (AA3-X4)](docs/pics/wiring_esp32_s3_f750.png)

With the recommended **Waveshare ESP32-S3-RS485-CAN**, installation is just **4 screw-terminal wires** — no soldering, no external RS485 transceiver, and no separate power supply (its 7–36 V input runs directly off the heat pump's 12 V bus):

| NIBE F750 (`AA3-X4`) | Signal | Waveshare ESP32-S3-RS485-CAN |
|---|---|---|
| **Pin 12** | `+12V` | **`VCC` (`DC 7~36V`)** *(top right)* |
| **Pin 9** | `GND` | **`GND` (`DC 7~36V`)** *(top, next to `VCC`)* |
| **Pin 11** | `RS485 A` | **`A+` (`RS485`)** *(bottom right)* |
| **Pin 10** | `RS485 B` | **`B-` (`RS485`)** *(bottom, next to `A+`)* |

*(Leave CAN `H`/`L` unconnected. Unclip the case and move the onboard **RS485 `120R`** jumper to **ON** for a single-drop bus. Unplug USB-C after flashing.)*

1. Turn off the heat pump.
2. Remove the top cover (like when you're about to clean the filter).
3. Look on the bottom of the heat pump, unscrew the two screws, and lift the front cover off.
4. Open the latch and connect the 4 wires to `AA3-X4` as shown in the diagram and table above.
5. Power on the heat pump and check that HeatWhisper powers up.
6. Hold down the "back" button until the service menu appears, go to **5.2**, and activate **MODBUS 40**.

Using another NIBE model (`F1145`, `F1245`, `F1345`, `VVM`, etc.)? Check the MODBUS 40 [installation manual](https://assetstore.nibe.se/hcms/v2.4/entity/document/23567/storage/MDIzNTY3LzAvbWFzdGVy/download/Installat%C3%B6rshandbok_Tillbeh%C3%B6r_MODBUS%2040_031725-10.pdf) for your model's terminal block (`AA3-X4:9–12` on most F/VVM models; `X6` or `AA101-X10` on F1345/F1355).

**Using a DIY ESP32 or Pico W instead?** The heat pump supplies **12 V** on pin 12, so use a 12 V-to-5 V/3.3 V buck converter to power the board and wire pump RS485 A/B → external RS485 transceiver → MCU UART pins from the table above (power the transceiver at 3.3 V or 5 V per module).

### 3. Add it to Home Assistant

Settings → Devices & Services → ESPHome — the node appears automatically. Click **Add** within 15 minutes of boot (power-cycle if the provisioning window expired). Home Assistant automatically generates and saves a unique 32-byte Noise encryption key (`CLAIMED` mode), locking the API to your Home Assistant instance.

On first boot before the pump announces itself, HeatWhisper exposes ten conservative read-only fallback sensors. Once the pump sends its `0x6D` model announcement (`Heat Pump Model`), HeatWhisper saves the model and automatically reboots once to expose all up to 17 model-supported default sensors. No model setting or Modbus vs NIBE choice is needed for NIBE pumps.

**Caveat:** Don't get greedy with settings and changing them to new values too often! Think hours instead of minutes when creating your logic to not wear out the EEPROM in the Nibe. (Repeated identical writes are automatically deduplicated in firmware.)

### 4. Pick registers or enable pump control

1. In Home Assistant, turn ON **Unlock Register Picker** on the HeatWhisper device (it auto-locks after 15 minutes).
2. Open `http://<node>/heatwhisper/registers`.
3. To enable pump writes, tick the confirmation box in **Heat Pump Control**, click **Enable Heat Pump Control**, and press **Restart HeatWhisper** in Home Assistant (`CONTROL` mode).
4. Check the registers to expose (max 50), uncheck **Read-only (sensor)** on the specific controls you want writable, save, and press **Restart HeatWhisper** in Home Assistant. The selection is stored in flash and survives OTA; entries absent from the active model are skipped on load. See [NIBE security & migration](docs/nibe-security-migration.md) for full details and recovery.

Defaults contain up to 17 model-supported registers, but every default is a sensor in `UNCLAIMED` and `CLAIMED` modes. Even in `CONTROL` mode, default control-capable registers remain sensors unless a saved selection explicitly enables them. Register `43005` (degree minutes) requires an explicit v2 opt-in; legacy v1 selections keep it read-only.

Registers are categorized into four safety tiers (`Read-only`, `Control`, `Installer`, and `High Risk`). `Installer` and `High Risk` registers are hidden behind an opt-in checkbox by default (unless already enabled or matched by an exact 4–5 digit register search), and enabling any writable `Installer`, `High Risk`, or unclamped (`No range`) register shows one summary confirmation on Save. Any `R/W` register can also be toggled to **Read-only (sensor)** in the picker so you can monitor it in Home Assistant without exposing write controls; registers missing catalog `min`/`max` bounds default to Read-only and fall back to integer type bounds if explicitly made writable.

The page also holds the other runtime settings (all saved to flash, reboot to apply): NIBE model pin / Autodetect, Modbus-RTU setup (see below), **Disable Pump Control**, and `Reset pump alarm`. Alarm reset is explicit, writes `1` to `45171` without deduplication, and is available in **CONTROL + native NIBE (protocol 0) only** with a healthy bus. Startup never resets alarms automatically, except a one-shot reset after a firmware update when the live alarm reads exactly `251` (Modbus comm loss).

### Security, Hardening & Support Policy

- **Not for internet exposure:** HeatWhisper is strictly for a trusted local LAN/VLAN with Home Assistant. Never expose ports `80` or `6053` to the internet or untrusted networks; see [SECURITY.md](SECURITY.md) for reporting vulnerabilities privately.
- **Three-state security model (`UNCLAIMED` → `CLAIMED` → `CONTROL`):**
  - `UNCLAIMED`: initial boot before Home Assistant provisions an API Noise key (15-min `provisioning:` window). All exposed registers stay read-only sensors; port-80 picker edits and firmware upload return `403`.
  - `CLAIMED`: Home Assistant has provisioned a unique 32-byte Noise API key. Unauthenticated LAN API clients are blocked; port-80 picker edits, mode changes, and control enablement stay locked until **Unlock Register Picker** is turned ON in Home Assistant (auto-locks after 15 minutes). Custom `.ota.bin` upload on universal ESP32/S3 images is gated separately by **Unlock Firmware Upload** (auto-locks after 5 minutes and relocks automatically after one upload attempt).
  - `CONTROL`: explicitly confirmed in the unlocked picker (followed by reboot); even then, default registers stay sensors unless explicitly saved as writable.
- **USB-only provisioning/recovery & update trust boundary:** There is no fallback AP, captive portal, native push OTA (`platform: esphome`), or always-on web OTA on universal images. Wi-Fi setup and key recovery use **Improv over USB** or USB erase/reflash. Universal ESP32/S3 builds provide Home Assistant's **Update Channel** (`Stable` / `Beta`) selector for HTTPS pulls from GitHub Pages (`MD5` corruption check) plus the separate HA-gated **Unlock Firmware Upload** 5-minute `.ota.bin` window for custom builds; Pico W uses manual `.uf2`. Power users compiling locally who want static secrets (`!secret heatwhisper_api_key`), encrypted native OTA, and no public `http_request` or web upload can use `packages/security_hardened.yaml`.
- **References:** [Security & migration](docs/nibe-security-migration.md) · [Compatibility matrix](docs/nibe-compatibility.md) · [Hardware-in-loop checklist](docs/testing/hardware-in-loop.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [Security policy](SECURITY.md).

### Troubleshooting

- No values? Check A/B wiring (try swapping), inspect Home Assistant logs (switch `Log Level` to DEBUG), and re-check the pump port.

## Entity & Register Reference

All three board configs (`heatwhisper_esp32.yaml`, `heatwhisper_esp32_s3_rs485.yaml`, `heatwhisper_pico_w.yaml`) share `name: heat-whisper` and `friendly_name: HeatWhisper`, so Home Assistant entity IDs and the `heat-whisper.local` mDNS hostname are identical on every supported board.

> **Upgrading from an older ESP32-S3 or Pico W build?** Earlier releases used `heat-whisper-s3` / `heat-whisper-pico`. After updating, the mDNS hostname unifies to `heat-whisper.local`; existing Home Assistant entity IDs already stored in Home Assistant's entity registry remain intact.

Created at first boot (**up to 17 registers** supported by the active model, all as sensors by default; saved selections live in NVS flash and survive OTA — devices with a saved custom selection keep their valid rows):

| Register | HA Entity ID | Type / Unit | Values / Notes |
|---|---|---|---|
| `40004` | `sensor.heatwhisper_bt1_outdoor` | `sensor` (`°C`) | BT1 outdoor temperature (0.1 °C) |
| `40008` | `sensor.heatwhisper_supply_temp_s1` | `sensor` (`°C`) | Supply temperature, climate system 1 (0.1 °C) |
| `40012` | `sensor.heatwhisper_return_temp` | `sensor` (`°C`) | Return temperature (0.1 °C) |
| `40013` | `sensor.heatwhisper_hot_water_top_bt7` | `sensor` (`°C`) | Hot water top temperature BT7 (0.1 °C) |
| `40014` | `sensor.heatwhisper_hot_water_bt6` | `sensor` (`°C`) | Hot water load temperature BT6 (0.1 °C) |
| `40033` | `sensor.heatwhisper_room_temp_s1` | `sensor` (`°C`) | Room temperature BT50, climate system 1 (0.1 °C) |
| `43005` | `sensor.heatwhisper_degree_minutes` | `sensor` | Degree minutes (`-3000`…`3000`, step `0.1`); read-only unless a saved v2 selection explicitly opts in under CONTROL |
| `43009` | `sensor.heatwhisper_calculated_supply` | `sensor` (`°C`) | Calculated supply temperature, S1 (0.1 °C) |
| `43084` | `sensor.heatwhisper_electrical_addition_power` | `sensor` (`kW`) | Internal electrical addition power (0.01 kW) |
| `43086` | `sensor.heatwhisper_operating_priority` | `sensor` | Operating priority code: `10`=Off, `20`=Hot Water, `30`=Heat, `40`=Pool, `41`=Pool 2, `50`=Transfer, `60`=Cooling |
| `45001` | `sensor.heatwhisper_alarm` | `sensor` | Active alarm code (`0` = no alarm) |
| `47011` | `sensor.heatwhisper_heat_offset_s1` | `sensor` | Heat curve offset S1 (`-10`…`10`, step `1`); number only after explicit writable selection under CONTROL |
| `47041` | `sensor.heatwhisper_hot_water_comfort_mode` | `sensor` | `Eco` (`0`), `Normal` (`1`), `Luxury` (`2`), `Smart` (`4`); select only after explicit writable selection under CONTROL |
| `47370` | `sensor.heatwhisper_allow_additive_heating` | `sensor` | Allow additive heating (`0`/`1`); switch only after explicit writable selection under CONTROL |
| `47371` | `sensor.heatwhisper_allow_heating` | `sensor` | Allow heating (`0`/`1`); switch only after explicit writable selection under CONTROL |
| `47387` | `sensor.heatwhisper_hot_water_production` | `sensor` | Hot water production (`0`/`1`); switch only after explicit writable selection under CONTROL |
| `48132` | `sensor.heatwhisper_temporary_lux` | `sensor` | `Off` (`0`), `3h` (`1`), `6h` (`2`), `12h` (`3`), `One time` (`4`); select only after explicit writable selection under CONTROL |

### Built-in device entities

| Name | HA Entity ID | Kind | Notes |
|---|---|---|---|
| `Heat Pump Model` | `sensor.heatwhisper_heat_pump_model` | diagnostic `text_sensor` | Autodetected from pump `0x6D` announcement (empty until heard) |
| `HeatWhisper version` | `sensor.heatwhisper_heatwhisper_version` | diagnostic `text_sensor` | Firmware release tag (or `"dev"` for local builds) |
| `HeatWhisper Security Mode` | `sensor.heatwhisper_heatwhisper_security_mode` | diagnostic `text_sensor` | `unclaimed`, `claimed`, or `control` |
| `Log Level` | `select.heatwhisper_log_level` | config `select` | Runtime ESPHome log level |
| `Unlock Register Picker` | `switch.heatwhisper_unlock_register_picker` | config `switch` | Opens port-80 picker edits for 15 minutes (`CLAIMED` / `CONTROL` only) |
| `Restart HeatWhisper` | `button.heatwhisper_restart_heatwhisper` | config `button` | Reboots the bridge (over encrypted HA API) |
| `Reset Heat Pump Alarm` | `button.heatwhisper_reset_heat_pump_alarm` | config `button` | **CONTROL + native NIBE (protocol 0) only**, healthy bus required; writes `1` to `45171` without deduplication. No automatic reset at startup, except a one-shot reset after a firmware update when the live alarm reads exactly `251`. |
| `Firmware Update` | `update.heatwhisper_firmware_update` | `update` | Universal ESP32/S3: manual public HTTPS manifest (triggered via encrypted HA API). `security_hardened` uses encrypted native OTA; Pico W uses manual `.uf2`. |

Smart-control recipe (only after CONTROL is enabled and these rows are explicitly saved as writable): cheap/solar surplus → raise `47011` (`+2`…`+3`) and set `47041` = `Luxury`, ensure `47371`/`47370` = ON; expensive → lower `47011`, set `47041` = `Eco`, set `47370` = OFF. Prefer `number.heatwhisper_heat_offset_s1` (`47011`) over raw `43005` writes; `43005` stays a sensor unless explicitly opted in.

## Configuration

```yaml
heatwhisper:
  id: heatwhisper_bridge
  uart_id: heatwhisper_uart
  # flow_control_pin: GPIO18  # heatwhisper-level DE pin for DIY transceivers (S3 package uses UART-level GPIO21 instead)
  # extra_poll: [10001]    # poll-without-entity (sniffing)
```

Writes to addresses below 20000 (1xxxx range) are dropped by design.

MQTT (off by default — uncomment block at bottom of `packages/base.yaml`): each entity publishes to its native state topic automatically. Optional `topic_prefix: "heatwhisper"`; HA discovery is automatic, `discovery: false` disables it.

## Bus health and write status

`HeatWhisper Bus Healthy`, `HeatWhisper Bus Age Seconds`, `HeatWhisper Last Write Register`, and `HeatWhisper Last Write Status` are diagnostic entities. Freshness advances only after a decoded NIBE data frame, a successfully decoded Modbus read, or a validated Modbus write ACK; MODBUS40 poll slots and model announcements do not count. After 120 seconds without fresh NIBE data (30 seconds for Modbus-RTU), telemetry becomes unavailable and all writes are blocked until fresh pump data returns. Controls keep their last observed value; issuing a command does not publish an optimistic value as confirmed state.

Write status progresses through `pending`, `sent`, `accepted` (protocol acknowledgement where available), `confirmed`, or `failed`. `CONFIRMED` means a later readback arrived from the same register. It is not proof that the requested raw value was applied: the pump may clamp, reject, or revert a value, and the readback may differ. A sent frame or Modbus acknowledgement alone is not physical-state confirmation.

## Modbus-RTU and experimental models (`experimental_models: true`)

Default is NIBE slave with autodetect — most users stop here. Modbus-RTU and non-NIBE/experimental models (`SMO40`, `VVMS320`, `Lambda_EUL`, `Thermia_Genesis`, `Daikin_Altherma3`, `Mitsubishi_Ecodan`, `Dimplex_WPM`, etc.) are disabled in default builds and require opting in via YAML:

```yaml
heatwhisper:
  experimental_models: true
  protocol: modbus_rtu
  model: F750        # required in modbus mode
  modbus_address: 1  # peer address
```

Picker-based mode changes require a known active model. For a fresh or unknown MODBUS40 install, set `protocol` and `model` in YAML and flash (plus `experimental_models: true`); the picker cannot bootstrap an unknown model. Once a known model is active and `experimental_models: true` is compiled in, the picker can switch between supported NIBE and Modbus-RTU transports and reboot without recompiling.

**Experimental Modbus-RTU caveats:**
- **Static YAML `uart:` settings:** `transports.json` baud/parity metadata is not applied dynamically; configure matching `baud_rate`, `parity`, and `flow_control_pin` in your board YAML.
- **`FC01` / `FC02` skipped:** coil (`FC01`) and discrete-input (`FC02`) reads (for example in `Thermia_Genesis`) are logged and skipped rather than coerced into `FC03`.
- **Single-register `FC16` writes only:** multi-register block writes (for example `Lambda_EUL` `3006–3009`) are not implemented.

Nibe MODBUS40 wiring: MODBUS40 accessory X2 terminals → RS485 A/B transceiver, 9600 8N1; enable MODBUS40 in the pump installer menu. Writes to MODBUS40 models use single-register FC16 only, never FC06 (enforced from `transports.json` `write_fc`). The picker (`/heatwhisper/registers`) tags each model with `"proto": "nibe"|"modbus"` and, in modbus mode, lists the configured model's registers.

## Build / test / release

```bash
pip install -r requirements.txt   # pinned ESPHome (same version CI uses)
python -m pytest tests/ -v
esphome config heatwhisper_esp32.yaml
esphome config heatwhisper_esp32_s3_rs485.yaml
esphome config heatwhisper_pico_w.yaml
esphome compile heatwhisper_esp32.yaml
# clear .esphome/build/heat-whisper between different boards (all share name: heat-whisper)
esphome compile heatwhisper_esp32_s3_rs485.yaml
esphome compile heatwhisper_pico_w.yaml
```

CI (`.github/workflows/build.yml`): pytest → `esphome config` + `compile` all three boards → artifacts on tags attached to the GitHub release + deployed to GitHub Pages (web flasher).

**Staying current with ESPHome:** the ESPHome version is pinned in `requirements.txt`. Dependabot opens a weekly PR when a new stable ESPHome is out (plus PRs for GitHub Actions updates); PR CI runs the tests and compiles all boards. Merging an ESPHome bump to `main` automatically tags and publishes a **beta** (`.github/workflows/beta-on-bump.yml` → `scripts/release.sh beta auto`). Promote to stable manually with `scripts/release.sh stable patch|minor|major`.

## Troubleshooting

- No values? Check wiring (try swapping A/B), check Home Assistant logs (switch `Log Level` to DEBUG), confirm the pump port is enabled.
- Writes ignored for addr < 20000: dropped by design, never sent.
- `Heat Pump Model` empty: no known pump announcement has arrived yet. The ten read-only fallback sensors are already available; unknown models remain read-only.
- Picker says reboot required: a different model was announced after model-specific entities were created. Existing entities and picker rows stay on the frozen active model; reboot to rebuild for the newly announced model. On first detection from fallback-only mode, a known model triggers a one-time automatic reboot.
- Write rejected: confirm CONTROL is enabled after reboot, the row was explicitly saved as writable, the active model permits it, and `HeatWhisper Bus Healthy` is true.
- Picker buttons disabled / `403 picker locked`: turn ON **Unlock Register Picker** in Home Assistant (auto-locks after 15 minutes).
- Wi-Fi wrong or Home Assistant lost encryption key? Re-run Improv over USB or reflash/erase over USB. There is no fallback AP or captive portal.

## Thanks to
This project is inspired by [NibePi](https://github.com/anerdins/nibepi). Big thanks for the register mappings and such!

License: MIT. Register maps vendored under their own MIT license (`components/heatwhisper/models/LICENSE`).
