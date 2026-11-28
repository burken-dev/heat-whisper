# P0/P1 Correctness, Security & Validation — Design

Date: 2026-11-28
Status: Approved for planning

## Goal

Make HeatWhisper safe to promote as a writable NIBE F/VVM bridge while preserving its core principles: a zero-logic local bridge, easy browser flashing, native ESPHome/Home Assistant discovery, and compatibility with external energy optimizers.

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
- Factory firmware must still support browser flashing, Improv-over-USB Wi-Fi setup, and zero-config read-only Home Assistant discovery. AP/captive-portal support is removed from P0.
- Pico W remains manual UF2 flashing; network OTA security applies only to ESP32/S3.
- Public GitHub Pages artifacts remain available over HTTPS. ESPHome's HTTP-update manifest currently requires MD5; treat it as a corruption check, not an authenticity guarantee.
- Existing NVS selections and mode overrides must survive OTA. Existing beta devices must fail closed into read-only factory mode after upgrading until adopted.

---

## P0 requirements

### P0-1 Model-scoped catalog correctness

Register metadata must be resolved by **active protocol/model + address**, never by a global address merge.

- `factor`, `size`, read/write tier, min/max, Modbus function code, word order, title, unit, device class, state class, and entity hint must all come from the active model.
- A register that is read-only in the active model must never become a writable entity, even if another model uses the same address as R/W.
- Unknown models use a conservative read-only fallback containing only factory-default sensor addresses; writes and picker mutation are disabled.
- The default generated firmware catalog contains only the 15 documented NIBE F/VVM models. Other JSON maps remain reference-only so the firmware fits target app partitions.
- Unpinned setup immediately creates conservative read-only fallback sensors so already-connected Home Assistant clients can list them. Model announcements persist/activate metadata; model-specific writable entities are created after the adoption/control reboot. A model change after control entities exist fails closed and requires reboot.
- Code generation must fail if duplicate addresses within one model disagree on metadata.

### P0-2 Device-side authorization

Browser checks are convenience only. The device must enforce the real boundary.

- `POST /heatwhisper/registers/save` accepts only addresses present in the active model.
- The device enforces read-only overrides, safety tiers, bounds, and the 50-slot cap server-side.
- `queue_write()` rejects writes unless security mode is `CONTROL`, the active model is known, the address is writable in that model, and bus data is fresh.
- Unknown or stale state fails closed: log the rejected write and do not enqueue it.
- Non-NIBE/unknown transports cannot inherit NIBE write permissions.

### P0-3 Security profiles, control grants, and update boundaries

`FACTORY` and `ADOPTED` are derived from the compiled security profile. Only a model/protocol-bound control grant is persisted:

```text
factory profile                       -> FACTORY
adopted profile + no valid grant      -> ADOPTED
adopted profile + valid matching grant-> CONTROL
invalid/corrupt/changed grant         -> ADOPTED, writes denied
```

| Mode | Allowed | Denied |
|---|---|---|
| `FACTORY` | Read-only telemetry, USB Improv Wi-Fi setup, manual public HTTPS update checks/downloads on ESP32/S3, Home Assistant discovery | Pump writes, all network firmware upload, restart/factory reset, alarm reset, protocol changes, picker mutation |
| `ADOPTED` | Factory telemetry plus encrypted native API, encrypted native OTA, digest-authenticated web picker, register selection, restart | Pump writes and alarm reset until a valid control grant exists |
| `CONTROL` | Adopted functions plus approved writable entities and manual NIBE alarm reset | Writes outside active-model policy, stale-data writes, non-NIBE alarm reset |

Approved flow:

- Factory uses a secret-free public image, plaintext read-only API for discovery, USB Improv, no native OTA, no web OTA, and no AP/captive portal.
- ESP32/S3 factory devices retain the fixed HTTPS public update entity for manual convenience. Any LAN client can trigger that public factory update/reboot; this is an accepted limitation.
- Adoption uses ESPHome Device Builder/dashboard to generate a unique API encryption key, digest web-admin password, and adopted YAML profile.
- The adopted application is serial-flashed over USB. It contains encrypted native API/OTA, authenticated web access, no public HTTP update path, and no regular web OTA.
- Home Assistant's plaintext factory entry is removed/re-added with the generated encryption key; seamless continuation is not promised.
- `POST /heatwhisper/control/enable` requires adopted web authentication, a known active NIBE model, and explicit model/firmware confirmation. It persists `ControlGrant { version, protocol, confirmed_model, pending_reboot }`; the pending flag keeps the device effectively `ADOPTED` until the next boot clears it and creates writable entities.
- A valid grant survives adopted OTA while protocol/model match. Model/protocol change, corrupt grant, or factory reflash invalidates control.
- Factory reflash always forces `FACTORY` and clears any grant because the firmware lacks the required protections.
- Existing beta devices upgrade through their current trusted OTA path, preserve Wi-Fi/selections, boot read-only, and then follow USB adoption.
- Pico W uses encrypted API/authenticated web, USB Improv, and manual UF2 only; it has no network OTA or captive portal.
- Downgrade prevention means removing unauthenticated network downgrade paths. It does not claim cryptographic anti-rollback against a key holder or physical USB reflash.

### P0-4 Alarm policy

- Remove the unconditional startup write to `45171`.
- Alarm reset is available only in `CONTROL`, only in NIBE mode, and only as an explicit user action.
- The device never silently clears an unknown alarm.
- A communication-specific recovery policy, if added later, must detect the exact alarm and be independently tested.

### P0-5 Truthful bus and write state

- Expose bus health and age of last successful pump response.
- Mark telemetry stale/unavailable after a defined timeout instead of continuously republishing old values as current.
- Reject writes while stale.
- Distinguish `pending`, `sent`, `accepted`, `confirmed`, and `failed` write states. A sent frame or Modbus ACK is not proof of physical state.
- Controls retain the last observed value until readback; they do not publish an optimistic desired value as confirmed state.

### P0-6 Conservative model-aware defaults

- Factory defaults are filtered against the active model; missing registers are skipped.
- Factory and adopted modes expose default registers as sensors only.
- `43005` degree minutes is read-only by default; users may explicitly opt in later.
- Unknown models receive only the conservative read-only fallback set.

---

## P1 requirements

### P1-1 NIBE-only stable scope

- Public documentation and picker present NIBE F/VVM as the stable product.
- Non-NIBE transports and incomplete Modbus features are hidden behind an explicit experimental opt-in or removed from stable claims.
- Unsupported function codes, unapplied UART settings, and known block-write limitations are documented or disabled before experimental use.

### P1-2 Reproducible compatibility validation

- Publish a compatibility matrix covering pump/controller, firmware, board, HeatWhisper version, read/write status, tester, and date.
- Add captured-frame fixtures and replay tests for supported NIBE models.
- Add a manual hardware-in-loop checklist for first boot, power loss, network loss, restart, write readback, and alarm behavior.

### P1-3 Optimizer interoperability

- Verify EffektGuard first, then EnergyWizard and EMHASS.
- Publish exact entity mappings and sample configurations.
- Add contract tests that pin required entity IDs, units, ranges, and writable/read-only behavior.
- Do not claim “out of the box” compatibility without a dated tested configuration.

### P1-4 Release and community readiness

- Add `CHANGELOG.md`, `CONTRIBUTING.md`, `SECURITY.md`, and issue templates.
- Publish human-readable release notes and migration notes for security-mode changes.
- Document the GitHub release trust boundary: protected tags, 2FA, reviewed workflow changes, stable/beta channels, and no untrusted publishing.
- Add a public support policy and security reporting route, including the USB-only recovery model and accepted factory-update limitation.

### P1-5 Register-map provenance

- Restore reproducible map validation/conversion tooling or replace it with a documented validation script.
- Record source, revision, transformations, and known model/firmware caveats for each map.
- CI must reject malformed maps, duplicate conflicting rows, and unit/size regressions.

---

## Acceptance criteria

P0 is complete when:

1. All 146 existing tests plus new P0 tests pass.
2. `esphome config` and compile checks pass for ESP32, ESP32-S3, and Pico W.
3. Generated F750/VVMS320 collision cases prove model-scoped read/write metadata.
4. Factory firmware cannot write to the pump or accept local firmware upload.
5. Adopted firmware uses encrypted API/OTA, digest web authentication, USB adoption, and no public update path.
6. Control requires a persisted model/protocol grant, explicit enablement, reboot, and rejects stale/unknown-model writes.
7. Startup no longer resets alarms.
8. Bus health and write status are visible in Home Assistant.

P1 is complete when:

1. Stable documentation claims only verified NIBE configurations.
2. At least two pump/controller/firmware combinations have recorded validation evidence.
3. EffektGuard has a tested, documented HeatWhisper configuration.
4. Release/support/security documentation exists and matches actual behavior.
5. Register maps can be validated reproducibly in CI.
