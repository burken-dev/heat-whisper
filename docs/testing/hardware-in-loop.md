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

## Register Safeguards Verification (Non-Critical Test Window)

Run this section only in a non-critical test window chosen by the operator, with the pump and heating system safe to observe. Do not claim register-safeguard release readiness until these steps are physically executed and recorded.

1. **Preparation and EEPROM/watch baseline:** record current pump settings and a baseline EEPROM/write-count observation (for example pump EEPROM write counter or service-menu write count), then restore normal user settings afterward. Confirm `CONTROL` is enabled and `47370` (Allow Additive Heating) is saved as writable.
2. **Configure a bounded test safeguard:** in the unlocked picker's Register Safeguards card, activate `47370` with fallback ON (`1`) and an explicit short test timeout (for example 2 minutes), save, and restart HeatWhisper. Confirm the `Allow Additive Heating Safeguard` diagnostic and `Reset Allow Additive Heating Safeguard` button appear.
3. **Early ON readback stops expiry:** turn `47370` OFF from Home Assistant and confirm `override active`; before the timeout, turn it back ON and confirm the actual ON readback changes the diagnostic to `safe` and no latch/restoration occurs after the old deadline.
4. **Repeated OFF does not extend:** turn `47370` OFF and repeat external OFF writes throughout the window; confirm the timer never extends and expiry occurs at the original deadline.
   - **Cooldown note:** repeated external OFF writes arm the 60-second per-register cooldown; restoration never bypasses it. Expect `latched: restore queued` and up to ~60s delay before restoration transmits, or keep the last OFF write at least 60s before expected expiry.
5. **Expiry latches, cooldown restores ON, and rejects OFF:** at expiry confirm the register latches and blocks external writes; once cooldown/expiry permits, restoration transmits (diagnostic progresses through restore pending/queued/sent as applicable) and the pump restores ON (confirmed by readback -> `latched: reset available`). Attempt another external OFF and confirm it is rejected with no optimistic state and pump remains ON.
6. **Reboot retains the latch:** with the latch active, restart HeatWhisper from Home Assistant; then separately restart/reflash the same build through the board's supported update path (HA Firmware Update / Update Channel HTTPS OTA on ESP32/ESP32-S3, or USB/UF2 reflash on Pico W) while latched; confirm the latch remains active, external OFF stays rejected, and only manual recovery can clear it.
7. **Reset requires confirmed ON:** with confirmed ON readback, trigger the HA reset button or picker Recover; confirm the latch clears only after persistence and external writes resume. Also verify reset is refused when the readback is not the fallback.
8. **RS485 loss leaves restore pending:** start safe with a confirmed ON readback, turn `47370` OFF, and wait until that external OFF write is delivered/confirmed; then inside the timeout window disconnect RS485 or disable MODBUS40 so expiry occurs while the bus is down. Confirm the diagnostic shows `latched: restore pending` (no false restored/reset) while the bus is down. Reconnect RS485 and wait for automatic restoration under normal `CONTROL`/cooldown policy; confirm ON readback reaches `latched: reset available`.
9. **Manual reset then restart while OFF latches:** after step 8's confirmed ON readback (`latched: reset available`), trigger the HA reset button or picker Recover and confirm the latch clears to `safe`. Then have the operator turn `47370` OFF (confirmed) and restart HeatWhisper while OFF with no prior latch; confirm boot fail-closed behavior latches because elapsed time is unknown. Wait for healthy-bus automatic restoration (respecting cooldown) to restore ON and reach `latched: reset available`.
10. **Manual retry after failed restoration:** after step 9's boot-latch and healthy-bus auto recovery reaches confirmed ON (`latched: reset available`), manually reset to clear the latch, then create a fresh latch cycle: turn `47370` OFF and let the timeout expire to latch. For the restoration attempt, induce failure using an operator-approved method (for example pump rejection, or no matching post-transmission readback for 60 seconds), and confirm `latched: restore failed`. Trigger one manual recovery retry (HA reset button or picker Recover); confirm it queues restoration while staying latched until a matching ON readback, and reset is available only after confirmed ON.
11. **Template activation cannot alter read-only permission:** verify activating or saving a template/safeguard never changes register selection, `CONTROL`, or Read-only status, and that a read-only/unselected register is ineligible.
12. **Evidence and cleanup:** record write-count/EEPROM observations showing no per-readback or retry-spam writes, restore normal user settings, remove the test safeguard, and capture results/diagnostics in the release record. Hardware-in-loop verification remains required before release claims.
