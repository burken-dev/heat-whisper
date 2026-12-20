# NIBE security profiles, pairing, control, and recovery

HeatWhisper uses two compiled security profiles (`universal` default and optional `hardened`) and three runtime security modes:

| Condition | Effective mode | Network update path | Picker / Pump writes |
|---|---|---|---|
| No API encryption key provisioned yet | `UNCLAIMED` | ESP32/S3: manual HTTPS pull (`ota_update.yaml`, channel selector defaults to build channel); Pico W: manual UF2 | Read-only telemetry only; picker & web firmware upload locked (`403`) and writes denied |
| API encryption key provisioned (HA runtime or `hardened` YAML), no valid active grant | `CLAIMED` | ESP32/S3: HA `Update Channel` (`Stable` / `Beta`) HTTPS pull or HA-gated 5-min one-shot `.ota.bin` upload (`universal`), or encrypted native OTA (`hardened`); Pico W: manual UF2 | Picker edits allowed only while **Unlock Register Picker** is ON in HA; web upload only while **Unlock Firmware Upload** is ON in HA; pump writes denied |
| API key provisioned + valid model/protocol grant (`pending_reboot == 0`) | `CONTROL` | Same as `CLAIMED` | Picker edits & web upload require their own HA unlock switches; pump writes allowed for opted-in rows while model/bus policy permits |

Both profiles keep USB Improv Wi-Fi setup and forbid fallback AP, captive portal, generic `web_server:` entity-control endpoints, and ESPHome's always-on `ota: platform: web_server`. On ESP32/S3 `universal` images, optional custom `.ota.bin` web upload (`POST /heatwhisper/ota/upload`) is gated separately behind `Unlock Firmware Upload` (5-minute timeout, one-shot auto-relock).

## How Option A works (universal browser-flash)

1. **Browser-flash one universal image** (ESP Web Tools for ESP32/S3, or UF2 for Pico W) and configure Wi-Fi with Improv over USB. No `secrets.yaml` or ESPHome CLI is required.
2. **Mount in the heat pump.** While no model is pinned, HeatWhisper immediately exposes 10 conservative read-only fallback sensors (`HW_FALLBACK_META`). When the pump sends its `0x6D` announcement for a compiled NIBE model, HeatWhisper persists the model to NVS and performs a one-time automatic `safe_reboot()` (after 2s) so all up to 17 model-supported default sensors appear without manual intervention.
3. **Add in Home Assistant within 15 minutes of boot** (`provisioning: timeout: 15min`). Home Assistant generates a unique 32-byte Noise encryption key and stores it on the ESP (`CLAIMED` mode). If the 15-minute window expires before pairing, power-cycle the device (or hold `BOOT` on ESP32/ESP32-S3 for 10s) to reopen it.
4. **Configure registers or enable control from HA + the picker UI:**
   - Turn ON **Unlock Register Picker** (`switch.heatwhisper_unlock_register_picker`) in Home Assistant (auto-locks after 15 minutes).
   - Open `http://<node>/heatwhisper/registers` (no password needed during the 15-minute HA-authorized unlock window).
   - **1-restart optimizer shortcut:** check the confirmation box in **Heat Pump Control**, click **Enable Control + Smart Optimizer Preset (1 restart)**, and press **Restart HeatWhisper** in Home Assistant (`CONTROL` starts directly with `{47011, 47041, 47370, 47371, 47387, 48132}` writable and `43005` read-only).
   - **Manual path:** click **Enable Heat Pump Control (keep all read-only)**, restart HeatWhisper, unlock the picker again, select up to 50 registers, uncheck **Read-only (sensor)** on the specific controls you want writable, save, and press **Restart HeatWhisper**.

## Conservative entity defaults

- All up to 17 model-supported default registers start as **sensors** in `UNCLAIMED` and `CLAIMED` modes.
- Even after `CONTROL` is enabled, defaults remain sensors unless a saved selection explicitly opts them into writable controls.
- Register `43005` (degree minutes) requires an explicit v2 opt-in; legacy v1 selections are migrated read-only.
- Saved selections and per-row read-only choices survive OTA; rows absent from the active model are skipped and logged.

## Optional `hardened` YAML profile (advanced)

Users who compile locally and want zero public HTTP manifest dependencies (or encrypted ESPHome native OTA updates) can include `packages/security_hardened.yaml` instead of `packages/security_universal.yaml` and omit `packages/ota_update.yaml`:

```yaml
packages:
  base: !include packages/base.yaml
  hw: !include packages/esp32_base.yaml  # or packages/esp32_s3_rs485.yaml
  security: !include packages/security_hardened.yaml
```

For Pico W, append `ota: !remove` so Pico W stays manual UF2 only. `security_hardened.yaml` uses `!secret heatwhisper_api_key` in `secrets.yaml` for both `api.encryption.key` and `ota[platform=esphome].encryption.key`.

## Existing beta upgrade

Upgrade an existing beta device through its current OTA path, or flash via USB:
- Wi-Fi credentials, saved selections, and runtime mode survive in NVS.
- The device boots `UNCLAIMED` and read-only (`ota: platform: esphome` and fallback AP are gone), clearing any prior control grant until Home Assistant claims the device with runtime API encryption.
- Remove any old plaintext Home Assistant entry and click **Add** on the discovered encrypted device.

## Alarm, stale bus, and model changes

- **Alarm reset:** explicit user action only in **CONTROL** mode with a healthy bus. Writes `1` to `45171` without deduplication; never sent automatically at startup, except a one-shot reset after a firmware update when the live alarm reads exactly `251` (Modbus comm loss). (Web `POST /heatwhisper/reset_alarm` also requires **Unlock Register Picker** ON; the HA `Reset Heat Pump Alarm` button works over encrypted API directly.)
- **Bus freshness:** advances only on a decoded NIBE data frame (not poll slots or `0x6D` announcements). After 120s without a decoded data frame, register sensors mark `Unavailable` (`NAN`) and writes are blocked; recovery restores states immediately even if the value is unchanged.
- **Write status (`HeatWhisper Last Write Status`):** `pending` → `sent` → `accepted` (`0x6C` ack) → `confirmed` (matching readback raw value for stateful controls, or readback for one-shot alarm reset) or `failed` (`0x6C` reject, unauthorized, or 60s confirmation timeout). Controls never publish optimistic state before readback.
- **Model change after entity creation:** immediately sets `model_reboot_required`, revokes the control grant, blocks writes and selection saves (`409`), and keeps frozen active-model metadata until reboot.

## Threat boundaries & accepted limitations

- **Local network model:** HeatWhisper is for trusted home LANs behind a firewall; never expose it directly to the internet (port 80 is plain HTTP).
- **Port 80 protection:** Generic ESPHome `web_server:` is excluded in `universal` mode so no unauthenticated REST entity-control endpoints exist; mutating picker endpoints return `403` whenever `UNCLAIMED` or locked, and auto-lock after 15 minutes.
- **Channel switching & custom `.ota.bin` upload:** On ESP32/S3 `universal` builds, Home Assistant exposes **Update Channel** (`Stable` / `Beta`, persisted in flash) to pull releases over HTTPS from the selected GitHub Pages manifest (`MD5` is a corruption check, not cryptographic signing). When testing custom/local `.ota.bin` firmware without detaching the board, turn ON **Unlock Firmware Upload** in Home Assistant (strictly separate from **Unlock Register Picker**; requires `CLAIMED`, auto-locks after 5 minutes, and one-shot auto-relocks on upload completion/failure), upload via the **Custom Firmware Upload (.ota.bin)** box on `http://<node>/heatwhisper/registers`, and let the ESP reboot automatically.
- **Trusted administrators:** Anyone with physical USB access or the provisioned Home Assistant API encryption key is a trusted administrator.

## Recovery matrix

| Problem | Recovery |
|---|---|
| Lost Home Assistant pairing / wiped HA without backup | On ESP32 / ESP32-S3, hold the physical **`BOOT` button (`GPIO0`) for 10 seconds** after boot (revokes `ControlGrant`, clears the dynamic Noise PSK on `universal`, and reboots into a fresh 15-min pairing window) — or connect USB and reflash/erase. |
| Pairing window (`15min`) expired before adding in HA | Power-cycle HeatWhisper (or hold `BOOT` on ESP32/ESP32-S3 for 10s / reset) to reopen the 15-minute provisioning window. |
| Picker locked and HA unavailable | Hold physical `BOOT` (`GPIO0`) for 10s on ESP32/ESP32-S3 to reset pairing, connect USB and reflash/erase, or regain HA access to turn ON **Unlock Register Picker**. |
| Lost Wi-Fi credentials | Use USB Improv serial provisioning. There is no fallback AP or captive portal. |
| Suspected compromise | Connect USB, erase & flash known-good firmware (clears Noise PSK and control grant; `GPIO0` 10s hold also clears runtime pairing in `universal`), rotate Wi-Fi credentials if needed, and re-pair in Home Assistant. |
| Pico W recovery/update | Hold BOOTSEL and copy the known-good `.uf2` over USB. |
