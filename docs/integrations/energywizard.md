# EnergyWizard Integration Guide

This guide pins the entity contract between HeatWhisper and [EnergyWizard](https://github.com/murre87/energywizard) in Home Assistant.

> **Security & safety note:** All 17 defaults stay read-only (`sensor.*`) in `UNCLAIMED`, `CLAIMED`, and default `CONTROL` boots. Exposing `curve_offset: number.heatwhisper_heat_offset_s1` requires `CONTROL` plus an explicit writable save in the unlocked picker UI.

## Setup Order (Option A Universal Flow)

1. Browser-flash the universal image → configure Wi-Fi via **Improv over USB**.
2. Isolate mains power, wire RS485 + 12V to the NIBE bus (wall-mount outside the metal chassis for strong Wi-Fi), enable **MODBUS 40 ON** in pump menu **5.2** (or **5.2.4** on `F1345`/`F1355`/`SMO 40`/`VVM`, controller firmware `> 3000`; unconnected RMU systems OFF), and power up (first known `0x6D` announcement auto-reboots once).
3. Click **Add** in Home Assistant within 15 minutes of boot to provision Noise encryption (`CLAIMED` mode; hold `BOOT` on ESP32/ESP32-S3 for 10s to reset pairing if needed).
4. Turn ON **Unlock Register Picker** in Home Assistant, open `http://<node>/heatwhisper/registers`, tick the confirmation box and click **Enable Control + Smart Optimizer Preset (1 restart)** (which atomically exposes `47011`, `47041`, `47370`, `47371`, `47387`, `48132` writable while keeping `43005` read-only in a single reboot — or enable `CONTROL` and save custom registers manually), and press **Restart HeatWhisper**.
5. Configure EnergyWizard using the entities below.

## Pinned Entity Contract

| Role | Register | HA Entity ID | Kind | Unit / Bounds | Notes |
|---|---|---|---|---|---|
| Heating curve offset (`curve_offset`) | `47011` | `number.heatwhisper_heat_offset_s1` | `number` | `-10..10`, step `1` | Requires `CONTROL` + explicit picker writable selection |
| Outdoor temperature | `40004` | `sensor.heatwhisper_bt1_outdoor` | `sensor` | `°C`, `0.1` step | Read-only default sensor |
| Supply temperature S1 | `40008` | `sensor.heatwhisper_supply_temp_s1` | `sensor` | `°C`, `0.1` step | Read-only default sensor |
| Return temperature | `40012` | `sensor.heatwhisper_return_temp` | `sensor` | `°C`, `0.1` step | Read-only default sensor |
| Hot water top BT7 | `40013` | `sensor.heatwhisper_hot_water_top_bt7` | `sensor` | `°C`, `0.1` step | Read-only default sensor |
| Degree minutes | `43005` | `sensor.heatwhisper_degree_minutes` | `sensor` | `GM`, `0.1` step | Read-only by default even in `CONTROL` |
| Hot water comfort mode (optional) | `47041` | `select.heatwhisper_hot_water_comfort_mode` | `select` | `Eco`/`Normal`/`Luxury`/`Smart` | Requires `CONTROL` + explicit picker writable selection |

Writable entities (`number.*`, `select.*`, `switch.heatwhisper_allow_*`, `switch.heatwhisper_hot_water_production`) do not exist in `UNCLAIMED` or `CLAIMED` modes, or in `CONTROL` without explicit picker selection.

## Operational Warnings

- **NIBE Smart Control conflicts:** Disable NIBE built-in Smart Price Adaption if EnergyWizard controls `curve_offset` or `47041`.
- **Stale `Unavailable` handling:** Sensors go `Unavailable` after 120s without fresh NIBE bus frames; monitor `HeatWhisper Bus Healthy` and `HeatWhisper Last Write Status`.
- **EEPROM-friendly intervals:** Avoid rapid setpoint oscillation; keep schedule changes spaced by hours/price blocks. Identical repeats are deduplicated and per-register transmitted writes enforce a **60-second cooldown** in firmware.

## Manual Verification Log

| Test Scope | HeatWhisper Version | Pump Model / Firmware | Status | Tester / Date |
|---|---|---|---|---|
| EnergyWizard curve offset + telemetry loop | `pending` | `pending` | `pending` | `pending` |
