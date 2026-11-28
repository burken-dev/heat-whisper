# Changelog

All notable changes to HeatWhisper are documented in this file.

## [Unreleased]

### Security & Breaking Migration Notes (P0)

- **Three-state Option A runtime security model (`UNCLAIMED` → `CLAIMED` → `CONTROL`):**
  - Default firmware builds (`security_profile: universal`) ship browser-flashable with ESPHome runtime Noise API provisioning (`api.encryption: {}` + 15-minute `provisioning` window from boot), `improv_serial`, and **no** generic `web_server:`, captive portal/AP fallback, or unauthenticated network upload OTA.
  - Wi-Fi setup and encryption key/secret recovery are USB-only (Improv over USB or USB reflash/erase).
  - **Unlock Register Picker** (`15m` auto-lock) and **Unlock Firmware Upload** (`5m` one-shot auto-lock, ESP32/S3 `universal` only) are strictly independent HA switches; universal ESP32/S3 images also expose an **Update Channel** (`Stable` / `Beta`) selector persisted in flash to switch GitHub Pages HTTPS OTA feeds directly from Home Assistant.
  - All 17 default entities remain read-only sensors until `CLAIMED`, `CONTROL` is explicitly confirmed in the unlocked picker (followed by reboot), and specific registers are saved as writable (`v2` selection opt-in). Register `43005` (degree minutes) remains read-only by default even under `CONTROL`.
  - Optional local YAML builds may use `packages/security_hardened.yaml` (`api.encryption.key` + matching encrypted `ota: esphome`, zero public HTTP update paths). See [NIBE security & migration](docs/nibe-security-migration.md).

### Reliability & Correctness (P0)

- Write lifecycle tracker (`HeatWhisper Last Write Register`, `HeatWhisper Last Write Status`) only reports `CONFIRMED` on real register readback, never on speculative transmit/ACK.
- Rollover-safe bus freshness (`HeatWhisper Bus Healthy`, `HeatWhisper Bus Age Seconds`) marks telemetry `Unavailable` and blocks writes after 120s without fresh NIBE frames (30s for Modbus-RTU), recovering cleanly even on identical values.
- Startup alarm reset removed; `Reset Heat Pump Alarm` is explicit, `CONTROL` + native NIBE (`protocol 0`) + healthy-bus gated.
- One-shot exception after firmware updates: a reboot armed by a completed OTA automatically clears a latched alarm only when the live `45001` reading is exactly `251` (MODBUS40 comm loss); any other alarm is left for the user, and ordinary boots never auto-reset.
- Unified ESPHome node identity (`name: heat-whisper`, `friendly_name: HeatWhisper`) across ESP32, ESP32-S3 RS485, and Pico W boards; first known `0x6D` model discovery triggers one automatic reboot from fallback mode.

### Validation, Scope & Documentation (P1)

- Explicit `NIBE_STABLE_MODELS` scope (`F1145`, `F1155`, `F1245`, `F1255`, `F1345`, `F1355`, `F370`, `F470`, `F730`, `F750`, `VVM225`, `VVM310`, `VVM320`, `VVM325`, `VVM500`) and `experimental_models: true` gate for Modbus-RTU and other models.
- Content-addressed `HW_META_POOL[]` catalog deduplication keeping even 28-model experimental builds well within ESP32 and Pico W flash budgets.
- Deterministic register-map validator (`scripts/validate_register_maps.py`) and provenance ledger (`components/heatwhisper/models/PROVENANCE.md`).
- Pure NIBE framing/decode helpers extracted into `components/heatwhisper/nibe.h` with synthetic fixture replay tests and physical hardware-in-loop checklist (`docs/testing/hardware-in-loop.md`).
- Pinned Home Assistant entity contracts for EffektGuard, EnergyWizard, and EMHASS (`docs/integrations/`), plus compatibility matrix (`docs/nibe-compatibility.md`), `CONTRIBUTING.md`, `SECURITY.md`, and issue/PR templates.

### Performance & Runtime Efficiency

- Eliminated per-frame RS485 `hw_hex()` heap allocations at default `INFO` log level by guarding `ESP_LOGD("wire", ...)` behind the active logger level for `"wire"`.
- Replaced `std::queue<std::vector<uint8_t>> reads_` copy-pop-push rotation with zero-allocation round-robin polling over `polled_` using a 6-byte stack frame encoded via `nibe::encode_poll()`.
- Added `priority_read_addr_` post-write readback scheduling so the next NIBE `0x69` slot immediately polls the just-written register without disturbing the round-robin cursor.
- Switched `HeatWhisper Last Write Register` and `HeatWhisper Last Write Status` to event-driven updates (`update_interval: never` in `packages/base.yaml`), eliminating 1 Hz idle template polling.
