# Hardware-in-Loop Validation Checklist

Run this manual physical checklist before marking any model/controller/firmware combination `verified` in [`docs/nibe-compatibility.md`](../nibe-compatibility.md) or promoting a release from beta to stable.

## Prerequisites

- Supported board (Waveshare ESP32-S3 RS485-CAN, ESP32, or Pico W) flashed with the universal release binary.
- Wi-Fi configured via **Improv over USB** (no fallback AP or captive portal).
- NIBE pump with controller firmware **`> 3000`** (menu `3.1`), service menu **5.2** (or **5.2.4** on `F1345`/`F1355`/`SMO 40`/`VVM`) → **MODBUS 40 ON**, unconnected RMU systems OFF (if testing physical **RMU 40** coexistence, keep that physical RMU channel ON at `0x19`).
- Home Assistant instance on the local trusted VLAN/LAN.

## 9-Step Physical Validation Procedure

1. **Power-off wiring, external enclosure & `AA3-X4` electrical check:**
   - Always isolate 230/400 V mains power before opening the heat pump front cover.
   - Verify polarity (`+12V` → `VCC`, `GND` → `GND`, `A` → `A+`, `B` → `B-`) and check `120R` termination jumper (`ON` for single-drop bus). Unplug USB-C before powering the pump, and wall-mount outside the sheet-metal chassis for clean 2.4 GHz Wi-Fi.
   - Measure 12 V bus voltage and current draw on `AA3-X4` pin 12 during boot, Wi-Fi TX peak, and steady state (`45–80 mA` rated rail). Verify menu `3.1` reports MODBUS 40 version `10` with zero comm alarms.
2. **First boot & model announcement (`UNCLAIMED` mode):**
   - Power on the pump and confirm HeatWhisper boots and connects to Wi-Fi.
   - Before adding in HA or if `Heat Pump Model` arrives first: observe 10 read-only fallback sensors initially, then verify first known `0x6D` announcement sets `Heat Pump Model` and triggers the one-time automatic reboot (`~2s` delay) to expose up to 17 model-supported read-only default sensors.
   - Confirm `HeatWhisper Security Mode` reports `unclaimed` before HA pairing.
3. **Read-only sensor comparison against pump display:**
   - Compare `BT1 Outdoor`, `Supply Temp S1`, `Return Temp`, `Hot Water Top BT7`, `Degree Minutes`, and `Operating Priority` against the pump's local front-panel menu `3.1`.
   - Confirm all 17 defaults remain read-only (`sensor.*`) with zero control entities exposed, and verify unconnected probes (such as disconnected `BT50` returning `0x8000`) report `Unavailable` rather than `-3276.8 °C`.
4. **Home Assistant pairing & 1-reboot `CONTROL` + Smart Optimizer Preset:**
   - Within 15 minutes of boot, click **Add** on the ESPHome discovery in Home Assistant (automatic 32-byte Noise encryption key provisioning).
   - Confirm `HeatWhisper Security Mode` transitions to `claimed`.
   - Turn ON **Unlock Register Picker** in Home Assistant (verify opening `http://<node>/heatwhisper/registers` before unlocking rejects mutations with `403`).
   - In the picker UI, confirm the detected model/protocol/firmware checkbox, click **Enable Control + Smart Optimizer Preset (1 restart)**, then press **Restart HeatWhisper** in Home Assistant.
   - After 1 reboot, verify `HeatWhisper Security Mode` transitions to `control` with `{47011, 47041, 47370, 47371, 47387, 48132}` writable and `43005` read-only, and that the picker automatically relocks after 15 minutes (or immediately when toggled OFF in HA).
5. **Bounded write, `0x6C` ACK, 60s cooldown, and readback confirmation:**
   - Verify `number.heatwhisper_heat_offset_s1` (`47011`) has bounded range `-10..10` and `43005` (`Degree Minutes`) remains a read-only sensor.
   - Change `Heat Offset S1` by `+1` step. Observe `HeatWhisper Last Write Register` = `47011` and `HeatWhisper Last Write Status` progressing through `pending` → `sent` → `accepted` (`0x6C`) → `confirmed` upon next readback, matching the pump front panel.
   - Verify rapid second write to `47011` within 60 seconds waits for cooldown instead of spamming EEPROM, while an independent register (`48132`) is not blocked.
6. **Network/bus loss & stale telemetry recovery:**
   - Temporarily disconnect RS485 `A/B` (or disable MODBUS40) and confirm `HeatWhisper Bus Healthy` turns OFF after 120s, all pump sensors transition to `Unavailable`, and writes are rejected/blocked.
   - Reconnect RS485 and verify telemetry recovers immediately — even when the pump reports the exact same value as before the outage.
7. **Device restart & Alarm 251 observation:**
   - Press **Restart HeatWhisper** while leaving pump powered. Verify no unsolicited alarm reset (`45171`) or stray NACK (`0x15`) disturbs the bus.
   - Confirm MODBUS40 communication resumes cleanly within seconds without triggering persistent Alarm 251 (communication timeout). Note: unplugging HeatWhisper long enough triggers Alarm 251, which is cleared manually or via the explicit `Reset Heat Pump Alarm` button under `CONTROL` — except after a firmware update, where a one-shot reset fires automatically when the live alarm reads exactly 251.
8. **Recovery to native NIBE control (including 10s `BOOT` button & USB erase):**
   - Test **Disable Pump Control** in the unlocked picker + **Restart HeatWhisper**, confirming `HeatWhisper Security Mode` returns to `claimed` and all writable controls revert to read-only sensors.
   - On ESP32/ESP32-S3, hold physical `BOOT` (`GPIO0`) for 10 seconds and verify grant revocation + PSK clear + reboot into a fresh 15-min `unclaimed` pairing window (plus full USB erase/reflash verification).
9. **Evidence capture for compatibility matrix:**
   - Capture sanitized `0x6D`, `0x68`/`0x6A`/`0x62`, and `0x6B` hex frames, record date, pump model, pump controller firmware, board, and HeatWhisper tag, and update [`docs/nibe-compatibility.md`](../nibe-compatibility.md).
