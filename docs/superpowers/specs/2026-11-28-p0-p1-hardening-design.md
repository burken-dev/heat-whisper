# P0/P1 Correctness, Security & Validation — Design

Date: 2026-11-28
Status: Approved (Option A Universal HA-Provisioned Encryption)

## Goal

Make HeatWhisper safe to promote as a writable NIBE F/VVM bridge while preserving its core principles: a zero-logic local bridge, single browser flash without secrets files, native ESPHome/Home Assistant discovery, and compatibility with external energy optimizers.

The work is split into two independently shippable plans:

- **P0:** correctness and trust. No new models or features; fix unsafe behavior and establish explicit security boundaries.
- **P1:** focus and validation. Make the NIBE path reproducible, testable, documented, and ready for community adoption.

## Non-goals

- No built-in optimization policy; NIBE remains the authoritative plant controller.
- No new heat-pump brands or models in P0/P1.
- No custom identity provider, RBAC system, or per-register users.
- No signed-firmware infrastructure in P0/P1.
- No automatic installation of public updates; the user remains the update gate.
- No change to the 50-register selection cap, 4-slot write queue, stable entity naming, or public browser flasher.

## Constraints

- Keep the pinned ESPHome version in `requirements.txt` as the build source of truth.
- Preserve `heat-whisper` / `HeatWhisper` naming and existing Home Assistant entity IDs where safely possible.
- Universal firmware must support single-click browser flashing, Improv-over-USB Wi-Fi setup, zero-config HA discovery with automatic per-device Noise API encryption provisioning, and manual HTTPS pull updates on ESP32/S3. AP/captive-portal support and open network firmware uploads are removed in P0.
- Pico W remains manual UF2 flashing; network OTA security applies only to ESP32/S3.
- Public GitHub Pages artifacts remain available over HTTPS. ESPHome's HTTP-update manifest currently requires MD5; treat it as a corruption check, not an authenticity guarantee.
- Existing NVS selections and mode overrides must survive OTA. Existing beta devices boot `UNCLAIMED` and read-only after upgrading until Home Assistant claims them with an encryption key.

---

## P0 requirements

### P0-1 Model-scoped catalog correctness

Register metadata must be resolved by **active protocol/model + address**, never by a global address merge.

- `factor`, `size`, read/write tier, min/max, Modbus function code, word order, title, unit, device class, state class, and entity hint must all come from the active model.
- A register that is read-only in the active model must never become a writable entity, even if another model uses the same address as R/W.
- Unknown models use a conservative read-only fallback containing only factory-default sensor addresses; writes and picker mutation are disabled.
- Entity creation runs immediately at `setup()` using the active pinned/NVS model, or `HW_FALLBACK_META` read-only sensors when unknown. First-ever detection of a known compiled model from fallback mode persists the model and triggers a one-time automatic `safe_reboot()` so full model sensors appear without manual power-cycling. A model change after model-specific entity creation fails closed (`model_reboot_required`) and requires reboot before writable entities can be rebuilt.
- Code generation must fail if duplicate addresses within one model disagree on metadata.

### P0-2 Device-side authorization

Browser checks are convenience only. The device must enforce the real boundary.

- `POST /heatwhisper/registers/save` requires a claimed device (`api_provisioned()`), an active **Unlock Register Picker** window from Home Assistant, a known model without pending reboot, and accepts only addresses present in the active model.
- The device enforces read-only overrides, safety tiers, bounds, and the 50-slot cap server-side.
- `queue_write()` and transmit-time slots reject writes unless security mode is `CONTROL`, the active model is known (not `model_reboot_required`), the address is writable in that model, and bus data is fresh.
- Unknown or stale state fails closed: log the rejected write, do not enqueue it, and still ACK `0x6B` slots cleanly on NIBE.
- Non-NIBE/unknown transports cannot inherit NIBE write permissions.

### P0-3 Security profiles, HA key provisioning, and control grants

Compiled profiles are `UNIVERSAL` (default browser-flashable, runtime HA key provisioning) and `HARDENED` (optional YAML-managed static key + encrypted native OTA). Effective runtime security mode is derived from whether an API encryption key is provisioned plus a persisted model/protocol-bound `ControlGrant`:

```text
no API encryption key provisioned       -> UNCLAIMED (read-only, picker locked)
API key provisioned + no valid grant    -> CLAIMED   (read-only, picker HA-gated)
API key provisioned + valid grant       -> CONTROL   (adopted functions + approved writes)
invalid/corrupt/changed grant           -> CLAIMED, writes denied
```

| Mode | Allowed | Denied |
|---|---|---|
| `UNCLAIMED` | Read-only telemetry, USB Improv Wi-Fi setup, manual HTTPS update entity on ESP32/S3, HA discovery + 15-min Noise PSK provisioning | Pump writes, picker mutations, control enablement, alarm reset, network firmware upload, AP/captive portal |
| `CLAIMED` | Encrypted HA API, HA-triggered restart/update, HA **Unlock Register Picker** switch (15-min auto-lock) opening port-80 picker, mode changes, control enablement | Pump writes and alarm reset until a valid control grant exists; picker mutations while locked |
| `CONTROL` | Claimed functions plus approved writable entities and manual NIBE alarm reset | Writes outside active-model policy, stale-data writes, non-NIBE alarm reset |

Approved flow (Option A):

- Universal image ships secret-free with `api: encryption: {}` + `provisioning: timeout: 15min`, `improv_serial`, no `web_server:`, no `ota: platform: esphome`, no `ota: platform: web_server`, and no AP/captive portal.
- ESP32/S3 universal devices retain the fixed HTTPS public `update` entity (triggered only through the encrypted HA API).
- On first **Add** in Home Assistant, HA automatically provisions a unique 32-byte Noise encryption key (`CLAIMED`), locking out unauthenticated LAN API clients.
- Generic ESPHome `web_server:` is absent so port 80 exposes no unauthenticated REST entity controls. The lightweight `web_server_base` picker UI stays read-only (`403` on all mutating POSTs) unless the user turns ON **Unlock Register Picker** in Home Assistant (auto-locks after 15 minutes).
- Control enablement is a simple confirmation checkbox + button in the unlocked picker UI (`POST /heatwhisper/control/enable`, plus `POST /heatwhisper/control/disable`), persisting `ControlGrant { version, protocol, confirmed_model, pending_reboot }` and requiring a reboot (`Restart HeatWhisper` button in HA) before writable entities are created.
- A valid grant survives updates while API key, protocol, and model match. Model/protocol change, corrupt grant, or clearing the API key invalidates control.
- Power users who want zero public HTTP manifest dependencies can build locally with `packages/security_hardened.yaml` (static `!secret heatwhisper_api_key` shared with encrypted native OTA, no `ota_update.yaml`).
- `FINAL_VALIDATE_SCHEMA` in `components/heatwhisper/__init__.py` enforces these contracts at `esphome config` time.

### P0-4 Alarm policy

- Remove the unconditional startup write to `45171`.
- Alarm reset is available only in `CONTROL`, only in NIBE mode, and only as an explicit user action.
- The device never silently clears an unknown alarm.

### P0-5 Truthful bus and write state

- Expose `HeatWhisper Bus Healthy`, `HeatWhisper Bus Age Seconds` (`NAN` before first valid frame), `HeatWhisper Last Write Register`, `HeatWhisper Last Write Status`, and `HeatWhisper Security Mode`.
- Mark telemetry `Unavailable` (`NAN`) after timeout (120s NIBE / 30s Modbus) instead of republishing stale values via `HeartbeatFilter`, and restore states immediately upon recovery even if the reading matches the pre-stale value.
- Reject writes while stale.
- Distinguish `pending`, `sent`, `accepted`, `confirmed` (matching readback raw value for stateful controls), and `failed` (with 60s confirmation timeout).
- Controls retain the last observed value until readback; never publish optimistic desired state.

### P0-6 Conservative model-aware defaults

- Factory defaults are filtered against the active model; missing registers are skipped.
- `UNCLAIMED` and `CLAIMED` modes expose default registers as sensors only.
- Even in `CONTROL` mode, defaults remain sensors until explicitly saved writable in the picker; `43005` degree minutes stays read-only on v1 migration.
- Unknown models receive only the conservative read-only fallback set.

---

## P1 requirements

### P1-1 NIBE-only stable scope

- Public documentation and picker present NIBE F/VVM as the stable product.
- Non-NIBE transports and incomplete Modbus features are hidden behind `experimental_models: true` (using `HW_META_POOL[]` deduplication so all 28 models fit flash).
- Unsupported function codes (`FC01`/`FC02`), static YAML UART settings, and single-register `FC16` block-write limitations are documented or rejected cleanly before experimental use.

### P1-2 Reproducible compatibility validation

- Publish a compatibility matrix covering pump/controller, firmware, board, HeatWhisper version, read/write status, tester, and date.
- Extract pure NIBE framing/decode helpers into `nibe.h` and add replay fixtures/tests for supported NIBE models.
- Add a manual hardware-in-loop checklist for first boot, power loss, network loss, restart, write readback, and alarm behavior.

### P1-3 Optimizer interoperability

- Verify EffektGuard first, then EnergyWizard and EMHASS.
- Publish exact entity mappings and sample configurations matching P0's Option A setup flow (`Unlock Register Picker` → enable control → select writable entities → restart).
- Add contract tests that pin required entity IDs, units, ranges, and writable/read-only behavior.
- Do not claim verified compatibility without a dated tested configuration.

### P1-4 Release and community readiness

- Add `CHANGELOG.md`, `CONTRIBUTING.md`, `SECURITY.md`, and issue/PR templates.
- Publish human-readable release notes and migration notes for security-mode changes.
- Document the GitHub release trust boundary, local threat model, no-WAN exposure rule, and USB recovery steps.

### P1-5 Register-map provenance

- Add deterministic map validation script (`scripts/validate_register_maps.py`) and `PROVENANCE.md` in CI.
- Clean up existing float bounds / whitespace units and reject malformed/conflicting maps in CI.

---

## Acceptance criteria

P0 is complete when:

1. All existing and new P0 tests pass (`pytest`).
2. `esphome config` and `esphome compile` pass for ESP32, ESP32-S3, and Pico W.
3. Per-model metadata isolates F750/VVMS320 `40018` and F1345 `40011`.
4. Universal firmware boots `UNCLAIMED`, requires HA Noise key provisioning (`CLAIMED`), gates port-80 picker mutations behind **Unlock Register Picker**, and forbids AP/captive portal/open network upload OTA/generic `web_server`.
5. `FINAL_VALIDATE_SCHEMA` rejects insecure universal and hardened configurations at config time.
6. Control requires a persisted model/protocol grant, explicit enablement, reboot, and rejects stale/unknown/changed-model writes.
7. Startup no longer resets alarms.
8. Bus health (with identical-value stale recovery) and value-verified write status are visible in Home Assistant.

P1 is complete when:

1. Stable documentation claims only verified NIBE configurations.
2. At least two pump/controller/firmware combinations have recorded hardware validation evidence.
3. EffektGuard has a tested, documented HeatWhisper configuration.
4. Release/support/security documentation exists and matches actual behavior.
5. Register maps can be validated reproducibly in CI.
