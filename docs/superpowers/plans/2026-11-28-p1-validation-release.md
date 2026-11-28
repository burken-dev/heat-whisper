# P1 Validation & Release Readiness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the NIBE F/VVM path reproducible and trustworthy through stable-scope gating, register-map provenance, compatibility evidence, frame-replay tests, optimizer contracts, and release/community documentation.

**Architecture:** Keep P0's security and correctness boundaries intact while adding evidence around them. Stable claims are generated from an explicit NIBE model list; maps and captured frames become validated CI inputs; optimizer integrations are documented as tested configurations rather than marketing claims; release/security documentation becomes part of the repository contract.

**Tech Stack:** Python 3.12, pytest, C++17 host harnesses, ESPHome 2026.9.x, GitHub Actions, Markdown.

**Spec:** [docs/superpowers/specs/2026-11-28-p0-p1-hardening-design.md](../specs/2026-11-28-p0-p1-hardening-design.md)

## Global Constraints

- P0 security behavior is a hard dependency; do not weaken factory/adopted/control boundaries.
- Stable scope is NIBE F/VVM only. Non-NIBE transports remain experimental and opt-in.
- Do not mark a model/firmware/board combination “verified” without dated evidence.
- Synthetic fixtures must be labeled synthetic and never presented as hardware proof.
- Preserve zero-logic bridge behavior and external-optimizer compatibility.
- Public artifacts remain HTTPS GitHub Releases/Pages; MD5 remains a corruption check only.
- All existing tests, map validation, and all three ESPHome configs must pass.

## Review Focus

- **Unsupported model advertised as stable:** Task 1 pins the exact stable list and experimental gate.
- **Map changed without provenance or validation:** Task 2 rejects malformed/conflicting maps and requires source records.
- **Synthetic replay mistaken for field evidence:** Task 3 labels fixture origin and Task 4 separates replay from hardware validation.
- **Optimizer writes wrong unit/register or read-only entity:** Task 5 pins exact entity IDs, ranges, and control-mode requirements.
- **Security migration omitted from release notes:** Task 6 requires changelog/migration entries for P0 changes.

---

## File Structure

| File | Action | Responsibility |
|---|---|---|
| `components/heatwhisper/registers.py` | Modify | Explicit stable NIBE model list and generated stability flag |
| `components/heatwhisper/catalog.h` | Regenerate | Per-model stable flag |
| `components/heatwhisper/__init__.py` | Modify | `experimental_models` config key |
| `components/heatwhisper/heatwhisper.cpp` | Modify | Picker filtering and experimental write gate |
| `scripts/validate_register_maps.py` | Create | Deterministic map schema/conflict/unit validation |
| `components/heatwhisper/models/PROVENANCE.md` | Create | Source/revision/transformation ledger |
| `tests/test_register_map_validation.py` | Create | Positive/negative validator tests |
| `docs/nibe-compatibility.md` | Create | Public tested-model matrix and evidence template |
| `tests/fixtures/nibe/README.md` | Create | Fixture origin and labeling rules |
| `tests/fixtures/nibe/f750_synthetic.json` | Create | Minimal synthetic replay fixture |
| `tests/test_nibe_replay.py` | Create | Fixture-driven framing/decode/write-slot tests |
| `docs/testing/hardware-in-loop.md` | Create | Manual physical validation checklist |
| `docs/integrations/effektguard.md` | Create | Tested EffektGuard mapping and setup |
| `docs/integrations/energywizard.md` | Create | Tested EnergyWizard mapping and setup |
| `docs/integrations/emhass.md` | Create | Tested EMHASS mapping and setup |
| `tests/test_optimizer_contracts.py` | Create | Entity/register/unit/range contract tests |
| `CHANGELOG.md` | Create | Human-readable release history |
| `CONTRIBUTING.md` | Create | Development/test/release contribution guide |
| `SECURITY.md` | Create | Security model, reporting route, supported versions |
| `.github/ISSUE_TEMPLATE/*.yml` | Create | Bug, model compatibility, and security report templates |
| `.github/PULL_REQUEST_TEMPLATE.md` | Create | Test/evidence/migration checklist |
| `.github/workflows/build.yml` | Modify | Run map validator and documentation contracts |
| `README.md` | Modify | Stable scope, security profiles, validation links, support policy |

---

### Task 1: Explicit stable NIBE scope and experimental gate

**Files:**
- Modify: `components/heatwhisper/registers.py`
- Modify: `components/heatwhisper/catalog.h` (generated)
- Modify: `components/heatwhisper/__init__.py`
- Modify: `components/heatwhisper/heatwhisper.cpp`
- Test: `tests/test_brand_models.py`, `tests/test_transports.py`

**Interfaces:**
- Produces: `NIBE_STABLE_MODELS` Python constant; `HwModel.stable` flag; `heatwhisper.experimental_models` boolean config default `false`; `bool HeatWhisperComponent::model_is_stable() const`.

- [ ] **Step 1: Write failing stable-scope tests**

Assert the stable list is exactly:

`F1145, F1155, F1245, F1255, F1345, F1355, F370, F470, F730, F750, VVM225, VVM310, VVM320, VVM325, VVM500`.

Assert:

- non-NIBE and SMO40 models have `stable = 0`;
- picker JSON omits unstable models by default;
- `experimental_models: true` reveals them;
- unstable models cannot write even in control mode unless experimental mode is explicitly enabled.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_brand_models.py tests/test_transports.py -v`
Expected: FAIL because all compiled models are currently presented together.

- [ ] **Step 3: Implement stable flag and gate**

1. Add the stable model constant and emit `stable` in `HwModel`.
2. Add `experimental_models` to the component schema.
3. Filter `list_json_()` model choices by `stable || experimental_models`.
4. Require both `CONTROL` and experimental opt-in for unstable-model writes.
5. Update README support language to “NIBE F/VVM stable; other transports experimental.”

- [ ] **Step 4: Regenerate and verify**

Run: `esphome config heatwhisper_esp32.yaml`
Run: `python3 -m pytest tests/test_brand_models.py tests/test_transports.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add components/heatwhisper/registers.py components/heatwhisper/catalog.h components/heatwhisper/__init__.py components/heatwhisper/heatwhisper.cpp tests/test_brand_models.py tests/test_transports.py README.md
git commit -m "feat: gate stable support to verified NIBE models"
```

---

### Task 2: Register-map provenance and deterministic validation

**Files:**
- Create: `scripts/validate_register_maps.py`
- Create: `components/heatwhisper/models/PROVENANCE.md`
- Create: `tests/test_register_map_validation.py`
- Modify: `.github/workflows/build.yml`

**Interfaces:**
- Produces: CLI `python3 scripts/validate_register_maps.py [models_dir]` returning 0 on valid maps and 1 with path/register-specific errors on invalid maps.

- [ ] **Step 1: Write failing validator tests**

Create temporary map directories and assert rejection of:

- missing `register`, `factor`, `size`, or `mode`;
- duplicate same-model addresses with conflicting metadata;
- invalid size/mode/function-code/word-order values;
- non-numeric factor/min/max;
- min greater than max;
- unknown unit that should have been normalized;
- valid synthetic map accepted with exit 0.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_register_map_validation.py -v`
Expected: FAIL because the validator is missing.

- [ ] **Step 3: Implement validator and provenance ledger**

1. Add deterministic JSON loading and per-model validation.
2. Reuse `registers.py` constants for sizes, parity, function codes, and word order.
3. Print errors as `<file>: register <addr>: <reason>`.
4. Add `PROVENANCE.md` with one row per map: source project/document, revision/date, transformations, known caveats, maintainer.
5. Add a CI step before compilation.

- [ ] **Step 4: Run validator and tests**

Run: `python3 scripts/validate_register_maps.py`
Run: `python3 -m pytest tests/test_register_map_validation.py -v`
Expected: current maps validate; tests PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/validate_register_maps.py components/heatwhisper/models/PROVENANCE.md tests/test_register_map_validation.py .github/workflows/build.yml
git commit -m "test: validate register maps and record provenance"
```

---

### Task 3: Compatibility matrix and fixture evidence format

**Files:**
- Create: `docs/nibe-compatibility.md`
- Create: `tests/fixtures/nibe/README.md`
- Create: `tests/fixtures/nibe/f750_synthetic.json`
- Test: `tests/test_nibe_replay.py`

**Interfaces:**
- Produces: compatibility row schema and fixture schema consumed by Task 4.

- [ ] **Step 1: Write failing fixture-schema tests**

Assert every fixture contains:

- `origin` (`synthetic` or `hardware`);
- `model`, `board`, `pump_firmware`, `heatwhisper_version`;
- `frames` with direction, raw hex, expected outcome;
- hardware fixtures include capture date and tester;
- synthetic fixtures include `synthetic: true`.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_nibe_replay.py -v`
Expected: FAIL because no fixture loader/schema exists.

- [ ] **Step 3: Create matrix and fixture format**

1. Add `docs/nibe-compatibility.md` with columns: model/controller, pump firmware, board, HeatWhisper version, read status, write status, evidence, tester/date.
2. Add F750 and F1255 rows as `pending` until real evidence exists; do not mark them verified.
3. Add fixture README and one clearly synthetic F750 fixture using existing known framing vectors.
4. Add a hardware capture checklist for maintainers/testers.

- [ ] **Step 4: Run schema tests**

Run: `python3 -m pytest tests/test_nibe_replay.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add docs/nibe-compatibility.md tests/fixtures/nibe README.md tests/test_nibe_replay.py
git commit -m "docs: add compatibility matrix and replay fixture format"
```

---

### Task 4: Frame replay and hardware-in-loop validation

**Files:**
- Modify: `tests/test_nibe_replay.py`
- Modify: `tests/test_nibe.py`
- Create: `docs/testing/hardware-in-loop.md`
- Modify: `.github/workflows/build.yml`

**Interfaces:**
- Consumes: fixture schema from Task 3 and host-compilable helpers from `nibe.h` / `safety.h`.
- Produces: CI replay coverage for announcement parsing, read decode, write-slot response, checksum failure, truncated frame, and stale/restart behavior.

- [ ] **Step 1: Write failing replay tests**

For each fixture frame, assert:

- announcement selects the expected model;
- valid data frame decodes expected register/value;
- write token emits the queued `0x6B` frame;
- bad checksum is rejected/NACKed;
- truncated frame is not processed;
- replay never transmits outside a poll/write slot.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_nibe_replay.py -v`
Expected: FAIL on missing replay logic.

- [ ] **Step 3: Implement fixture replay harness**

Reuse existing host C++ harness patterns. Add a small replay driver that feeds fixture frames into the same pure helpers used by firmware and compares emitted bytes/outcomes.

- [ ] **Step 4: Add hardware-in-loop checklist**

Create `docs/testing/hardware-in-loop.md` covering:

1. power-off wiring verification;
2. first boot and model announcement;
3. read-only sensor comparison against pump display;
4. control-mode enablement;
5. one bounded write and readback;
6. network loss and stale behavior;
7. device restart and Alarm 251 observation;
8. recovery to native NIBE control;
9. evidence capture for the compatibility matrix.

- [ ] **Step 5: Run full host tests**

Run: `python3 -m pytest tests/ -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add tests/test_nibe_replay.py tests/test_nibe.py docs/testing/hardware-in-loop.md .github/workflows/build.yml
git commit -m "test: add NIBE frame replay and hardware validation checklist"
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
- Consumes: factory names/defaults and P0 security mode behavior.
- Produces: pinned entity contract for EffektGuard first, then EnergyWizard/EMHASS.

- [ ] **Step 1: Write failing optimizer contract tests**

Assert EffektGuard's required HeatWhisper mapping:

- offset: `number.heatwhisper_heat_offset_s1` (`47011`, range `-10..10`, step `1`);
- outdoor: `sensor.heatwhisper_bt1_outdoor`;
- supply: `sensor.heatwhisper_supply_temp_s1`;
- return: `sensor.heatwhisper_return_temp`;
- room: `sensor.heatwhisper_room_temp_s1`;
- degree minutes: `sensor.heatwhisper_degree_minutes` by default;
- hot-water boost: `select.heatwhisper_temporary_lux` only after explicit control opt-in;
- writable entities do not exist in factory/adopted mode.

Add equivalent required-entity assertions for EnergyWizard and EMHASS documentation.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_optimizer_contracts.py -v`
Expected: FAIL because no contract exists.

- [ ] **Step 3: Implement guides and contracts**

1. Add exact setup order: install HeatWhisper → adopt → confirm model → enable control → select writable entities → configure optimizer.
2. Document entity IDs, units, ranges, and required control-mode selections.
3. Add warnings about NIBE Smart Control conflicts and EEPROM-friendly write intervals.
4. Add a dated manual-verification table; leave status `pending` until tested.
5. Link guides from README without claiming unverified compatibility.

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
- Test: `tests/test_release_docs.py`

**Interfaces:**
- Produces: repository documentation contracts and release checklist.

- [ ] **Step 1: Write failing documentation tests**

Assert:

- `CHANGELOG.md` has an Unreleased section containing P0 security migration notes;
- `SECURITY.md` states supported versions, local threat model, no WAN exposure, reporting route, and OTA trust boundary;
- `CONTRIBUTING.md` lists test/config/compile commands and hardware evidence requirements;
- issue templates request model, firmware, board, HeatWhisper version, security mode, and redacted diagnostics;
- PR template requires P0/P1 evidence and migration notes.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m pytest tests/test_release_docs.py -v`
Expected: FAIL because files are missing.

- [ ] **Step 3: Create documentation and templates**

Write concise, practical documents. Include a release trust checklist covering 2FA, protected tags, reviewed workflow changes, stable/beta channels, and no untrusted artifact publishing.

- [ ] **Step 4: Update README support policy**

Add:

- stable NIBE scope;
- factory/adopted/control summary and USB-only adoption/recovery;
- link to security migration guide;
- link to compatibility matrix;
- support expectations and security reporting route;
- explicit “not for internet exposure” statement and accepted factory public-update limitation.

- [ ] **Step 5: Run full verification**

Run:

```bash
python3 -m pytest tests/ -v
python3 scripts/validate_register_maps.py
esphome config heatwhisper_esp32.yaml
esphome config heatwhisper_esp32_s3_rs485.yaml
esphome config heatwhisper_pico_w.yaml
```

Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add CHANGELOG.md CONTRIBUTING.md SECURITY.md .github README.md tests/test_release_docs.py
git commit -m "docs: add release, contribution, and security readiness"
```

---

## P1 completion checklist

- [ ] Stable support list is explicit and enforced in UI/code.
- [ ] Non-NIBE support is experimental and opt-in.
- [ ] Register maps validate in CI and have provenance.
- [ ] Compatibility matrix distinguishes pending, synthetic, and hardware-verified evidence.
- [ ] Replay tests cover normal and malformed NIBE frames.
- [ ] Hardware-in-loop checklist exists.
- [ ] EffektGuard has a tested configuration record.
- [ ] EnergyWizard/EMHASS guides do not overclaim.
- [ ] Changelog, contribution, security, issue, and PR documentation exist.
- [ ] Full tests, map validation, and all ESPHome configs pass.
