# Advanced Hardware, DIY Builds & Experimental Modbus-RTU

Most users should use the recommended **Waveshare ESP32-S3-RS485-CAN** board and default NIBE F/VVM autodetection documented in the [README](../README.md). This guide covers alternative boards, manual YAML security hardening, opt-in MQTT, and experimental Modbus-RTU / non-NIBE models.

---

## Alternative Boards: DIY ESP32 & Raspberry Pi Pico W

All three board configurations share `name: heat-whisper` and `friendly_name: HeatWhisper`, so Home Assistant entity IDs and `heat-whisper.local` are identical across boards.

| Board | YAML config | MCU | UART TX | UART RX | Direction / Notes | Flashing |
|---|---|---|---|---|---|---|
| Waveshare ESP32-S3-RS485-CAN *(recommended)* | `heatwhisper_esp32_s3_rs485.yaml` | `esp32-s3-devkitc-1` | `GPIO17` | `GPIO18` | Onboard transceiver (`flow_control_pin: GPIO21` in `packages/esp32_s3_rs485.yaml`), 7–36 V input | Web flasher or `esphome run` |
| DIY ESP32 | `heatwhisper_esp32.yaml` | `esp32dev` | `GPIO17` | `GPIO16` | External RS485 transceiver + 12 V buck converter | Web flasher or `esphome run` |
| Raspberry Pi Pico W | `heatwhisper_pico_w.yaml` | `rpipicow` | `GPIO4` | `GPIO5` | External RS485 transceiver + 12 V buck converter | `heatwhisper_pico_w.uf2` via `BOOTSEL` |

### Wiring & Power Notes (DIY ESP32 & Pico W)

- Wire the pump RS485 `A` / `B` terminals → external RS485-to-TTL transceiver → MCU UART pins (`9600 8N1`).
- Power the external RS485 transceiver at `3.3 V` or `5 V` according to your transceiver module's specification.
- NIBE `AA3-X4` pin 12 outputs **+12 V**, which will damage a bare ESP32 or Pico W board. Always insert a **12 V → 5 V / 3.3 V buck converter** between the heat pump's 12 V bus and your DIY MCU board.

### Flashing Raspberry Pi Pico W (`.uf2`)

ESP Web Tools supports ESP32 / ESP32-S3 only (RP2040 is not supported in browser WebSerial flashing), and `heatwhisper_pico_w.yaml` omits `packages/ota_update.yaml` so Pico W remains manual `.uf2`:

1. Download `heatwhisper_pico_w.uf2` from the latest [GitHub Release](https://github.com/burken-dev/heat-whisper/releases).
2. Hold the **BOOTSEL** button, plug the Pico W into your computer via USB, and drop `heatwhisper_pico_w.uf2` onto the USB mass-storage drive.
3. Configure Wi-Fi using **Improv over USB** (there is no fallback AP or captive portal).
4. Click **Add** on the discovered device in Home Assistant (**Settings → Devices & Services → ESPHome**) within **15 minutes of boot** to provision API Noise encryption.

### Optional `flow_control_pin` & Component Options

In `packages/base.yaml`, the `heatwhisper:` component is configured as:

```yaml
heatwhisper:
  id: heatwhisper_bridge
  uart_id: heatwhisper_uart
  # flow_control_pin: GPIO18  # heatwhisper-level DE/RE pin for DIY transceivers needing manual direction control
  # extra_poll: [10001]       # optional poll-without-entity (bring-up sniffing)
```

- **Direction control:** If you omit `flow_control_pin` under `heatwhisper:`, an auto-direction RS485 transceiver is assumed. Set `flow_control_pin` (for example `GPIO18`) only for DIY transceivers requiring a manual DE/RE pin. This is separate from `packages/esp32_s3_rs485.yaml`, which sets UART-level `flow_control_pin: GPIO21` because the Waveshare ESP32-S3-RS485-CAN onboard transceiver requires manual DE control.
- **Write address guard:** Writes to addresses below `20000` (`1xxxx` range) are dropped by design and never sent in the `0x6B` slot.

---

## Hardened Static-Key Local Builds (`packages/security_hardened.yaml`)

The default universal images use runtime Home Assistant Noise key provisioning (`packages/security_universal.yaml`) and public HTTPS release pulls (`packages/ota_update.yaml`). Power users who compile locally and want:
- A static compile-time Noise PSK (`!secret heatwhisper_api_key`),
- Encrypted ESPHome native OTA (`ota: platform: esphome`), and
- Zero public `http_request` manifest pulls or port-80 `.ota.bin` upload

can switch to `packages/security_hardened.yaml`:

1. Copy `secrets.yaml.example` to `secrets.yaml` and generate a 32-byte base64 key:
   ```bash
   cp secrets.yaml.example secrets.yaml
   openssl rand -base64 32
   ```
   Set `heatwhisper_api_key: "<generated-key>"` in `secrets.yaml`.
2. Update your board YAML to replace `packages/security_universal.yaml` with `packages/security_hardened.yaml` and omit `packages/ota_update.yaml`:
   ```yaml
   esphome:
     name: heat-whisper
     friendly_name: HeatWhisper
   packages:
     base: !include packages/base.yaml
     hw: !include packages/esp32_s3_rs485.yaml  # or packages/esp32_base.yaml / packages/pico_w_base.yaml
     security: !include packages/security_hardened.yaml
   external_components:
     - source:
         type: local
         path: components
   ```
   If building for Raspberry Pi Pico W, also append `ota: !remove` so Pico W stays manual `.uf2` only.
3. Both `api.encryption.key` and `ota[platform=esphome].encryption.key` read `!secret heatwhisper_api_key`.

See [NIBE security & migration](nibe-security-migration.md) for the full threat model and recovery matrix.

---

## Opt-In MQTT (`packages/base.yaml`)

Native ESPHome API is primary. To enable MQTT (for Node-RED or non-Home-Assistant setups), uncomment the `mqtt:` block at the bottom of `packages/base.yaml`:

```yaml
mqtt:
  broker: "YOUR_MQTT_BROKER"
  username: "YOUR_MQTT_USER"
  password: "YOUR_MQTT_PASSWORD"
  topic_prefix: "heatwhisper"
  discovery: true
```

- Each entity automatically publishes to its single native state topic (`<node>/sensor/<name>/state`) with no extra entity configuration.
- `topic_prefix` defaults to the node name (`heat-whisper`) if omitted.
- Home Assistant MQTT discovery is enabled automatically when `mqtt:` is present; set `discovery: false` to disable it.

---

## Experimental Models & Modbus-RTU (`experimental_models: true`)

Default firmware builds compile **NIBE F/VVM stable** only (the 15 NIBE F/VVM models) and use native NIBE RS485 slave mode with automatic model detection.

All other brands/models (`SMO40`, `VVMS320`, `S1255`, `Thermia_Genesis`, `Lambda_EUL`, `Daikin_Altherma3`, `Mitsubishi_Ecodan`, `Dimplex_WPM`, etc.) and Modbus-RTU require `experimental_models: true` in YAML:

```yaml
heatwhisper:
  experimental_models: true
  protocol: modbus_rtu
  model: F750        # required in modbus mode
  modbus_address: 1  # peer address
```

- **Runtime picker vs. fresh install:** Picker-based mode changes require a known active model. For a fresh or unknown MODBUS40 install, set `protocol` and `model` in YAML and flash (plus `experimental_models: true`); the picker cannot bootstrap an unknown model. Once a known model is active and `experimental_models: true` is compiled in, the picker can switch between supported NIBE and Modbus-RTU transports and reboot without recompiling.
- **NIBE MODBUS40 accessory wiring:** Connect the MODBUS40 accessory `X2` terminals → RS485 A/B transceiver (`9600 8N1`) and enable MODBUS40 in the pump installer menu. Writes to MODBUS40 models use single-register `FC16` only, never `FC06` (enforced from `transports.json` `write_fc`).

### Experimental Modbus-RTU Caveats

- **Static YAML `uart:` settings:** `transports.json` baud/parity metadata is not applied dynamically; configure matching `baud_rate`, `parity`, and `flow_control_pin` in your board YAML.
- **`FC01` / `FC02` skipped:** Coil (`FC01`) and discrete-input (`FC02`) reads (for example in `Thermia_Genesis`) are logged and skipped rather than coerced into `FC03`.
- **Single-register `FC16` writes only:** Multi-register block writes (for example `Lambda_EUL` `3006–3009`) are not implemented.

---

## Local Build & Compile Reference

Install the CI-pinned ESPHome version and validate/compile locally:

```bash
pip install -r requirements.txt
python3 scripts/validate_register_maps.py
python3 -m pytest tests/ -v

esphome config heatwhisper_esp32_s3_rs485.yaml
esphome config heatwhisper_esp32.yaml
esphome config heatwhisper_pico_w.yaml

# Clear .esphome/build/heat-whisper between different boards (all share name: heat-whisper)
rm -rf .esphome/build/heat-whisper && esphome compile heatwhisper_esp32_s3_rs485.yaml
rm -rf .esphome/build/heat-whisper && esphome compile heatwhisper_esp32.yaml
rm -rf .esphome/build/heat-whisper && esphome compile heatwhisper_pico_w.yaml
```
