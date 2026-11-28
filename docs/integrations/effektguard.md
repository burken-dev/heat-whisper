# EffektGuard Integration Guide

This guide pins the entity contract between HeatWhisper and [EffektGuard](https://github.com/enoch85/EffektGuard) in Home Assistant.

> **Security & safety note:** In `UNCLAIMED` and `CLAIMED` modes, all exposed entities are read-only sensors (`sensor.*`). Even after enabling `CONTROL`, default registers stay read-only sensors (`sensor.*`) until you explicitly save writable selections in the unlocked picker UI.

## Setup Order (Option A Universal Flow)

1. Browser-flash the universal image ([Stable](https://burken-dev.github.io/heat-whisper/) / [Beta](https://burken-dev.github.io/heat-whisper/beta/)).
2. Configure Wi-Fi via **Improv over USB** (there is no fallback AP or captive portal).
3. Power down the heat pump, wire RS485 + 12V, enable **MODBUS 40** in pump service menu **5.2**, and power up (first known `0x6D` announcement auto-reboots once to expose the 17 model-supported default sensors).
4. Within 15 minutes of boot, click **Add** in Home Assistant → ESPHome to provision automatic Noise API encryption (`CLAIMED` mode).
5. Turn ON **Unlock Register Picker** on the HeatWhisper device in Home Assistant (auto-locks after 15 minutes).
6. Open `http://<node>/heatwhisper/registers`, confirm the pump model/protocol/firmware checkbox, click **Enable Heat Pump Control**, and press **Restart HeatWhisper** in Home Assistant (`CONTROL` mode).
7. Turn ON **Unlock Register Picker** again, uncheck **Read-only (sensor)** on `47011` (and `48132` if hot-water boost control is wanted), click **Save**, and press **Restart HeatWhisper**.
8. Configure EffektGuard to point at the entities below.

## Pinned Entity Contract

| Role | Register | HA Entity ID | Kind | Unit / Scale | Bounds / Options | Default State |
|---|---|---|---|---|---|---|
| Heating offset S1 | `47011` | `number.heatwhisper_heat_offset_s1` | `number` | Step `1` (factor `1`) | `-10..10` | `sensor.heatwhisper_heat_offset_s1` until `CONTROL` + explicit picker writable opt-in |
| Outdoor temp BT1 | `40004` | `sensor.heatwhisper_bt1_outdoor` | `sensor` | `°C` (factor `10`, step `0.1`) | Pump limits | Read-only sensor |
| Supply temp S1 | `40008` | `sensor.heatwhisper_supply_temp_s1` | `sensor` | `°C` (factor `10`, step `0.1`) | Pump limits | Read-only sensor |
| Return temp | `40012` | `sensor.heatwhisper_return_temp` | `sensor` | `°C` (factor `10`, step `0.1`) | Pump limits | Read-only sensor |
| Room temp S1 | `40033` | `sensor.heatwhisper_room_temp_s1` | `sensor` | `°C` (factor `10`, step `0.1`) | Pump limits | Read-only sensor |
| Degree minutes | `43005` | `sensor.heatwhisper_degree_minutes` | `sensor` | `GM` (factor `10`, step `0.1`) | `-3000..3000` | Read-only sensor by default even in `CONTROL` unless explicitly opted in via picker |
| Electrical addition power | `43084` | `sensor.heatwhisper_electrical_addition_power` | `sensor` | `kW` (factor `100`) | Pump limits | Read-only sensor |
| Operating priority | `43086` | `sensor.heatwhisper_operating_priority` | `sensor` | Priority code (`10`/`20`/`30`/`40`/`41`/`50`/`60`) | Enum code | Read-only sensor |
| Hot-water boost | `48132` | `select.heatwhisper_temporary_lux` | `select` | Discrete mode (`0`=`Off`, `1`=`3h`, `2`=`6h`, `3`=`12h`, `4`=`One time`) | `Off`/`3h`/`6h`/`12h`/`One time` | `sensor.heatwhisper_temporary_lux` until `CONTROL` + explicit picker writable opt-in |

Writable entities (`number.*`, `select.*`, `switch.heatwhisper_allow_*`, `switch.heatwhisper_hot_water_production`) do not exist in `UNCLAIMED` or `CLAIMED` modes, and do not exist in `CONTROL` mode until explicitly saved as writable in the picker.

## Operational Warnings

- **NIBE Smart Control / MyUplink conflicts:** Do not run NIBE Smart Control (Smart Price Adaption / Weather Control) concurrently with EffektGuard on overlapping offsets or hot-water targets.
- **Stale `Unavailable` handling:** If the RS485 bus stalls (`120s` NIBE / `30s` Modbus-RTU), `HeatWhisper Bus Healthy` turns OFF, sensors become `Unavailable`, and HeatWhisper drops queued writes. Ensure EffektGuard treats `unavailable`/`unknown` cleanly rather than writing recovery spikes.
- **EEPROM wear protection:** Keep offset adjustments spaced in hours (15–60 min minimum cadence for genuinely changing values). HeatWhisper deduplicates identical writes and coalesces queued updates, so only changing values trigger EEPROM writes on the pump.

## Manual Verification Log

| Test Scope | HeatWhisper Version | Pump Model / Firmware | Status | Tester / Date |
|---|---|---|---|---|
| EffektGuard full read + offset (`47011`) + hot-water boost (`48132`) cycle | `pending` | `pending` | `pending` | `pending` |
