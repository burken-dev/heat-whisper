# P0 Correctness & Security Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make HeatWhisper fail closed by correcting model-scoped register metadata, enforcing device-side write authorization, introducing factory/adopted/control security modes, removing silent alarm resets, and exposing truthful bus/write state.

**Architecture:** Move from one global address table to per-model metadata arrays selected at runtime. Derive factory/adopted behavior from compiled security profiles and persist only a model/protocol-bound control grant. The universal factory image remains easy to browser-flash and discover but incapable of pump control or network firmware upload; adopted devices are serial-flashed with encrypted API/OTA and digest-authenticated web administration.

**Tech Stack:** C++17, ESPHome 2026.9.x, Python 3.12, pytest, `g++`, NVS preferences, GitHub Actions.

**Spec:** [docs/superpowers/specs/2026-11-28-p0-p1-hardening-design.md](../specs/2026-11-28-p0-p1-hardening-design.md)

## Global Constraints

- Preserve zero-logic bridge behavior; NIBE remains the authoritative controller.
- Preserve `heat-whisper` / `HeatWhisper` naming and existing entity IDs where safe.
- Preserve the 50-register cap, 4-slot write queue, browser flasher, USB Improv, and read-only zero-config HA discovery.
- Remove AP/captive-portal support in P0; Wi-Fi setup and recovery use USB Improv.
- Unknown models and stale bus data always fail closed.
- Default generated firmware catalogs include only the 15 documented NIBE F/VVM models; other JSON maps remain reference-only to fit target app partitions.
- Factory firmware must not expose any network firmware upload or pump writes.
- Adopted firmware uses one unique API encryption key for both native API and encrypted native OTA, plus digest web authentication.
- Public HTTP OTA is factory-only on ESP32/S3 and remains manual; adopted devices update through personalized encrypted native OTA.
- Existing beta devices upgrade into `FACTORY` and require USB adoption before writes return.
- All existing tests and all three `esphome config` checks must continue to pass.

## Review Focus

- **Same address, different model semantics:** F750 `40018` is read-only hot-gas temperature; VVMS320 `40018` is writable degree-minute limiting. Task 1 pins both.
- **Unknown, late, or changed model:** no inherited writable metadata; unpinned setup immediately creates fallback sensors; a later model change after control entities exist fails closed until reboot. Tasks 2, 3, and 8 test this.
- **Stale or restarted bus:** no write is accepted from old telemetry and heartbeat does not present old data as current. Tasks 3 and 6 test this.
- **Existing beta upgrade:** old open devices must fail closed without losing saved selections. Task 4 tests migration.
- **Secure profile downgrade:** adopted devices must have no public-manifest or unauthenticated network downgrade path. Key holders and physical USB reflash remain trusted administrators. Task 4 separates update paths.

---

## File Structure

| File | Action | Responsibility |
|---|---|---|
| `components/heatwhisper/registers.py` | Modify | Emit per-model metadata and conservative fallback metadata |
| `components/heatwhisper/catalog.h` | Regenerate | Per-model arrays; no global metadata merge |
| `components/heatwhisper/heatwhisper.h` | Modify | Active-model lookup, security mode, bus/write status APIs |
| `components/heatwhisper/heatwhisper.cpp` | Modify | Runtime model selection, endpoint authorization, state publication |
| `components/heatwhisper/control_grant.h` | Create | Host-compilable control-grant validation and effective-mode helpers |
| `components/heatwhisper/bus_health.h` | Create | Host-compilable freshness tracking |
| `components/heatwhisper/write_status.h` | Create | Host-compilable write-status state machine |
| `components/heatwhisper/__init__.py` | Modify | `security_profile` config key, profile validation, and codegen setter |
| `packages/base.yaml` | Modify | Common diagnostics only; no open local OTA or destructive factory controls |
| `packages/security_factory.yaml` | Create | Factory read-only API/web profile with USB Improv and no network upload OTA |
| `packages/security_adopted.yaml` | Create | Encrypted API/OTA and authenticated web profile |
| `packages/ota_update.yaml` | Modify | Factory-only public HTTP update package |
| `heatwhisper_esp32.yaml` | Modify | Include factory security profile by default |
| `heatwhisper_esp32_s3_rs485.yaml` | Modify | Include factory security profile by default |
| `heatwhisper_pico_w.yaml` | Modify | Include factory security profile; manual UF2 remains |
| `tests/test_catalog.py` | Modify | Per-model collision and fallback tests |
| `tests/test_runtime_catalog.py` | Create | Generated catalog + active-model lookup contracts |
| `tests/test_control_grant.py` | Create | Effective-mode, grant validation, and write policy tests |
| `tests/test_bus_health.py` | Create | Fresh/stale transition tests |
| `tests/test_write_status.py` | Create | Write status transition tests |
| `tests/test_security_config.py` | Create | Resolved factory/adopted ESPHome config contracts |
| `tests/test_final_fixes.py` | Modify | Remove obsolete global metadata/open OTA assumptions |
| `docs/nibe-security-migration.md` | Create | Beta-to-factory/adopted migration and recovery guide |

---

### Task 1: Per-model catalog generation

**Files:**
- Modify: `components/heatwhisper/registers.py:129-237`
- Modify: `components/heatwhisper/catalog.h` (generated)
- Test: `tests/test_catalog.py`

**Interfaces:**
- Consumes: model JSON maps, `entity_hints.json`, `transports.json`, string-pool indices.
- Produces: `HwMeta` containing all per-register metadata; `HwModel { const char *name; const HwMeta *meta; uint16_t meta_n; }`; one sorted `HW_MODEL_<MODEL>[]` array per model; `HW_FALLBACK_META[]` containing factory-default sensor addresses with `rw = 0`.

- [ ] **Step 1: Add failing catalog tests**

Add assertions that:

- `HW_MODEL_F750` register `40018` has read-only tier and title `EB100-EP14-BT14 Hot Gas Temp`.
- `HW_MODEL_VVMS320` register `40018` has writable advanced tier and degree-minute metadata.
- `HW_MODEL_F1345` register `40011` retains its own read-only `s16` metadata.
- Generated header contains no global `HW_META[]` table.
- Every `HW_FALLBACK_META` row has `rw = 0`.
- Two conflicting rows for the same model/address raise `ValueError` during generation.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_catalog.py -v`
Expected: FAIL on missing per-model arrays/global `HW_META[]`.

- [ ] **Step 3: Replace global merge with per-model emission**

In `registers.py`:

1. Remove `_by_reg()` from the generation path.
2. Validate each model independently for duplicate conflicting addresses.
3. Emit one sorted `HwMeta` array per model containing address, factor, size, tier, bounds, FC, word order, title, unit, device class, state class, hint kind, and hint options.
4. Emit `HW_MODELS[]` entries pointing at each model array.
5. Emit `HW_FALLBACK_META[]` from `DEFAULT_ENABLED` sensor candidates, forcing read-only metadata and using a documented conservative reference for decoding fields.

- [ ] **Step 4: Regenerate `catalog.h`**

Run: `esphome config heatwhisper_esp32.yaml`
Expected: valid config and regenerated `components/heatwhisper/catalog.h`.

- [ ] **Step 5: Run catalog tests**

Run: `python3 -m pytest tests/test_catalog.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add components/heatwhisper/registers.py components/heatwhisper/catalog.h tests/test_catalog.py
git commit -m "fix: generate register metadata per model"
```

---

### Task 2: Runtime active-model lookup

**Files:**
- Modify: `components/heatwhisper/heatwhisper.h:85-156`
- Modify: `components/heatwhisper/heatwhisper.cpp:67-238,822-940`
- Create: `tests/test_runtime_catalog.py`

**Interfaces:**
- Consumes: `HW_MODELS`, `HW_MODELS_N`, `HW_FALLBACK_META`, `HW_FALLBACK_META_N` from Task 1.
- Produces: `bool HeatWhisperComponent::activate_model_(const std::string &model)`, `const HwMeta *HeatWhisperComponent::meta_for(uint16_t addr) const`, `const HwModel *HeatWhisperComponent::active_model() const`, `bool model_known() const`, `bool model_reboot_required() const`.

- [ ] **Step 1: Write failing runtime catalog tests**

Add a host-compiled `catalog.h` harness and source contracts asserting:

- `activate_model_("F750")` selects `HW_MODEL_F750`.
- Unknown names select `HW_FALLBACK_META` and return false.
- `meta_for(40018)` returns different `rw/title/size` for F750 and VVMS320.
- `create_entities()` and `list_json_()` call member `meta_for`, not a global lookup.
- With no pinned model, setup immediately uses fallback sensors so preconnected clients can list them.
- A different announcement after entity creation sets `model_reboot_required`, disables writes, and does not mutate metadata under existing entities.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_runtime_catalog.py -v`
Expected: FAIL because global `meta_for` and no activation API exist.

- [ ] **Step 3: Implement active-model state**

In `heatwhisper.h`:

- Add `const HwModel *active_model_{nullptr};`
- Add `bool model_known_{false};`
- Add `activate_model_`, `meta_for`, `active_model`, and `model_known` methods.
- Make title/unit/hint lookups use the active model's metadata.

In `heatwhisper.cpp`:

- Resolve codegen and NVS model overrides through `activate_model_`.
- If no model is pinned, activate fallback metadata and create read-only default sensors immediately during `setup()`.
- Persist/activate later announcements without rebuilding entities under an already-connected client; adoption/control reboot creates model-specific entities.
- If a different announcement arrives after entities exist, set `model_reboot_required`, disable writes, and require reboot before rebuilding entities.
- Use member `meta_for` for entity and picker views.

- [ ] **Step 4: Run tests and ESPHome config**

Run: `python3 -m pytest tests/test_runtime_catalog.py tests/test_catalog.py -v`
Run: `esphome config heatwhisper_esp32.yaml`
Expected: tests PASS; config valid.

- [ ] **Step 5: Commit**

```bash
git add components/heatwhisper/heatwhisper.h components/heatwhisper/heatwhisper.cpp tests/test_runtime_catalog.py
git commit -m "fix: resolve register metadata from active model"
```

---

### Task 3: Control grant, effective mode, and write authorization

**Files:**
- Create: `components/heatwhisper/control_grant.h`
- Create: `tests/test_control_grant.py`
- Modify: `components/heatwhisper/heatwhisper.h`
- Modify: `components/heatwhisper/heatwhisper.cpp:20-95,145-238,943-977`

**Interfaces:**
- Produces: `enum class SecurityProfile : uint8_t { FACTORY, ADOPTED }`; `enum class SecurityMode : uint8_t { FACTORY, ADOPTED, CONTROL }`; `ControlGrant { uint32_t version; uint8_t protocol; char confirmed_model[24]; uint8_t pending_reboot; }`; pure helpers `SecurityMode effective_mode(SecurityProfile profile, const ControlGrant *grant, bool model_matches, bool protocol_matches)` and `bool can_write(SecurityMode mode, bool model_known, bool bus_healthy, uint8_t rw)`.
- Component API: `SecurityProfile security_profile() const`, `SecurityMode security_mode() const`, `bool control_enabled() const`, `bool enable_control(const std::string &model, uint8_t protocol, const std::string &firmware_confirmation)`, `void invalidate_control_grant()`, `bool register_write_allowed(uint16_t addr) const`.

- [ ] **Step 1: Write failing control-grant tests**

Host C++ tests must prove:

- Factory profile always yields `FACTORY`, ignores any grant, and clears it.
- Adopted profile with missing/corrupt grant yields `ADOPTED`.
- Adopted profile with a valid model/protocol-matching grant yields `CONTROL`.
- Model or protocol mismatch yields `ADOPTED` and invalidates the grant.
- `CONTROL` rejects unknown model, stale bus, read-only metadata, and fallback addresses.
- `CONTROL` accepts a writable address only for the confirmed active model/protocol.
- Grant validation does not depend on firmware version, so adopted OTA preserves control.
- `enable_control` requires a known model and exact firmware confirmation, persists a grant with `pending_reboot = 1`, and permits no write until the next boot clears the flag.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_control_grant.py -v`
Expected: FAIL because the grant/effective-mode helpers do not exist.

- [ ] **Step 3: Implement grant validation and gate writes**

1. Add `control_grant.h` with profile/mode enums, `ControlGrant`, validation, and `can_write`.
2. Add NVS load/save for the grant only; do not persist `ADOPTED` or `CONTROL` mode.
3. Add `set_security_profile(SecurityProfile)`; Task 4 supplies the codegen profile.
4. Compute effective mode from profile + grant + active model/protocol on every check.
5. Gate `queue_write()` before `WriteQueue::enqueue`.
6. Gate `/heatwhisper/registers/save` to adopted/control and validate every address against active-model metadata.
7. Reject factory picker mutation, unknown-model mutation, and writes while bus health is false.
8. Clear the grant on factory boot, model/protocol change, or corrupt state.

- [ ] **Step 4: Run tests**

Run: `python3 -m pytest tests/test_control_grant.py tests/test_safety.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add components/heatwhisper/control_grant.h components/heatwhisper/heatwhisper.h components/heatwhisper/heatwhisper.cpp tests/test_control_grant.py
git commit -m "fix: persist control grant and enforce write authorization"
```

---

### Task 4: P0-3 factory/adopted profiles, USB adoption, and OTA boundaries

**Files:**
- Modify: `components/heatwhisper/__init__.py:32-75`
- Modify: `packages/base.yaml`
- Modify: `packages/ota_update.yaml`
- Create: `packages/security_factory.yaml`
- Create: `packages/security_adopted.yaml`
- Modify: `heatwhisper_esp32.yaml`, `heatwhisper_esp32_s3_rs485.yaml`, `heatwhisper_pico_w.yaml`
- Create: `tests/test_security_config.py`
- Create: `docs/nibe-security-migration.md`

**Interfaces:**
- Consumes: `SecurityProfile`, `SecurityMode`, and `ControlGrant` from Task 3.
- Produces: `heatwhisper.security_profile` config key (`factory` default, `adopted` allowed); factory config with no network upload OTA or AP; adopted config with encrypted API/native OTA, digest web auth, and no public update path.

- [ ] **Step 1: Write failing config-contract tests**

Tests must resolve generated YAML and assert:

- Factory ESP32/S3 has plaintext read-only API, no `ota.platform: esphome`, `web_server.ota: false`, public `http_request` update only, no `captive_portal`, no `wifi.ap`, and no destructive entity buttons.
- Adopted has a non-placeholder unique `api.encryption` key, native OTA `encryption:` inheriting it, digest `web_server.auth`, no `http_request` update, regular web OTA disabled, no AP/captive portal, and `security_profile: adopted`.
- Pico W has no network OTA platform, no public HTTP update, no captive portal, and manual UF2 only.
- Existing board YAMLs include the factory profile by default.
- Invalid fixtures are rejected: adopted without API/OTA/web protections; factory with native OTA, explicit regular web OTA, or captive portal.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_security_config.py -v`
Expected: FAIL because open native/web/captive OTA and AP support are still present.

- [ ] **Step 3: Split common, factory, and adopted configuration**

1. Move security-sensitive blocks out of `packages/base.yaml`.
2. Create `packages/security_factory.yaml` with plaintext read-only API, diagnostics-only web UI, USB Improv, no AP/captive portal, no native/web upload OTA, and factory-only public HTTP updates on ESP32/S3.
3. Create `packages/security_adopted.yaml` requiring secrets for the API key and digest web password, encrypted native OTA, no public HTTP update, and no AP/captive portal.
4. Keep `packages/ota_update.yaml` factory-only.
5. Add `security_profile` to the component schema and call `set_security_profile`.
6. Do not add a provisioning timeout; it is not an adoption deadline.
7. On factory boot, clear any control grant. On adopted boot, preserve a valid matching grant.

- [ ] **Step 4: Add authenticated control-enable action**

Implement `POST /heatwhisper/control/enable`:

- Requires adopted digest web authentication.
- Requires a known active NIBE model and exact firmware confirmation.
- Persists `ControlGrant { version, protocol, confirmed_model, pending_reboot = 1 }`.
- Returns `saved,reboot`; no write is permitted until reboot creates control-mode entities.
- Model/protocol change invalidates the grant.

- [ ] **Step 5: Document USB adoption, migration, and recovery**

Create `docs/nibe-security-migration.md` covering:

- browser-flashed factory + USB Improv;
- ESPHome Device Builder/dashboard generation of unique secrets;
- serial USB adoption command and why ESP Web Tools must not be used for adoption;
- Home Assistant removal/re-add with the new encryption key;
- control grant enablement and reboot;
- existing beta OTA upgrade on a trusted LAN, preserving Wi-Fi/selections and booting read-only;
- recovery matrix for lost web password, lost API key, suspected compromise, lost Wi-Fi, and Pico UF2;
- accepted limitation that any LAN client can trigger the factory public update/reboot;
- adopted devices have no public-manifest update path.

- [ ] **Step 6: Run tests and config validation**

Run: `python3 -m pytest tests/test_security_config.py tests/test_control_grant.py -v`
Run `esphome config` for all three boards.
Expected: PASS and valid configs.

- [ ] **Step 7: Commit**

```bash
git add components/heatwhisper/__init__.py packages heatwhisper_esp32.yaml heatwhisper_esp32_s3_rs485.yaml heatwhisper_pico_w.yaml tests/test_security_config.py docs/nibe-security-migration.md
git commit -m "security: add USB-only factory and adopted profiles"
```

---

### Task 5: Alarm-reset policy

**Files:**
- Modify: `components/heatwhisper/heatwhisper.cpp:239-248,793-796`
- Modify: `packages/base.yaml` and security profile packages
- Test: `tests/test_control_grant.py`, `tests/test_final_fixes.py`

**Interfaces:**
- Produces: `bool HeatWhisperComponent::request_alarm_reset()`; true only in `CONTROL` + NIBE mode.

- [ ] **Step 1: Write failing tests**

Assert:

- `setup()` contains no `queue_write(45171, ...)`.
- Web reset endpoint calls `request_alarm_reset()`.
- `request_alarm_reset()` returns false in factory/adopted and in Modbus mode.
- The HA reset button is created only after control mode is active.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_control_grant.py tests/test_final_fixes.py -v`
Expected: FAIL on startup reset and ungated endpoints.

- [ ] **Step 3: Implement gated manual reset**

Remove startup reset. Add `request_alarm_reset()` with the policy check. Register the HA button only when control mode is active at setup; keep the web endpoint gated for recovery.

- [ ] **Step 4: Run tests**

Run: `python3 -m pytest tests/test_control_grant.py tests/test_final_fixes.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add components/heatwhisper/heatwhisper.cpp packages tests/test_control_grant.py tests/test_final_fixes.py
git commit -m "fix: remove automatic alarm reset and gate manual reset"
```

---

### Task 6: Bus health and stale-data failure

**Files:**
- Create: `components/heatwhisper/bus_health.h`
- Create: `tests/test_bus_health.py`
- Modify: `components/heatwhisper/heatwhisper.h`
- Modify: `components/heatwhisper/heatwhisper.cpp`
- Modify: `packages/base.yaml`

**Interfaces:**
- Produces: `BusHealth::record_success(uint32_t now_ms)`, `bool healthy(uint32_t now_ms, uint32_t timeout_ms) const`, `uint32_t age_ms(uint32_t now_ms) const`.
- Component API: `bool bus_healthy() const`, `uint32_t bus_age_ms() const`.
- Constants: `kNibeStaleMs = 120000`, `kModbusStaleMs = 30000`.

- [ ] **Step 1: Write failing host tests**

Assert:

- fresh success is healthy;
- age below timeout is healthy;
- age equal to/above timeout is stale;
- rollover-safe `now_ms - last_success_ms` behavior;
- NIBE and Modbus use their specified timeouts.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_bus_health.py -v`
Expected: FAIL because the helper is missing.

- [ ] **Step 3: Implement freshness tracking**

1. Add `bus_health.h`.
2. Record successful decoded NIBE frames and valid Modbus responses.
3. Add read-only HA diagnostics: `binary_sensor.heatwhisper_bus_healthy` and `sensor.heatwhisper_bus_age_seconds`, updated every 30 seconds.
4. On fresh-to-stale transition, publish `NAN`/unknown for dynamic register sensors and log once.
5. Remove heartbeat behavior that presents stale values as current.
6. Make `can_write` consume `bus_healthy()` from Task 3.

- [ ] **Step 4: Run tests and config**

Run: `python3 -m pytest tests/test_bus_health.py tests/test_control_grant.py -v`
Run: `esphome config heatwhisper_esp32.yaml`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add components/heatwhisper/bus_health.h components/heatwhisper/heatwhisper.h components/heatwhisper/heatwhisper.cpp packages/base.yaml tests/test_bus_health.py
git commit -m "fix: expose bus health and reject stale writes"
```

---

### Task 7: Truthful write status and readback

**Files:**
- Create: `components/heatwhisper/write_status.h`
- Create: `tests/test_write_status.py`
- Modify: `components/heatwhisper/heatwhisper.h`
- Modify: `components/heatwhisper/heatwhisper.cpp:391-503,568-645`
- Modify: `packages/base.yaml`

**Interfaces:**
- Produces: `enum class WriteStatus : uint8_t { NONE, PENDING, SENT, ACCEPTED, CONFIRMED, FAILED }`; `WriteStatusTracker` with `begin(addr)`, `sent()`, `accepted()`, `confirmed(addr)`, `failed()`, `status()`, `addr()`.
- Component API: `const char *write_status_text() const`, `uint16_t last_write_addr() const`.

- [ ] **Step 1: Write failing state-machine tests**

Assert:

- queue → `PENDING`;
- NIBE TX → `SENT`;
- Modbus ACK → `ACCEPTED`;
- matching pump readback → `CONFIRMED`;
- timeout/exception → `FAILED`;
- readback for another register does not confirm the pending write;
- controls do not publish optimistic state before readback.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_write_status.py -v`
Expected: FAIL because the tracker is missing.

- [ ] **Step 3: Implement status tracking**

1. Add `write_status.h` and host tests.
2. Add `text_sensor.heatwhisper_last_write_status` and `sensor.heatwhisper_last_write_register`.
3. Update status on enqueue, NIBE TX, Modbus ACK, matching readback, and failure.
4. Remove immediate `publish_state(...)` from number/select/switch control handlers; only readback updates confirmed entity state.
5. Preserve write-queue dedupe/coalescing behavior.

- [ ] **Step 4: Run tests**

Run: `python3 -m pytest tests/test_write_status.py tests/test_write_queue.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add components/heatwhisper/write_status.h components/heatwhisper/heatwhisper.h components/heatwhisper/heatwhisper.cpp packages/base.yaml tests/test_write_status.py
git commit -m "fix: report write lifecycle without optimistic entity state"
```

---

### Task 8: Model-aware conservative defaults and full P0 verification

**Files:**
- Modify: `components/heatwhisper/registers.py:4-6`
- Modify: `components/heatwhisper/heatwhisper.cpp:96-110,145-238`
- Modify: `components/heatwhisper/catalog.h` (generated)
- Test: `tests/test_subscription.py`, `tests/test_runtime_catalog.py`, `tests/test_control_grant.py`

**Interfaces:**
- Consumes: active model/fallback metadata and security mode from Tasks 2–4.
- Produces: default entity creation filtered by active model; all defaults read-only in factory/adopted; `43005` read-only unless explicitly opted in later.

- [ ] **Step 1: Write failing default tests**

Assert:

- F1345 does not create `40008` when absent from its map.
- F370/F470 do not create `43005` when absent.
- Unknown model creates only fallback sensors.
- Factory/adopted mode creates no default number/select/switch controls.
- `43005` is a sensor by default even in control mode.
- Existing saved selections survive but are filtered through active-model authorization on load.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_subscription.py tests/test_runtime_catalog.py tests/test_control_grant.py -v`
Expected: FAIL on unfiltered/writable defaults.

- [ ] **Step 3: Implement filtered defaults**

1. Generate fallback metadata from the default sensor subset only.
2. In `create_entities`, skip default addresses absent from the active model.
3. Force default controls to sensors unless security mode is `CONTROL` and the saved selection explicitly enables them.
4. Force `43005` read-only by default.
5. Validate loaded selections against active-model metadata; invalid entries are skipped and logged.

- [ ] **Step 4: Run full verification**

Run:

```bash
python3 -m pytest tests/ -v
esphome config heatwhisper_esp32.yaml
esphome config heatwhisper_esp32_s3_rs485.yaml
esphome config heatwhisper_pico_w.yaml
esphome compile heatwhisper_esp32.yaml
rm -rf .esphome/build/heat-whisper
esphome compile heatwhisper_esp32_s3_rs485.yaml
rm -rf .esphome/build/heat-whisper
esphome compile heatwhisper_pico_w.yaml
```

Expected: all tests PASS; all configs valid; all three boards compile.

- [ ] **Step 5: Update migration/release documentation**

Update `README.md` and `docs/nibe-security-migration.md` with the new factory/adopted/control flow, removed automatic alarm reset, stale-state behavior, and public-update limitations for adopted devices.

- [ ] **Step 6: Commit**

```bash
git add components/heatwhisper/registers.py components/heatwhisper/heatwhisper.cpp components/heatwhisper/catalog.h tests README.md docs/nibe-security-migration.md
git commit -m "feat: ship conservative model-aware defaults and P0 hardening"
```

---

## P0 completion checklist

- [ ] No global register metadata merge remains.
- [ ] Unknown model is read-only.
- [ ] Factory cannot write, restart, reset alarms, accept network firmware upload, or expose AP/captive portal.
- [ ] Adopted uses encrypted API/OTA, digest web authentication, USB adoption, and no public update path.
- [ ] Control enablement is explicit, model/protocol-bound, persisted as a grant, and requires reboot.
- [ ] Startup alarm reset is gone.
- [ ] Stale bus state blocks writes and is visible in HA.
- [ ] Write status distinguishes sent/accepted/confirmed/failed.
- [ ] Existing beta migration is documented and fails closed.
- [ ] Full tests, all three ESPHome configs, and all three board compiles pass.
