# Changelog

All notable changes to HeatWhisper are documented in this file.

## [Unreleased]

### Register Safeguards

- Added opt-in, device-local per-register safeguards configured from the authenticated picker **Register Safeguards** card: continuous actual-value timing, required `1..43200`-minute timeouts, six inactive templates (`{47011:0, 47041:1, 47370:1, 47371:1, 47387:1, 48132:0}`, `43005` excluded), persistent manual-latch state across restart/OTA, fail-closed boot behavior, and internal fallback restoration under `CONTROL`/model/bus/dedupe/60-second cooldown policy.
- Added truthful `<Register Name> Safeguard` diagnostics and `Reset <Register Name> Safeguard` recovery buttons.
- Safety boundary: safeguards never grant write permission, change selection/`CONTROL`, or replace pump protections.
- Verification: host tests and board/config checks pass, but hardware-in-loop verification remains pending (`docs/testing/hardware-in-loop.md`); host tests alone do not establish pump behavior.

### Security & Breaking Migration Notes (P0)

- **Three-state Option A runtime security model (`UNCLAIMED` → `CLAIMED` → `CONTROL`):**
  - Default firmware builds (`security_profile: universal`) ship browser-flashable with ESPHome runtime Noise API provisioning (`api.encryption: {}` + 15-minute `provisioning` window from boot), `improv_serial`, and **no** generic `web_server:`, captive portal/AP fallback, or unauthenticated network upload OTA.
  - Wi-Fi setup and encryption key/secret recovery are USB-only (Improv over USB or USB reflash/erase).
  - **Unlock Register Picker** (`15m` auto-lock) and **Unlock Firmware Upload** (`5m` one-shot auto-lock, ESP32/S3 `universal` only) are strictly independent HA switches; universal ESP32/S3 images also expose an **Update Channel** (`Stable` / `Beta`) selector persisted in flash to switch GitHub Pages HTTPS OTA feeds directly from Home Assistant.
  - All 17 default entities remain read-only sensors until `CLAIMED`, `CONTROL` is explicitly confirmed in the unlocked picker (followed by reboot), and specific registers are saved as writable (`v2` selection opt-in). Register `43005` (degree minutes) remains read-only by default even under `CONTROL`.
  - Optional local YAML builds may use `packages/security_hardened.yaml` (`api.encryption.key` + matching encrypted `ota: esphome`, zero public HTTP update paths). See [NIBE security & migration](docs/nibe-security-migration.md).

### Reliability & Correctness (P0)

- Write lifecycle tracker (`HeatWhisper Last Write Register`, `HeatWhisper Last Write Status`) tracks `pending` → `sent` → `accepted` (`0x6C`) → `confirmed` on real register readback, never on speculative transmit/ACK, with per-register **60-second EEPROM write cooldown** and `0x6C status=0x00` failure handling.
- Rollover-safe bus freshness (`HeatWhisper Bus Healthy`, `HeatWhisper Bus Age Seconds`) marks telemetry `Unavailable` and blocks writes after 120s without fresh NIBE frames, recovering cleanly even on identical values. Unconnected probe sentinels (`0x8000` / `0x80`) decode as `NAN` (`Unavailable`) instead of `-3276.8 °C`.
- Hardware & bridge hardening: `rx_buffer_size: 1024` on ESP32/S3 RS485 UART, 1.2 ms post-TX direction turnaround, thread-safe ESP-IDF picker command dispatch with 3 httpd sockets, atomic NVS `sync()`, physical 10s `GPIO0` `BOOT`-button pairing/control reset (ESP32/S3), and self-hosted `esp-web-tools@10.5.2`.
- 1-restart **Enable Control + Smart Optimizer Preset** (`preset=optimizer`) atomically enables `CONTROL` and exposes `{47011, 47041, 47370, 47371, 47387, 48132}` writable while keeping `43005` read-only in a single reboot.
- Startup alarm reset removed; `Reset Heat Pump Alarm` is explicit, `CONTROL` + native NIBE (`protocol 0`) + healthy-bus gated.
- One-shot exception after firmware updates: a reboot armed by a completed OTA automatically clears a latched alarm only when the live `45001` reading is exactly `251` (MODBUS40 comm loss); any other alarm is left for the user, and ordinary boots never auto-reset.
- Unified ESPHome node identity (`name: heat-whisper`, `friendly_name: HeatWhisper`) across ESP32, ESP32-S3 RS485, and Pico W boards; first known `0x6D` model discovery triggers one automatic reboot from fallback mode.

### Validation, Scope & Documentation (P1)

- Focused v1 scope on native NIBE `0x20` MODBUS40 (`NIBE_STABLE_MODELS`: 15 F/VVM models plus `experimental_models: true` gate for `SMO40`); removed broken `modbus_rtu` master code and 12 unverified/OEM/S-series maps.
- Modular 4-file C++ architecture (`heatwhisper.cpp`, `nibe_bus.cpp`, `picker_handler.cpp`, `ota_upload.cpp`, each ≤ 650 lines) and deterministic gzipped web UI (`picker.html` → `picker_ui.h`).
- Content-addressed `HW_META_POOL[]` catalog deduplication (`inline constexpr` across multi-TU builds) keeping firmware well within ESP32 and Pico W flash budgets.
- Deterministic register-map validator (`scripts/validate_register_maps.py`), clean-room NIBE ModbusManager CSV validator (`scripts/diff_modbus_manager_csv.py`), provenance ledger (`components/heatwhisper/models/PROVENANCE.md`), and clean-room `docs/protocol-references.md` (with third-party PDFs/sources removed and superseded pre-v1.0 specs archived).
- Pure NIBE framing/decode helpers extracted into `components/heatwhisper/nibe.h` with synthetic fixture replay tests and physical hardware-in-loop checklist (`docs/testing/hardware-in-loop.md`).
- Pinned Home Assistant entity contracts for EffektGuard, EnergyWizard, and EMHASS (`docs/integrations/`), plus compatibility matrix (`docs/nibe-compatibility.md`), `CONTRIBUTING.md`, `SECURITY.md`, and issue/PR templates.

### Performance & Runtime Efficiency

- Eliminated per-frame RS485 `hw_hex()` heap allocations at default `INFO` log level by guarding `ESP_LOGD("wire", ...)` behind the active logger level for `"wire"`.
- Replaced `std::queue<std::vector<uint8_t>> reads_` copy-pop-push rotation with zero-allocation round-robin polling over `polled_` using a 6-byte stack frame encoded via `nibe::encode_poll()`.
- Added `priority_read_addr_` post-write readback scheduling so the next NIBE `0x69` slot immediately polls the just-written register without disturbing the round-robin cursor.
- Switched `HeatWhisper Last Write Register` and `HeatWhisper Last Write Status` to event-driven updates (`update_interval: never` in `packages/base.yaml`), eliminating 1 Hz idle template polling.
