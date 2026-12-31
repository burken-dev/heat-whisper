# HeatWhisper

Local, zero-logic ESPHome RS485 bridge that connects **NIBE F/VVM** heat pumps to **Home Assistant** (or opt-in MQTT) by emulating NIBE's MODBUS 40 accessory (`0x20`). HeatWhisper exposes pump sensors and optional writable controls so your own Home Assistant automations or energy optimizers decide when to heat, boost hot water, or shift loads.

<a href="docs/pics/waveshare_esp32_s3.jpg" title="Click to view full size"><img src="docs/pics/waveshare_esp32_s3.jpg" alt="Waveshare ESP32-S3-RS485-CAN" width="75"></a>

### Recommended Hardware: Waveshare ESP32-S3-RS485-CAN

The **Waveshare ESP32-S3-RS485-CAN** is plug-and-play—no soldering, no external RS485 transceiver, and no separate power supply:
- **4 screw terminals** wire straight to your NIBE heat pump (`VCC`, `GND`, `A+`, `B-`).
- **7–36 V power input** runs directly off the heat pump's 12 V RS485 bus.
- **Browser-flashed in ~1 minute** via USB-C with zero `secrets.yaml` or ESPHome CLI needed.

> Using a DIY ESP32 (`heatwhisper_esp32.yaml`), Raspberry Pi Pico W (`heatwhisper_pico_w.yaml`), static-key `packages/security_hardened.yaml`, MQTT, or `experimental_models: true`? See [docs/advanced-hardware.md](docs/advanced-hardware.md).

## Supported Heat Pumps

The default firmware catalog compiles **NIBE F/VVM stable** only (the 15 models below), auto-detected from the pump's `0x6D` announcement—no model setting needed. If your pump is not listed, HeatWhisper still boots with 10 conservative read-only fallback sensors and no writable controls.

| Family | Models |
|---|---|
| F ground-source | `F1145`, `F1155`, `F1245`, `F1255`, `F1345`, `F1355` |
| F exhaust-air | `F370`, `F470`, `F730`, `F750` |
| Indoor modules | `VVM225`, `VVM310`, `VVM320`, `VVM325`, `VVM500` |

The experimental `SMO40` controller map requires `experimental_models: true` (see [docs/advanced-hardware.md](docs/advanced-hardware.md)).

---

## 5-Step Quickstart (Waveshare ESP32-S3-RS485-CAN + NIBE F/VVM)

### 1. Flash & configure Wi-Fi from your browser

1. Open the GitHub Pages web flasher — **[Stable](https://burken-dev.github.io/heat-whisper/)** or **[Beta](https://burken-dev.github.io/heat-whisper/beta/)** — in desktop Chrome or Edge.
2. Connect the Waveshare ESP32-S3 via USB-C (leave the pump RS485 terminals disconnected while flashing) and click **Install**. The manifest detects ESP32 vs. ESP32-S3 automatically.
3. After flashing finishes, click **Configure Wi-Fi** (**Improv over USB**). There is no fallback AP or captive portal; if Wi-Fi setup is skipped, repeat Improv over USB.

*(Prefer to compile locally? `esphome run heatwhisper_esp32_s3_rs485.yaml` needs no `secrets.yaml`.)*

### 2. Wire 4 screw terminals to `AA3-X4`

![Wiring Waveshare ESP32-S3-RS485-CAN to NIBE F750 (AA3-X4)](docs/pics/wiring_esp32_s3_f750.png)

1. **Isolate mains power first:** Always switch off the 230/400 V circuit breaker / main isolator before removing the heat pump front cover. Remove the top panel (like cleaning the filter), undo the two bottom screws, and lift off the front cover.
2. Unclip the Waveshare case, set the onboard **RS485 `120R` jumper to ON** for a single-drop bus, and **unplug USB-C**.
3. Route a 4-wire cable (e.g., LiYY/EKKX) out through the heat pump's cable grommet and mount the Waveshare enclosure **on the wall outside the heat pump's grounded sheet-metal chassis** (just like NIBE's own MODBUS 40 box) for strong 2.4 GHz Wi-Fi reception and tool-free `BOOT`-button / USB-C access. Wire the 4 screw terminals to `AA3-X4` (leave CAN `H`/`L` unconnected):

| NIBE F750 (`AA3-X4`) | Signal | Waveshare ESP32-S3-RS485-CAN |
|---|---|---|
| **Pin 12** | `+12V` | **`VCC` (`DC 7~36V`)** *(top right)* |
| **Pin 9** | `GND` | **`GND` (`DC 7~36V`)** *(top, next to `VCC`)* |
| **Pin 11** | `RS485 A` | **`A+` (`RS485`)** *(bottom right)* |
| **Pin 10** | `RS485 B` | **`B-` (`RS485`)** *(bottom, next to `A+`)* |

4. Power the heat pump back on and verify the Waveshare board powers up.

Using another NIBE model (`F1145`, `F1245`, `F1345`, `VVM`, etc.)? Check the MODBUS 40 [installation manual](https://assetstore.nibe.se/hcms/v2.4/entity/document/23567/storage/MDIzNTY3LzAvbWFzdGVy/download/Installat%C3%B6rshandbok_Tillbeh%C3%B6r_MODBUS%2040_031725-10.pdf) for your terminal block (`AA3-X4:9–12` on most F/VVM models; `X6` or `AA101-X10` on F1345/F1355).

### 3. Enable MODBUS 40 on the heat pump (menu `5.2` / `5.2.4`)

1. Hold the **Back** button for 7 seconds until the service menu appears. Check menu **3.1** and verify your NIBE controller firmware is **`> 3000`**.
2. Navigate to menu **5.2** (or **5.2.4** on `F1345`, `F1355`, `SMO 40`, and `VVM 225/310/320/325/500`) and turn **MODBUS 40 ON**.
3. Leave any *unconnected* **RMU** systems **OFF**. An installed physical **NIBE RMU 40** room display (`0x19`) can remain active alongside HeatWhisper (`0x20`; max 2 accessories on `AA3-X4`).

### 4. Add to Home Assistant within 15 minutes of boot

1. In Home Assistant, open **Settings → Devices & Services → ESPHome** and click **Add** within 15 minutes of boot (power-cycle the board—or hold `BOOT` on ESP32/ESP32-S3 for 10 seconds—if you need to reopen the pairing window).
2. Home Assistant automatically generates and saves a unique 32-byte Noise encryption key (`CLAIMED` mode), locking the native API to your Home Assistant instance.
3. Once the pump sends its `0x6D` announcement (`Heat Pump Model`), HeatWhisper saves the model and **reboots once automatically** to expose all up to **17 model-supported default sensors**.

> **EEPROM protection:** HeatWhisper deduplicates identical writes, coalesces rapid pending updates in RAM, and enforces a **60-second per-register write cooldown** between transmitted writes, while still recommending hourly/block cadence rather than sub-minute loops to preserve your NIBE pump's EEPROM.

### 5. *(Optional)* Pick registers or enable pump control

1. In Home Assistant, turn ON **Unlock Register Picker** on the HeatWhisper device (auto-locks after 15 minutes).
2. Open `http://<node>/heatwhisper/registers`.
3. To allow writes (`CONTROL` mode):
   - **Fast 1-restart path (recommended for optimizers):** tick the confirmation checkbox in **Heat Pump Control**, click **Enable Control + Smart Optimizer Preset (1 restart)**, and press **Restart HeatWhisper** in Home Assistant. HeatWhisper enables `CONTROL` and marks `{47011, 47041, 47370, 47371, 47387, 48132}` writable (while keeping `43005` Degree Minutes read-only) in a single restart.
   - **Manual path:** click **Enable Heat Pump Control (keep all read-only)**, restart HeatWhisper, unlock the picker again, select up to **50 registers**, uncheck **Read-only (sensor)** on the controls you want writable, click **Save**, and press **Restart HeatWhisper**.

- Default registers remain read-only sensors in `UNCLAIMED` and `CLAIMED` modes, and stay sensors in `CONTROL` mode unless explicitly saved as writable. Register `43005` (degree minutes) requires an explicit v2 opt-in (legacy v1 selections keep it read-only).
- Registers are grouped into four safety tiers (`Read-only`, `Control`, `Installer`, `High Risk`), with `Installer` and `High Risk` hidden by default unless enabled or searched by exact 4–5 digit address. Any `R/W` register can be kept as **Read-only (sensor)**, and registers without catalog `min`/`max` bounds default to read-only.
- The picker also exposes NIBE model pin / autodetect, **Disable Pump Control**, **Reset pump alarm** (explicit write `1` to `45171` in `CONTROL` with healthy bus), and HA-gated custom `.ota.bin` upload.

### Register safeguards

Opt-in, device-local backstop for registers controlled by Home Assistant or another external optimizer. Configure it in the separate **Register Safeguards** card in the unlocked picker; it applies only to the saved writable selection and requires `CONTROL` plus a restart to rebuild runtime entities. There is no YAML configuration. Built-in templates prefill only a register and fallback; timeout is required and starts empty.

> Safeguards are inactive by default. A safeguard **never grants write permission**, never enables `CONTROL` or selects/unsaves a register, and **does not replace the heat pump's built-in protections**. HeatWhisper is **not a certified safety controller**; a fallback value is only the value HeatWhisper returns to, not a certified **guaranteed-safe** value for every pump/installation, and no timeout or template is claimed to guarantee freeze protection. Choose values and timeouts for your system.

| Field | Example | Behavior |
|---|---|---|
| Register | `47370` Allow Additive Heating | Must already be saved as writable under `CONTROL`; changing it to read-only or removing it from the saved selection removes its safeguard and latch. |
| Fallback | `1` (`ON`) | Raw value within the active model map: switch `0`/`1`, declared select raw option, or number in catalog `min..max` (unclamped numbers without catalog bounds are ineligible). |
| Timeout | `30` minutes | Required, empty by default; whole minutes `1..43200` (stored as `60..2592000` seconds). |

**Six inactive templates** appear only for registers supported by the active model; no timeout is prefilled for them, and `43005` Degree Minutes is deliberately excluded:

| Register | Fallback raw | Display |
|---|---:|---|
| `47011` | `0` | `0` |
| `47041` | `1` | `Normal` |
| `47370` | `1` | `ON` |
| `47371` | `1` | `ON` |
| `47387` | `1` | `ON` |
| `48132` | `0` | `Off` |

Semantics:

- **Continuous actual-value timing:** timing follows authoritative pump readbacks, not how often an automation writes. While the actual readback equals the fallback the timer is stopped. A different actual readback starts a full timeout from that moment; repeated non-fallback readbacks (or external writes) never extend or reset it. An **actual** readback equal to the fallback stops and resets the timer; a later non-fallback readback starts a new full timeout. Merely requesting the fallback does not stop the timer.
- **Persistent manual latch:** when the timeout expires, HeatWhisper latches the register and persists the latch. All external writes are blocked at queue entry and again immediately before transmission. Only the internal fallback restoration write may proceed, using normal `CONTROL`, exact-model, healthy-bus, deduplication, and 60-second per-register cooldown policy. A latched register remains latched across restart and OTA until a manual per-register recovery action (HA `Reset <Register Name> Safeguard` button or picker **Recover**).
- **Recovery:** reset is available only when latched, the latest confirmed readback equals the fallback, the bus is healthy, and `CONTROL` is active; the latch clears only after the cleared latch is persisted (a save failure keeps it latched with a `state save failed` diagnostic). If latched and restoration failed, recovery queues one manual retry and stays latched; pending/queued/sent recovery does not duplicate. Picker responses are truthful (`409` when the current state cannot reset/retry, `403` unauthorized, `500` persistence failure).
- **Fail-closed reboot:** before the first readback, external writes are rejected. On boot with a non-fallback value, the register latches because the elapsed time is unknown (so a restart cannot restart or bypass a timeout); a persisted latch stays latched even if the pump now reads the fallback.
- **Failure behavior:** restoration stays pending while `CONTROL`, model, or bus policy blocks writes (for example during bus loss). Pump rejection or 60 seconds without a matching post-transmission readback marks restoration failed and requires manual retry; it is not retried indefinitely.
- **Diagnostics:** each active safeguard creates `<Register Name> Safeguard` (text sensor) and `Reset <Register Name> Safeguard` (config button). Stable states: `waiting for readback`, `safe`, `override active`, `latched: restore pending`, `latched: restore queued`, `latched: restore sent`, `latched: restore failed`, `latched: reset available`, and `latched: state save failed`.

---

## Works With (External Optimizers & Platforms)

HeatWhisper is a zero-logic local bridge built to feed external energy optimizers and smart home platforms:

- **[Home Assistant](https://www.home-assistant.io/)** — Native [ESPHome](https://esphome.io/) API with zero-config discovery and automatic per-device Noise encryption.
- **[EnergyWizard](https://github.com/murre87/energywizard)** ([setup guide](docs/integrations/energywizard.md)) — Consumes the model-supported default sensors; using `curve_offset: number.heatwhisper_heat_offset_s1` requires `CONTROL` mode and an explicit writable selection.
- **[EffektGuard](https://github.com/enoch85/EffektGuard)** ([setup guide](docs/integrations/effektguard.md)) — Consumes the default outdoor, supply, return, room, degree-minute, electrical-addition, and priority sensors; offset control requires explicit opt-in.
- **[EMHASS](https://github.com/davidusb-geek/emhass)** ([setup guide](docs/integrations/emhass.md)) — Exposes temperature/power sensors by default; automate heat offset, hot water comfort mode, or additive heating only after HA pairing and `CONTROL` enablement.
- **[MQTT](https://mqtt.org/) / [Node-RED](https://nodered.org/)** — Opt-in MQTT broker support in `packages/base.yaml` ([setup notes](docs/advanced-hardware.md#opt-in-mqtt-packagesbaseyaml)) with automatic Home Assistant discovery and per-entity state topics.

**Smart-control recipe** (after `CONTROL` is enabled and these registers are saved as writable): on cheap/solar surplus, raise `47011` (`+2`…`+3`), set `47041` = `Luxury`, and keep `47371`/`47370` = ON; during expensive hours, lower `47011`, set `47041` = `Eco`, and set `47370` = OFF. Prefer `number.heatwhisper_heat_offset_s1` (`47011`) over raw `43005` writes.

---

## Entity & Register Reference

All three board configs (`heatwhisper_esp32_s3_rs485.yaml`, `heatwhisper_esp32.yaml`, `heatwhisper_pico_w.yaml`) share `name: heat-whisper` and `friendly_name: HeatWhisper`, so Home Assistant entity IDs and `heat-whisper.local` mDNS are identical on every board.

> **Upgrading from an older ESP32-S3 or Pico W build?** Earlier releases used `heat-whisper-s3` / `heat-whisper-pico`. After updating, the mDNS hostname unifies to `heat-whisper.local`, while existing Home Assistant entity IDs in your entity registry remain intact.

### Default registers (up to 17 registers)

Created automatically once the pump model is detected (**up to 17 registers** supported by the active model, all read-only sensors by default; saved selections live in NVS flash and survive OTA):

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
| `43086` | `sensor.heatwhisper_operating_priority` | `sensor` | Operating priority: `10`=Off, `20`=Hot Water, `30`=Heat, `40`=Pool, `41`=Pool 2, `50`=Transfer, `60`=Cooling |
| `45001` | `sensor.heatwhisper_alarm` | `sensor` | Active alarm code (`0` = no alarm) |
| `47011` | `sensor.heatwhisper_heat_offset_s1` | `sensor` | Heat curve offset S1 (`-10`…`10`, step `1`); `number` only after explicit writable selection under CONTROL |
| `47041` | `sensor.heatwhisper_hot_water_comfort_mode` | `sensor` | `Eco` (`0`), `Normal` (`1`), `Luxury` (`2`), `Smart` (`4`); `select` only after explicit writable selection under CONTROL |
| `47370` | `sensor.heatwhisper_allow_additive_heating` | `sensor` | Allow additive heating (`0`/`1`); `switch` only after explicit writable selection under CONTROL |
| `47371` | `sensor.heatwhisper_allow_heating` | `sensor` | Allow heating (`0`/`1`); `switch` only after explicit writable selection under CONTROL |
| `47387` | `sensor.heatwhisper_hot_water_production` | `sensor` | Hot water production (`0`/`1`); `switch` only after explicit writable selection under CONTROL |
| `48132` | `sensor.heatwhisper_temporary_lux` | `sensor` | `Off` (`0`), `3h` (`1`), `6h` (`2`), `12h` (`3`), `One time` (`4`); `select` only after explicit writable selection under CONTROL |

### Built-in device entities

| Name | HA Entity ID | Kind | Notes |
|---|---|---|---|
| `Heat Pump Model` | `sensor.heatwhisper_heat_pump_model` | diagnostic `text_sensor` | Autodetected from pump `0x6D` announcement (empty until heard) |
| `HeatWhisper version` | `sensor.heatwhisper_heatwhisper_version` | diagnostic `text_sensor` | Firmware release tag (or `"dev"` for local builds) |
| `HeatWhisper Security Mode` | `sensor.heatwhisper_heatwhisper_security_mode` | diagnostic `text_sensor` | `unclaimed`, `claimed`, or `control` |
| `Log Level` | `select.heatwhisper_log_level` | config `select` | Runtime ESPHome log level |
| `Update Channel` | `select.heatwhisper_update_channel` | config `select` | Universal ESP32/S3 `Stable` / `Beta` manifest selector (persisted in flash) |
| `Unlock Register Picker` | `switch.heatwhisper_unlock_register_picker` | config `switch` | Opens port-80 picker edits for 15 minutes (`CLAIMED` / `CONTROL` only) |
| `Unlock Firmware Upload` | `switch.heatwhisper_unlock_firmware_upload` | config `switch` | Universal ESP32/S3 only; opens one-shot 5-minute `.ota.bin` upload window on port 80 (`CLAIMED` / `CONTROL` only) |
| `Restart HeatWhisper` | `button.heatwhisper_restart_heatwhisper` | config `button` | Reboots the bridge (over encrypted HA API) |
| `Reset Heat Pump Alarm` | `button.heatwhisper_reset_heat_pump_alarm` | config `button` | **CONTROL + native NIBE (protocol 0) only**, healthy bus required; writes `1` to `45171` without deduplication. No automatic startup reset except a one-shot reset after a firmware update when live alarm reads `251`. |
| `Firmware Update` | `update.heatwhisper_firmware_update` | `update` | Universal ESP32/S3: manual HTTPS pull from selected channel (`MD5` corruption check). `security_hardened` uses encrypted native OTA; Pico W uses manual `.uf2`. |

### Bus health and write status

`HeatWhisper Bus Healthy`, `HeatWhisper Bus Age Seconds`, `HeatWhisper Last Write Register`, and `HeatWhisper Last Write Status` are diagnostic entities. Freshness advances only after a decoded NIBE data frame; MODBUS40 poll slots and `0x6D` model announcements do not count. After 120 seconds without fresh NIBE data, telemetry becomes unavailable and writes are blocked until fresh data returns. Controls never publish optimistic state before readback.

Write status progresses through `pending`, `sent`, `accepted`, `confirmed`, or `failed` (`confirmed` means a later readback arrived from the same register—the pump may still clamp or revert values).

---

## Security, Hardening & Documentation

- **Not for internet exposure:** HeatWhisper is strictly for a trusted local LAN/VLAN with Home Assistant. Never expose ports `80` or `6053` to the internet or untrusted networks; see [SECURITY.md](SECURITY.md) for private vulnerability reporting.
- **Three-state security model (`UNCLAIMED` → `CLAIMED` → `CONTROL`):**
  - `UNCLAIMED`: initial boot before Home Assistant provisions an API Noise key (15-min `provisioning:` window). All registers remain read-only sensors; port-80 picker edits and firmware upload return `403`.
  - `CLAIMED`: Home Assistant has provisioned a unique 32-byte Noise API key. Unauthenticated API clients are blocked; port-80 picker edits stay locked until **Unlock Register Picker** is turned ON in Home Assistant (15-min timeout), and custom `.ota.bin` upload on universal ESP32/S3 images is gated separately by **Unlock Firmware Upload** (5-min one-shot window).
  - `CONTROL`: explicitly confirmed in the unlocked picker (followed by reboot); even then, default registers stay sensors unless explicitly saved as writable.
- **Physical `BOOT` button & USB recovery:** On ESP32 / ESP32-S3, holding the physical `BOOT` button (`GPIO0`) for **10 seconds** revokes `ControlGrant`, clears the dynamic Noise PSK (`universal`), and reboots into a fresh 15-minute Home Assistant pairing window. There is no fallback AP, captive portal, generic `web_server:`, or always-on web OTA. Universal ESP32/S3 builds pull HTTPS releases via **Update Channel** (`Stable` / `Beta`, `MD5` check); local static-key builds can use `packages/security_hardened.yaml`.

**Docs:** [Advanced hardware](docs/advanced-hardware.md) · [Protocol references](docs/protocol-references.md) · [Security & migration](docs/nibe-security-migration.md) · [Compatibility matrix](docs/nibe-compatibility.md) · [Hardware-in-loop checklist](docs/testing/hardware-in-loop.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [Security policy](SECURITY.md).

---

## Troubleshooting

- **No values?** Check RS485 `A+`/`B-` wiring (try swapping `A`/`B`), verify menu `5.2` (or `5.2.4`) MODBUS 40 is ON (controller firmware `> 3000`; unconnected RMU systems OFF), and inspect Home Assistant logs (switch `Log Level` to `DEBUG`).
- **Writes ignored for `addr < 20000`:** Dropped by design (`1xxxx` range is never sent).
- **`Heat Pump Model` empty:** No known `0x6D` pump announcement has arrived yet. The 10 read-only fallback sensors remain active; unknown models stay read-only.
- **Picker says reboot required:** A different model was announced after entity creation; reboot to rebuild for the new model. (On first detection from fallback-only mode, a known model triggers a one-time automatic reboot.)
- **Write rejected:** Confirm `CONTROL` is enabled after reboot, the row was explicitly saved as writable, the active model permits it, and `HeatWhisper Bus Healthy` is true. Note also the 60-second per-register cooldown between transmitted writes.
- **Picker buttons disabled / `403 picker locked`:** Turn ON **Unlock Register Picker** in Home Assistant (auto-locks after 15 minutes).
- **Wrong Wi-Fi or lost HA encryption key:** Re-run **Improv over USB**, hold physical `BOOT` (`GPIO0`) for 10 seconds (ESP32/ESP32-S3) to clear pairing and reopen the 15-minute window, or erase/reflash over USB. There is no fallback AP or captive portal.

---

## Build, Test & Release

```bash
pip install -r requirements.txt   # pinned ESPHome (same version CI uses)
python3 scripts/validate_register_maps.py
python3 -m pytest tests/ -v
```

See [docs/advanced-hardware.md](docs/advanced-hardware.md#local-build--compile-reference) for per-board `esphome config` / `compile` commands. CI (`.github/workflows/build.yml`) runs tests, compiles all three boards, attaches release artifacts on tags, and deploys the web flasher to GitHub Pages. ESPHome bumps merged to `main` automatically tag a beta release via `.github/workflows/beta-on-bump.yml`; promote manually with `scripts/release.sh stable patch|minor|major`.

---

## Support & Credits

You can support HeatWhisper by joining as a developer or using an affiliate link if you are picking up hardware or switching electricity provider:
- [Waveshare ESP32-S3-RS485-CAN on Amazon](https://link.amazon/B0dxQyUfV) *(As an Amazon Associate, I earn from qualifying purchases)*
- [Tibber referral](https://invite.tibber.com/bdh8hhil)

Inspired by [NibePi](https://github.com/anerdins/nibepi) for register mappings and protocol research.  
License: MIT (`components/heatwhisper/models/LICENSE` for vendored register maps).
