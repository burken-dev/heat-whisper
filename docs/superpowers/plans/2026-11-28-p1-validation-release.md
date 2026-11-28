# P1 Validation & Release Readiness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the NIBE F/VVM path reproducible and trustworthy through stable-scope gating, register-map provenance, compatibility evidence, frame-replay tests, optimizer contracts, and release/community documentation.

**Architecture:** Keep P0's security and correctness boundaries intact while adding evidence around them. P0 already ships `CATALOG_MODELS` (the 15 verified NIBE F/VVM models) and `HW_STRINGS[]`; P1 adds explicit `HwModel.stable` metadata, `HW_META_POOL[]` deduplication for opt-in experimental builds, `experimental_models` gating (including Modbus-RTU transport caveats), validated maps and captured frames as CI inputs, documented optimizer configurations, and release/community governance.

**Tech Stack:** Python 3.12, pytest, C++17 host harnesses, ESPHome `2026.11.0` (pinned in `requirements.txt`), GitHub Actions, Markdown.

**Spec:** [docs/superpowers/specs/2026-11-28-p0-p1-hardening-design.md](../specs/2026-11-28-p0-p1-hardening-design.md)

## Global Constraints

- P0 security behavior is a hard dependency; do not weaken factory/adopted/control boundaries or `FINAL_VALIDATE_SCHEMA`.
- Stable scope is NIBE F/VVM only (`CATALOG_MODELS` / `NIBE_STABLE_MODELS`). Non-NIBE transports and incomplete Modbus features remain experimental and opt-in.
- Do not mark a model/firmware/board combination "verified" without dated hardware evidence.
- Synthetic fixtures must be labeled synthetic and never presented as hardware proof.
- Preserve zero-logic bridge behavior and external-optimizer compatibility.
- Public artifacts remain HTTPS GitHub Releases/Pages; MD5 remains a corruption check only.
- All existing tests, map validation, and all three ESPHome configs/compiles must pass (and fit ESP32/S3 OTA partitions and Pico W flash).

## Review Focus

- **Unsupported model or incomplete Modbus feature advertised as stable:** Task 1 pins the exact stable list, deduplicates `HW_META_POOL[]` for 28-model experimental builds, gates unstable models and `modbus_rtu` behind `experimental_models`, and handles `FC01`/`FC02`/UART/block-write caveats.
- **Map changed without provenance or validation:** Task 2 cleans up existing `Lambda_EUL.json` float bounds and whitespace-only units, rejects malformed/conflicting maps, and requires source records.
- **Synthetic replay mistaken for field evidence:** Task 3 labels fixture origin and Task 4 extracts pure firmware framing/decode helpers into `nibe.h` while keeping replay separate from hardware validation.
- **Optimizer writes wrong unit/register or read-only entity:** Task 5 pins exact entity IDs, ranges, control-mode requirements, and P0's explicit picker opt-in requirement.
- **Security migration omitted from release notes:** Task 6 requires changelog/migration entries for P0 changes and separates CI readiness from hardware release sign-off.

---

## File Structure

| File | Action | Responsibility |
|---|---|---|
| `components/heatwhisper/registers.py` | Modify | `NIBE_STABLE_MODELS`, `HwModel.stable`, and `HW_META_POOL[]` + `uint16_t` index arrays |
| `components/heatwhisper/catalog.h` | Regenerate | Per-model `stable` flag and pooled `HW_META_POOL[]` references |
| `components/heatwhisper/__init__.py` | Modify | `experimental_models` config key, model/transport gating, and codegen setter |
| `components/heatwhisper/heatwhisper.h` | Modify | `set_experimental_models(bool)` and `model_is_stable() const` APIs |
| `components/heatwhisper/heatwhisper.cpp` | Modify | Experimental picker filtering/write gate, `FC01`/`FC02` rejection, and `nibe.h` framing calls |
| `components/heatwhisper/nibe.h` | Modify | Pure host-compilable NIBE framing/resync/unescape and `0x68`/`0x6A`/`0x62` decode helpers |
| `components/heatwhisper/models/Lambda_EUL.json` | Modify | Convert float `min`/`max` strings (`-29.9`/`99.9`, `7.0`/`65.0`) to raw scaled ints |
| `components/heatwhisper/models/PROVENANCE.md` | Create | Source/revision/transformation ledger |
| `scripts/validate_register_maps.py` | Create | Deterministic map schema/conflict/bound/unit validation |
| `tests/test_register_map_validation.py` | Create | Positive/negative validator tests |
| `docs/nibe-compatibility.md` | Create | Public tested-model matrix and evidence template |
| `tests/fixtures/nibe/README.md` | Create | Fixture origin and labeling rules |
| `tests/fixtures/nibe/f750_synthetic.json` | Create | Minimal synthetic replay fixture |
| `tests/test_nibe_replay.py` | Create | Fixture-driven framing/decode/write-slot tests |
| `docs/testing/hardware-in-loop.md` | Create | Manual physical validation checklist |
| `docs/integrations/effektguard.md` | Create | Tested EffektGuard mapping and setup |
| `docs/integrations/energywizard.md` | Create | Tested EnergyWizard mapping and setup |
| `docs/integrations/emhass.md` | Create | Tested EMHASS mapping and setup |
| `tests/test_optimizer_contracts.py` | Create | Entity/register/unit/range/opt-in contract tests |
| `CHANGELOG.md` | Create | Human-readable release history |
| `CONTRIBUTING.md` | Create | Development/test/release contribution guide |
| `SECURITY.md` | Create | Security model, reporting route, supported versions |
| `.github/ISSUE_TEMPLATE/*.yml` | Create | Bug, model compatibility, and security report templates |
| `.github/PULL_REQUEST_TEMPLATE.md` | Create | Test/evidence/migration checklist |
| `.github/workflows/build.yml` | Modify | Run map validator before compile |
| `README.md` | Modify | Stable scope, security profiles, validation links, support policy |

---

### Task 1: Explicit stable NIBE scope, experimental gate, and Modbus-RTU caveats

**Files:**
- Modify: `components/heatwhisper/registers.py`
- Modify: `components/heatwhisper/catalog.h` (generated)
- Modify: `components/heatwhisper/__init__.py`
- Modify: `components/heatwhisper/heatwhisper.h`
- Modify: `components/heatwhisper/heatwhisper.cpp`
- Modify: `README.md`
- Test: `tests/test_brand_models.py`, `tests/test_catalog.py`, `tests/test_transports.py`, `tests/test_runtime_catalog.py`, `tests/test_control_grant.py`

**Interfaces:**
- Produces: `NIBE_STABLE_MODELS` Python constant (matching P0's 15 `CATALOG_MODELS`); `HwModel.stable` flag (`uint8_t`); content-addressed `HW_META_POOL[]` + per-model sorted `uint16_t` index arrays (`HW_MODEL_<MODEL>[]`) so compiling all 28 models under `experimental_models: true` fits ESP32/S3 OTA partitions and Pico W flash without reintroducing global address merges; `heatwhisper.experimental_models` boolean config default `false`; `void HeatWhisperComponent::set_experimental_models(bool)` and `bool HeatWhisperComponent::model_is_stable() const`.

- [ ] **Step 1: Write failing stable-scope and experimental-gate tests**

Assert the stable list is exactly:

`F1145, F1155, F1245, F1255, F1345, F1355, F370, F470, F730, F750, VVM225, VVM310, VVM320, VVM325, VVM500`.

Assert:

- Non-NIBE and `SMO40` models have `stable = 0`; stable models have `stable = 1`.
- Default firmware (`experimental_models: false`) compiles only `NIBE_STABLE_MODELS` and rejects `protocol: modbus_rtu` at config validation time unless `experimental_models: true`.
- With `experimental_models: true`, all 28 models compile via `HW_META_POOL[]` + per-model index arrays (`meta_for` still resolves strictly within the active model's index list, never globally).
- Picker JSON omits unstable models when `experimental_models: false` and reveals them when `experimental_models: true`.
- If an unstable NIBE model (e.g., `VVMS320` or `SMO40`) announces on `0x6D`:
  - with `experimental_models: false`, it is absent from compiled `HW_MODELS[]` and remains read-only on `HW_FALLBACK_META`;
  - with `experimental_models: true`, `model_is_stable()` returns `false` and `register_write_allowed()` rejects writes unless both `CONTROL` and `experimental_models: true` are set.
- Unsupported Modbus read function codes `FC01`/`FC02` are skipped/logged rather than silently sent as `FC03`.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_brand_models.py tests/test_catalog.py tests/test_transports.py tests/test_runtime_catalog.py tests/test_control_grant.py -v`
Expected: FAIL because `NIBE_STABLE_MODELS`, `HW_META_POOL[]`, `HwModel.stable`, `experimental_models`, and `FC01`/`FC02` guards do not exist yet.

- [ ] **Step 3: Implement stable flag, pooled catalog, experimental gate, and Modbus caveats**

1. In `components/heatwhisper/registers.py`:
   - Define `NIBE_STABLE_MODELS = CATALOG_MODELS` and emit `uint8_t stable;` in `HwModel`.
   - Deduplicate identical emitted `HwMeta` rows into `static const HwMeta HW_META_POOL[]` and emit each `HW_MODEL_<MODEL>[]` as a sorted `const uint16_t` index array into `HW_META_POOL[]` (`HwModel { const char *name; const uint16_t *meta_idx; uint16_t meta_n; uint8_t stable; }`). Update `meta_for()` in `heatwhisper.cpp` to binary-search `active_model_->meta_idx` comparing `HW_META_POOL[idx].addr`.
2. In `components/heatwhisper/__init__.py`:
   - Add `cv.Optional("experimental_models", default=False): cv.boolean` to `CONFIG_SCHEMA`.
   - Load only `NIBE_STABLE_MODELS` when `experimental_models` is `false`, or all `models/*.json` when `true`.
   - Reject `protocol: modbus_rtu` unless `experimental_models: true`.
   - Emit `cg.add(var.set_experimental_models(config["experimental_models"]))`.
   - Log a clear warning when `protocol: modbus_rtu` is enabled noting that `HW_TRANSPORTS` baud/parity are not applied dynamically and YAML `uart:` settings must match the bus.
3. In `components/heatwhisper/heatwhisper.h` and `heatwhisper.cpp`:
   - Add `set_experimental_models(bool)` and `model_is_stable() const`.
   - Gate `can_write` / `register_write_allowed` on `(model_is_stable() || experimental_models_)`.
   - Filter `list_json_()` `models` and `modbus_models` by `HW_MODELS[m].stable || parent_->experimental_models()`, and disallow `handle_mode_save_` to switch into `modbus` or an unstable model unless `experimental_models_` is enabled.
   - In `poll_one_()`, do not coerce `reg->fc == 1 || reg->fc == 2` into `FC03`; log once/skip unsupported coil/discrete-input reads cleanly and document that single-register `FC16` cannot perform multi-register block writes (e.g., Lambda `3006-3009`).
4. Update `README.md` support language to "NIBE F/VVM stable; Modbus-RTU and other brands/models experimental (`experimental_models: true`)" and document the `FC01`/`FC02`, static YAML `uart:`, and single-register `FC16` limitations.

- [ ] **Step 4: Regenerate, verify tests, and compile with `experimental_models: true`**

Run:
```bash
esphome config heatwhisper_esp32.yaml
python3 -m pytest tests/test_brand_models.py tests/test_catalog.py tests/test_transports.py tests/test_runtime_catalog.py tests/test_control_grant.py -v
```
Also verify a temporary `experimental_models: true` ESP32/Pico config compiles within flash limits.
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add components/heatwhisper/registers.py components/heatwhisper/catalog.h components/heatwhisper/__init__.py components/heatwhisper/heatwhisper.h components/heatwhisper/heatwhisper.cpp tests/ README.md
git commit -m "feat: gate stable support to verified NIBE models"
```

---

### Task 2: Register-map provenance and deterministic validation

**Files:**
- Modify: `components/heatwhisper/models/Lambda_EUL.json` (and any map with whitespace-only unit strings)
- Create: `scripts/validate_register_maps.py`
- Create: `components/heatwhisper/models/PROVENANCE.md`
- Create: `tests/test_register_map_validation.py`
- Modify: `.github/workflows/build.yml`

**Interfaces:**
- Produces: CLI `python3 scripts/validate_register_maps.py [models_dir]` returning `0` on valid maps and `1` with `<file>: register <addr>: <reason>` errors on invalid maps.

- [ ] **Step 1: Write failing validator tests**

Create temporary map directories and assert rejection of:

- missing `register`, `factor`, `size`, or `mode`;
- duplicate same-model addresses with conflicting metadata;
- invalid `size`, `mode`, `mb_fc`, or `word_order` values;
- non-integer `factor`, `min`, or `max` (note: float strings like `"-29.9"` must be rejected, not silently coerced to `0`);
- `min` greater than `max` (when either bound is nonzero);
- mojibake (`\ufffd`, `º`), whitespace-only non-empty units (like `" "`), or unknown units not in the documented unit allowlist;
- valid synthetic map accepted with exit `0`.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_register_map_validation.py -v`
Expected: FAIL because the validator is missing.

- [ ] **Step 3: Fix shipped map quirks, implement validator, and add provenance ledger**

1. Clean up existing shipped JSON map quirks so strict validation passes cleanly:
   - In `components/heatwhisper/models/Lambda_EUL.json`, convert `min`/`max` on register `5004` (`"-29.9"`/`"99.9"` -> `"-299"`/`"999"`) and register `5005` (`"7.0"`/`"65.0"` -> `"70"`/`"650"`) to raw scaled integers matching `factor: 10`.
   - Normalize any whitespace-only `unit` entries (e.g. `" "`) to `""` in the vendored JSON maps where present.
2. Implement `scripts/validate_register_maps.py`:
   - Deterministic JSON loading and per-model validation.
   - Reuse `registers.py` constants (`SIZE_CODES`, `_FC_ALLOWED`, `_WO_CODES`, `canon_unit`, `DEVICE_CLASS_FOR_UNIT`) plus an explicit documented allowlist of non-HA units present in the verified maps (e.g., `""`, `"%"`, `"1"`, `"1/min"`, `"GM"`, `"Min"`, `"Months"`, `"bar(g)"`, `"dagar"`, `"days"`, `"hour"`, `"hrs"`, `"l/h"`, `"l/m"`, `"l/min"`, `"m3/h"`, `"mins"`, `"n/a"`, `"rpm"`, `"sec"`, `"seconds"`, `"secs"`, `"step"`), while rejecting `\ufffd`, `º`, and leading/trailing whitespace.
   - Print errors as `<file>: register <addr>: <reason>`.
3. Add `components/heatwhisper/models/PROVENANCE.md` with one row per map: source project/document, revision/date, transformations, known caveats, maintainer.
4. Add a `python3 scripts/validate_register_maps.py` step in `.github/workflows/build.yml` before compilation.

- [ ] **Step 4: Run validator and tests**

Run: `python3 scripts/validate_register_maps.py && python3 -m pytest tests/test_register_map_validation.py -v`
Expected: current maps validate with exit 0; tests PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/validate_register_maps.py components/heatwhisper/models/ tests/test_register_map_validation.py .github/workflows/build.yml
git commit -m "test: validate register maps and record provenance"
```

---

### Task 3: Compatibility matrix and fixture evidence format

**Files:**
- Create: `docs/nibe-compatibility.md`
- Create: `tests/fixtures/nibe/README.md`
- Create: `tests/fixtures/nibe/f750_synthetic.json`
- Create: `tests/test_nibe_replay.py`

**Interfaces:**
- Produces: compatibility row schema and fixture schema consumed by Task 4.

- [ ] **Step 1: Write failing fixture-schema tests**

Assert every fixture under `tests/fixtures/nibe/*.json` contains:

- `origin` (`"synthetic"` or `"hardware"`);
- `model`, `board`, `pump_firmware`, `heatwhisper_version`;
- `frames` with `direction`, `raw` hex, and `expected` outcome;
- hardware fixtures include `capture_date` and `tester`;
- synthetic fixtures include `"synthetic": true`.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_nibe_replay.py -v`
Expected: FAIL because no fixture loader/schema exists.

- [ ] **Step 3: Create matrix and fixture format**

1. Add `docs/nibe-compatibility.md` with columns: model/controller, pump firmware, board, HeatWhisper version, read status, write status, evidence, tester/date.
2. Add F750 and F1255 rows as `pending` until real evidence exists; do not mark them verified.
3. Add `tests/fixtures/nibe/README.md` and one clearly synthetic F750 fixture (`tests/fixtures/nibe/f750_synthetic.json`) using existing known framing vectors.
4. Add a hardware capture checklist for maintainers/testers.

- [ ] **Step 4: Run schema tests**

Run: `python3 -m pytest tests/test_nibe_replay.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add docs/nibe-compatibility.md tests/fixtures/nibe tests/test_nibe_replay.py
git commit -m "docs: add compatibility matrix and replay fixture format"
```

---

### Task 4: Pure NIBE frame helpers, replay tests, and hardware-in-loop validation

**Files:**
- Modify: `components/heatwhisper/nibe.h`
- Modify: `components/heatwhisper/heatwhisper.cpp`
- Modify: `tests/test_nibe_replay.py`
- Modify: `tests/test_nibe.py`
- Create: `docs/testing/hardware-in-loop.md`

**Interfaces:**
- Consumes: fixture schema from Task 3 and pure host-compilable helpers in `nibe.h` / `safety.h`.
- Produces: extracted pure NIBE framing/resync/unescape and `0x68`/`0x6A`/`0x62` register decode helpers in `nibe.h` called by `heatwhisper.cpp`, plus CI replay coverage for announcement parsing, read decode, write-slot response, checksum failure, truncated frame, and stale/restart behavior.

- [ ] **Step 1: Write failing replay tests**

For each fixture frame, assert through a host-compiled C++ harness calling `nibe.h` directly:

- announcement selects the expected model;
- valid `0x68`/`0x6A`/`0x62` data frame (including `0x5C 0x5C` escaping and fused leading `0x06`) decodes expected register/value;
- write token (`0x6B`) emits the queued `0xC0 0x6B` frame when authorized;
- bad checksum is **silently rejected without transmitting** (no unsolicited `0x15` NACK on the bus, preserving `test_no_unsolicited_nack_in_loop`);
- truncated frame is buffered/ignored without decoding or transmitting;
- replay never transmits outside a poll (`0x69`) or write (`0x6B`) slot or `0xEE`/frame ACK.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_nibe_replay.py -v`
Expected: FAIL on missing pure framing/decode helpers in `nibe.h` and replay driver.

- [ ] **Step 3: Extract pure framing/decode helpers into `nibe.h` and implement replay harness**

1. Extract pure NIBE framing/resync (`0x06 0x5C` fused ACK skip, `0x5C 0x00` sync, `len > 128` drop, CRC check including `0xC5`/`0x5C` quirk, `0x5C 0x5C` unescape) and `0x68`/`0x6A`/`0x62` register entry decode helpers out of `heatwhisper.cpp` into `components/heatwhisper/nibe.h`.
2. Call those `nibe::` helpers from `HeatWhisperComponent::loop()` and `HeatWhisperComponent::on_frame_()` in `heatwhisper.cpp` so firmware and host tests execute identical framing/decode logic.
3. Add a host C++ replay driver in `tests/test_nibe_replay.py` that feeds fixture frames into those `nibe::` helpers + `HeatWhisperComponent` and verifies emitted bytes/outcomes.

- [ ] **Step 4: Add hardware-in-loop checklist**

Create `docs/testing/hardware-in-loop.md` covering:

1. power-off wiring verification;
2. first boot and model announcement;
3. read-only sensor comparison against pump display;
4. USB/HA pairing, `Unlock Register Picker`, and `CONTROL` enablement;
5. explicit picker writable opt-in, one bounded write, `accepted`/`confirmed` readback;
6. network/bus loss and stale `Unavailable` + identical-value recovery behavior;
7. device restart and Alarm 251 observation;
8. recovery to native NIBE control (including USB erase/reflash);
9. evidence capture for the compatibility matrix.

- [ ] **Step 5: Run full host tests**

Run: `python3 -m pytest tests/ -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add components/heatwhisper/nibe.h components/heatwhisper/heatwhisper.cpp tests/test_nibe_replay.py tests/test_nibe.py docs/testing/hardware-in-loop.md
git commit -m "test: extract NIBE framing helpers and add replay/HIL validation"
```

---

### Task 5: Optimizer interoperability contracts and guides

**Files:**
- Create: `docs/integrations/effektguard.md`
- Create: `docs/integrations/energywizard.md`
- Create: `docs/integrations/emhass.md`
- Create: `tests/test_optimizer_contracts.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: P0 factory names/defaults (`HW_FACTORY_NAMES`, `DEFAULT_ENABLED`, `DEFAULT_SENSORS`) and P0 `UNCLAIMED` / `CLAIMED` / `CONTROL` behavior (where all defaults remain sensors until `CONTROL` is enabled **and** a saved selection explicitly opts rows into writable controls).
- Produces: pinned entity contract for EffektGuard first, then EnergyWizard/EMHASS.

- [ ] **Step 1: Write failing optimizer contract tests**

Assert EffektGuard's required HeatWhisper mapping (and cross-check against `catalog.h` / `heatwhisper.cpp`):

- offset: `number.heatwhisper_heat_offset_s1` (`47011`, range `-10..10`, step `1`, requires `CONTROL` + explicit picker writable selection);
- outdoor: `sensor.heatwhisper_bt1_outdoor`;
- supply: `sensor.heatwhisper_supply_temp_s1`;
- return: `sensor.heatwhisper_return_temp`;
- room: `sensor.heatwhisper_room_temp_s1`;
- degree minutes: `sensor.heatwhisper_degree_minutes` (`43005`, read-only sensor by default even in `CONTROL` unless explicitly opted in via picker);
- hot-water boost: `select.heatwhisper_temporary_lux` (`48132`, requires `CONTROL` + explicit picker writable selection);
- writable entities (`number.*`, `select.*`, `switch.heatwhisper_allow_*`, `switch.heatwhisper_hot_water_production`) do not exist in `UNCLAIMED` or `CLAIMED` mode, and do not exist in `CONTROL` mode until explicitly saved in the picker.

Add equivalent required-entity assertions for EnergyWizard and EMHASS documentation.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_optimizer_contracts.py -v`
Expected: FAIL because no contract/guides exist.

- [ ] **Step 3: Implement guides and contracts**

1. Document exact setup order: browser-flash universal image → USB Improv → mount in pump (auto-reboots once on model discovery) → add in HA (automatic Noise API key provisioning) → turn ON **Unlock Register Picker** in HA → enable `CONTROL` in picker UI + Restart → save explicit writable entities in picker + Restart → configure optimizer.
2. Document entity IDs, units, ranges, and required control-mode + picker selections.
3. Add warnings about NIBE Smart Control conflicts, stale `Unavailable` handling, and EEPROM-friendly write intervals.
4. Add a dated manual-verification table; leave status `pending` until physically tested.
5. Link guides from `README.md` without claiming unverified compatibility.

- [ ] **Step 4: Run tests**

Run: `python3 -m pytest tests/test_optimizer_contracts.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add docs/integrations tests/test_optimizer_contracts.py README.md
git commit -m "docs: pin optimizer entity contracts and setup guides"
```

---

### Task 6: Release, contribution, and security readiness

**Files:**
- Create: `CHANGELOG.md`
- Create: `CONTRIBUTING.md`
- Create: `SECURITY.md`
- Create: `.github/ISSUE_TEMPLATE/bug_report.yml`
- Create: `.github/ISSUE_TEMPLATE/model_compatibility.yml`
- Create: `.github/ISSUE_TEMPLATE/security_report.yml`
- Create: `.github/PULL_REQUEST_TEMPLATE.md`
- Modify: `README.md`
- Create: `tests/test_release_docs.py`

**Interfaces:**
- Produces: repository documentation contracts and release checklist.

- [ ] **Step 1: Write failing documentation tests**

Assert:

- `CHANGELOG.md` has an Unreleased section containing P0 security migration notes;
- `SECURITY.md` states supported versions, local threat model, no WAN exposure, reporting route, USB/HA pairing & recovery, and OTA trust boundary;
- `CONTRIBUTING.md` lists `pytest`, `validate_register_maps.py`, `esphome config`, `esphome compile` commands and hardware evidence requirements;
- issue templates request model, pump firmware, board, HeatWhisper version, security mode, and redacted diagnostics;
- PR template requires P0/P1 evidence and migration notes.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_release_docs.py -v`
Expected: FAIL because files are missing.

- [ ] **Step 3: Create documentation and templates**

Write concise, practical documents. Include a release trust checklist covering 2FA, protected tags, reviewed workflow changes, stable/beta channels, and no untrusted artifact publishing.

- [ ] **Step 4: Update README support policy**

Add:

- stable NIBE scope vs experimental opt-in;
- `UNCLAIMED` / `CLAIMED` / `CONTROL` summary, HA-gated `Unlock Register Picker`, and USB recovery;
- link to `docs/nibe-security-migration.md`;
- link to `docs/nibe-compatibility.md`;
- support expectations and security reporting route (`SECURITY.md`);
- explicit "not for internet exposure" statement and accepted universal HTTPS update trust boundary.

- [ ] **Step 5: Run full verification**

Run:

```bash
python3 -m pytest tests/ -v
python3 scripts/validate_register_maps.py
esphome config heatwhisper_esp32.yaml
esphome config heatwhisper_esp32_s3_rs485.yaml
esphome config heatwhisper_pico_w.yaml
rm -rf .esphome/build/heat-whisper && esphome compile heatwhisper_esp32.yaml
rm -rf .esphome/build/heat-whisper && esphome compile heatwhisper_esp32_s3_rs485.yaml
rm -rf .esphome/build/heat-whisper && esphome compile heatwhisper_pico_w.yaml
```

Expected: all tests PASS; map validation exits 0; all three ESPHome configs and board compiles PASS.

- [ ] **Step 6: Commit**

```bash
git add CHANGELOG.md CONTRIBUTING.md SECURITY.md .github README.md tests/test_release_docs.py
git commit -m "docs: add release, contribution, and security readiness"
```

---

## P1 completion checklist

### Part A: Code, CI & Documentation PR Readiness (Automatable)

- [ ] Stable NIBE support list (`NIBE_STABLE_MODELS`) is explicit and enforced in UI/code.
- [ ] Non-NIBE models and incomplete Modbus-RTU transport features require `experimental_models: true`; `FC01`/`FC02` and UART/block-write caveats are handled and documented.
- [ ] Experimental 28-model builds use `HW_META_POOL[]` deduplication and fit ESP32/S3/Pico W flash.
- [ ] Register maps validate deterministically in CI (no float `min`/`max` or whitespace unit regressions) and have `PROVENANCE.md`.
- [ ] Pure NIBE framing/decode helpers live in `nibe.h` and replay tests cover normal, escaped, fused, truncated, and bad-checksum (silent reject) frames.
- [ ] Compatibility matrix, HIL checklist, and optimizer guides exist and honestly separate `pending` / `synthetic` from `hardware` evidence.
- [ ] `CHANGELOG.md`, `CONTRIBUTING.md`, `SECURITY.md`, issue templates, and PR template exist and match actual P0 behavior.
- [ ] Full `pytest`, `validate_register_maps.py`, all three `esphome config`, and all three `esphome compile` checks pass.

### Part B: Hardware & Release Sign-off Gates (Manual Field Verification Required Before Tagging Stable)

- [ ] At least two NIBE pump/controller/firmware combinations have dated hardware-in-loop validation records in `docs/nibe-compatibility.md`.
- [ ] EffektGuard has a dated hardware-tested configuration record in `docs/integrations/effektguard.md`.
