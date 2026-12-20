# EMHASS Integration Guide

This guide pins the entity contract for driving a NIBE heat pump with [EMHASS](https://github.com/davidusb-geek/emhass) via HeatWhisper in Home Assistant.

> **Security & safety note:** Expose sensors first, verify accuracy against the pump display, and opt specific control registers into writable mode only after Home Assistant pairing (`CLAIMED`) and `CONTROL` enablement via **Unlock Register Picker**.

## Setup Order (Option A Universal Flow)

1. Browser-flash the universal image → configure Wi-Fi via **Improv over USB**.
2. Isolate mains power, wire RS485 + 12V to the NIBE bus (wall-mount outside the metal chassis for strong Wi-Fi), enable **MODBUS 40 ON** in pump menu **5.2** (or **5.2.4** on `F1345`/`F1355`/`SMO 40`/`VVM`, controller firmware `> 3000`; unconnected RMU systems OFF), and power up (first known `0x6D` announcement auto-reboots once).
3. Click **Add** in Home Assistant within 15 minutes of boot (`CLAIMED` mode, Noise encryption provisioned; hold `BOOT` on ESP32/ESP32-S3 for 10s to reset pairing if needed).
4. Turn ON **Unlock Register Picker** in HA, open `http://<node>/heatwhisper/registers`, tick confirmation and click **Enable Control + Smart Optimizer Preset (1 restart)** (atomically marks `47011`, `47041`, `47370`, `47371`, `47387`, `48132` writable and keeps `43005` read-only in 1 reboot — or configure registers manually), and press **Restart HeatWhisper**.
5. Configure EMHASS automation templates around those entities.

## Pinned Entity Contract

| Role | Register | HA Entity ID | Kind | Unit / Bounds | Notes |
|---|---|---|---|---|---|
| Outdoor temp BT1 | `40004` | `sensor.heatwhisper_bt1_outdoor` | `sensor` | `°C`, `0.1` step | Always read-only sensor |
| Supply temp S1 | `40008` | `sensor.heatwhisper_supply_temp_s1` | `sensor` | `°C`, `0.1` step | Always read-only sensor |
| Return temp | `40012` | `sensor.heatwhisper_return_temp` | `sensor` | `°C`, `0.1` step | Always read-only sensor |
| Electrical addition power | `43084` | `sensor.heatwhisper_electrical_addition_power` | `sensor` | `kW`, `0.01` step | Load/forecast feedback |
| Degree minutes | `43005` | `sensor.heatwhisper_degree_minutes` | `sensor` | `GM`, `0.1` step | Read-only by default even in `CONTROL` |
| Heat offset S1 | `47011` | `number.heatwhisper_heat_offset_s1` | `number` | `-10..10`, step `1` | Requires `CONTROL` + explicit picker writable selection |
| Hot water comfort mode | `47041` | `select.heatwhisper_hot_water_comfort_mode` | `select` | `Eco`/`Normal`/`Luxury`/`Smart` | Requires `CONTROL` + explicit picker writable selection |
| Allow additive heating | `47370` | `switch.heatwhisper_allow_additive_heating` | `switch` | `0`/`1` | Requires `CONTROL` + explicit picker writable selection |
| Allow heating | `47371` | `switch.heatwhisper_allow_heating` | `switch` | `0`/`1` | Requires `CONTROL` + explicit picker writable selection |
| Hot water production | `47387` | `switch.heatwhisper_hot_water_production` | `switch` | `0`/`1` | Requires `CONTROL` + explicit picker writable selection |
| Temporary Lux | `48132` | `select.heatwhisper_temporary_lux` | `select` | `Off`/`3h`/`6h`/`12h`/`One time` | Requires `CONTROL` + explicit picker writable selection |

Writable entities (`number.*`, `select.*`, `switch.heatwhisper_allow_*`, `switch.heatwhisper_hot_water_production`) do not exist in `UNCLAIMED` or `CLAIMED` modes, or in `CONTROL` until explicitly saved as writable in the picker.

## Operational Warnings

- **NIBE Smart Control conflicts:** Disable NIBE built-in Smart Price Adaption before letting EMHASS schedule heating/hot-water modes.
- **Stale `Unavailable` handling:** Guard EMHASS HA automations with `HeatWhisper Bus Healthy` (`is_state('binary_sensor.heatwhisper_bus_healthy', 'on')`) and check sensor states are not `unavailable`.
- **EEPROM-friendly intervals:** Publish EMHASS decisions on hourly / 30–60 min slots rather than sub-minute loops. Identical values are deduplicated and per-register writes enforce a **60-second cooldown** in firmware.

## Manual Verification Log

| Test Scope | HeatWhisper Version | Pump Model / Firmware | Status | Tester / Date |
|---|---|---|---|---|
| EMHASS deferrable heating/DHW schedule | `pending` | `pending` | `pending` | `pending` |
