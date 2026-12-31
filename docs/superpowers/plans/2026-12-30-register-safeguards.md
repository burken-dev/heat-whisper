# HeatWhisper Register Safeguards Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add opt-in, readback-driven per-register safeguards that restore a configured fallback after a continuous override timeout and persistently latch the register until manual recovery.

**Architecture:** A host-compilable `safeguard.h` owns templates, parsing, persistence layouts, and the single-register timer state machine. `safeguard.cpp` integrates those primitives with model/selection validation, NVS, restoration, diagnostics, and recovery; `WriteQueue` carries a safeguard origin so restoration cannot be overwritten or starved by ordinary writes. The existing picker receives a separate safeguard configuration card and authenticated commands, with no YAML configuration or new dependencies.

**Tech Stack:** C++17, ESPHome external components, ESPHome NVS preferences, native NIBE `0x6B` writes and readbacks, vanilla JavaScript/HTML, chunked JSON, Python pytest host harnesses compiled with `g++ -std=c++17 -Wall -Werror`.

**Spec:** `docs/superpowers/plans/2026-12-30-register-safeguards-design.md`

## Global Constraints

- Every task is test-first: write the listed failing assertions, observe the stated failure, implement the smallest change, then observe the listed passing command before committing.
- Do not change `HeatWhisperSelectionV1`, `HeatWhisperSelection`, their NVS type IDs, or their migration behavior.
- Safeguards are inactive by default. Saving or activating one must not enable CONTROL, select a register, or make it writable.
- Timeout input is empty by default and required: `1..43200` whole minutes, stored as `60..2592000` seconds.
- Only authoritative readbacks equal to the fallback stop/reset an override timer. Repeated non-fallback readbacks or external writes never extend it.
- A latched register rejects every external write at queue entry and immediately before transmission. Restart and OTA do not clear a latch.
- Restoration remains subject to CONTROL, exact model, healthy bus, deduplication, and `WriteQueue::kMinWriteIntervalMs == 60000`; never use `dedupe=false` for restoration.
- Built-in templates are exactly `{47011:0, 47041:1, 47370:1, 47371:1, 47387:1, 48132:0}` with no timeout; exclude `43005`.
- Preserve the existing readback-only entity state behavior. Rejected external commands must not publish an optimistic value.
- Use no new dependency, arbitrary automation engine, heartbeat, wall-clock requirement, or per-readback NVS write.
- Keep the picker compressed below its 10240-byte test bound (raised from 8192 to preserve readable source, original copy/styles, and accessibility) and regenerate `picker_ui.h` with the repository script.
- Do not claim hardware verification from host tests. The hardware checklist must be executed separately before release claims.

## Review Focus

1. **Safe-value race:** an actual fallback readback must stop a pending timer, while a merely requested fallback value must not; the Task 1 timer harness and Task 4 `test_safe_readback_stops_timer_and_restarts_full_timeout` pin this.
2. **Aggressive-controller race:** queued or repeated external commands must not overwrite, evict, or transmit after a latch; Task 2 `test_restore_cannot_be_overwritten_or_evicted` and Task 4 `test_latch_blocks_entry_and_pre_tx_race` pin this.
3. **Reboot/model/permission transitions:** unknown elapsed override time, persisted latches, changed models, and read-only selections must fail closed; Task 1 reboot vectors and Task 3 `test_reboot_model_and_selection_validation` pin this.
4. **Failure truthfulness:** bus loss, pump rejection, confirmation timeout, full queue, and NVS failure must not be reported as restored or reset; Task 4 failure-state tests and Task 5 HTTP result tests pin this.
5. **Numeric/time boundaries:** negative raw fallbacks, empty/overflow timeouts, select raw options, and `uint32_t` millis rollover must be handled exactly; Task 1 parser/rollover tests and Task 5 validation tests pin this.

## File Structure

- Create `components/heatwhisper/safeguard.h`: dependency-free templates, config/persistence types, CSV parser, and timer state machine.
- Create `components/heatwhisper/safeguard.cpp`: NVS loading/saving, active-model/selection validation, runtime coordination, restoration, diagnostics, and recovery.
- Modify `components/heatwhisper/write_queue.h`: request origin, restoration priority/eviction protection, and cancellation.
- Modify `components/heatwhisper/heatwhisper.h` and `heatwhisper.cpp`: component interfaces, setup/loop/entity wiring, and picker snapshots.
- Modify `components/heatwhisper/nibe_bus.cpp`: readback observation and pre-/post-transmission restoration hooks.
- Modify `components/heatwhisper/picker.h`, `picker_handler.cpp`, `picker.html`, generated `picker_ui.h`: authenticated safeguard commands, JSON, and configuration/recovery UI.
- Create `tests/test_safeguard.py`, `tests/test_safeguard_runtime.py`, and `tests/test_safeguard_picker.py`: focused host and HTTP contract suites.
- Modify `tests/test_write_queue.py`, `tests/test_write_status.py`, and `tests/test_runtime_catalog.py`: preserve existing contracts and compile the new translation unit/stubs.
- Modify `README.md`, `docs/testing/hardware-in-loop.md`, and `CHANGELOG.md`: user semantics, limitations, and verification.

## Execution Order and Review Gates

- Tasks 1 and 2 are independent and may run in parallel.
- Task 3 depends on Tasks 1 and 2. Task 4 depends on Task 3. Task 5 depends on Task 4. Task 6 depends on Task 5. Task 7 depends on Tasks 1–6. Task 8 is last.
- After each implementation task, use `general` for first-pass spec compliance against this plan and again for code-quality review. Resolve findings before starting the next dependent task.
- Choose the model tier from `AGENTS.md` for each dispatch: mechanical for small scoped work, integration for ordinary multi-file work, and architecture for safety-critical work and final review. If the same failure persists after two attempts, move up one model tier.
- Create an isolated worktree at execution time with `using-git-worktrees`; do not implement in the user's current working tree.

---

### Task 1: Pure safeguard policy, templates, parser, and timer

**Agent:** `[agent: general]` with the architecture model from `AGENTS.md` — safety-critical policy and rollover behavior.

**Files:**
- Create: `components/heatwhisper/safeguard.h`
- Create: `tests/test_safeguard.py`

**Interfaces:**
- Produces:
  - `struct SafeguardConfig { uint16_t addr; int32_t fallback_raw; uint32_t timeout_sec; };`
  - `struct HwSafeguardTemplate { uint16_t addr; int32_t fallback_raw; };`
  - `HW_SAFEGUARD_TEMPLATES`, `HW_SAFEGUARD_TEMPLATES_N`, and `const HwSafeguardTemplate *safeguard_template_for(uint16_t addr)`.
  - `kMinSafeguardTimeoutMinutes = 1`, `kMaxSafeguardTimeoutMinutes = 43200`.
  - `SafeguardParseError parse_safeguards_csv(const std::string &csv, KnownFn is_known, SafeguardConfig *out, uint16_t *count_out, uint16_t max_count, std::string *bad_token_out)` for `addr:fallback_raw:timeout_minutes` CSV.
  - Persisted layouts with `static_assert` sizes 12 and 632 bytes respectively:
    `struct SafeguardStoredEntry { uint16_t addr; uint8_t latched; uint8_t reserved; int32_t fallback_raw; uint32_t timeout_sec; };`
    `struct HeatWhisperSafeguards { uint32_t version{1}; uint16_t count{0}; uint16_t reserved{0}; char model[24]{}; SafeguardStoredEntry entries[50]; };`
  - `enum class SafeguardPhase { UNINITIALIZED, SAFE, OVERRIDE, LATCHED };`
  - `enum class RestorePhase : uint8_t { IDLE, QUEUED, SENT, FAILED };`, shared by Task 3 snapshots and Task 4 runtime.
  - `SafeguardTimer::configure(int32_t fallback_raw, uint32_t timeout_sec, bool latched)`.
  - `bool observe(int32_t raw, uint32_t now_ms)` returning true only on a newly latched transition.
  - `bool tick(uint32_t now_ms)` returning true only on a newly latched transition.
  - `bool clear_latch()`, succeeding only for a latched timer whose latest observation equals fallback.
  - `external_write_allowed()`, `latched()`, `has_observation()`, `observed_raw()`, `phase()`, and `remaining_seconds(now_ms)` accessors.

- [ ] **Step 1: Write the failing template and parser tests**

Create a host-C++ harness with assertions covering:

- the six exact template pairs, count 6, no `43005`, and no timeout field/default;
- `47370:1:60` → address 47370, fallback 1, timeout 3600 seconds;
- `47011:-10:1` → negative fallback preserved and timeout 60 seconds;
- maximum `43200` → `2592000` seconds; empty CSV → count 0;
- reject empty timeout (`47370:1:`), zero, `43201`, non-numeric tokens, raw overflow, duplicate addresses, unknown addresses, missing fields, and more than 50 entries;
- valid zero-count configuration is distinct from malformed input.

Add Python compile/run helpers matching `tests/test_safety.py` and assert the header has no ESPHome includes or logging dependencies.

- [ ] **Step 2: Write the failing timer tests**

Add assertions for:

- `SAFE → OVERRIDE → SAFE`: fallback readback clears the timestamp and all later ticks remain safe;
- repeated fallback readbacks keep the timer stopped;
- same and different non-fallback readbacks never move the original deadline;
- a new non-fallback value after a fallback readback receives a new full timeout;
- one millisecond before deadline does not latch; exact deadline latches once;
- wraparound with start near `UINT32_MAX` expires at the correct wrapped time;
- first-ever non-fallback observation from `UNINITIALIZED` latches immediately; first fallback observation enters `SAFE`;
- a latched timer stays latched through fallback and non-fallback observations; `clear_latch()` succeeds only after fallback observation and then permits a fresh override cycle;
- `external_write_allowed()` is true only in `SAFE` and `OVERRIDE`, false in `UNINITIALIZED` and `LATCHED`.

- [ ] **Step 3: Run the tests and verify they fail**

Run: `python3 -m pytest tests/test_safeguard.py -v`

Expected: FAIL because `components/heatwhisper/safeguard.h` does not exist.

- [ ] **Step 4: Implement the pure safeguard header**

Implement the interfaces above with strict integer parsing and no silent clamping. Store the initial observation as the boot decision described in the spec. Use unsigned subtraction for elapsed time and leave `override_since_ms` untouched during continuous non-fallback observations. `clear_latch()` enters `SAFE`; it does not start an override.

Use a separate persisted record layout; do not include runtime timestamps or restoration state in NVS.

- [ ] **Step 5: Run focused and neighboring safety tests**

Run: `python3 -m pytest tests/test_safeguard.py tests/test_safety.py -v`

Expected: all PASS, including `static_assert` layout checks and no-ESPHome-dependency checks.

- [ ] **Step 6: Commit**

```bash
git add components/heatwhisper/safeguard.h tests/test_safeguard.py
git commit -m "add host-testable register safeguard policy"
```

---

### Task 2: Make write-queue arbitration safeguard-aware

**Agent:** `[agent: general]` with the architecture model from `AGENTS.md` — safety restoration and EEPROM/write arbitration.

**Files:**
- Modify: `components/heatwhisper/write_queue.h`
- Modify: `tests/test_write_queue.py`

**Interfaces:**
- Consumes: Task 1 has no runtime dependency here; this task remains independently compilable.
- Produces:
  - `enum class WriteSource : uint8_t { EXTERNAL_WRITE = 0, SAFEGUARD_RESTORE = 1 };`
  - `WriteRequest::source`, defaulting to `EXTERNAL_WRITE`.
  - `QueueResult::{DROPPED_FULL, DROPPED_UNAUTHORIZED, DROPPED_LATCHED}`. Task 2 tests `DROPPED_FULL`; Task 3 tests the two authorization results.
  - `WriteQueue::enqueue(..., bool in_flight = false, WriteSource source = EXTERNAL_WRITE)` with existing arguments source-compatible.
  - `bool cancel_safeguard_restore(uint16_t addr)` removing queued, non-transmitted restoration requests for that address.
  - Task 3 will call `queue_write(addr, raw, dedupe, source)` and inspect `WriteRequest::source` on transmission.

- [ ] **Step 1: Add failing queue-origin and arbitration tests**

Preserve every existing assertion, then add:

- `test_restore_cannot_be_overwritten_or_evicted`: a restoration coalesces an older external request for the same address to the fallback raw value and marks it `SAFEGUARD_RESTORE`; subsequent external enqueue attempts cannot change that entry; a full queue evicts ordinary requests before any restoration.
- `test_restore_has_ready_priority_and_normal_cooldown`: an eligible restoration is selected before ordinary queued requests, while a same-register restoration still waits out the 60-second cooldown.
- `test_restore_duplicate_marks_existing_request`: a duplicate restoration marking an already queued same-value request ensures transmission hooks see `SAFEGUARD_RESTORE`.
- `test_full_restore_queue_reports_full`: when no evictable ordinary/non-in-flight entry exists, return `DROPPED_FULL` without evicting a restoration or in-flight request.
- `test_cancel_safeguard_restore`: cancellation removes only the matching queued restoration, returns whether anything was removed, and leaves unrelated/external entries untouched.

- [ ] **Step 2: Run the queue tests and verify the new cases fail**

Run: `python3 -m pytest tests/test_write_queue.py -v`

Expected: existing cases PASS; new cases FAIL to compile because `WriteSource`, `DROPPED_FULL`, and cancellation are absent.

- [ ] **Step 3: Implement minimal origin-aware queue changes**

Add the origin to `WriteRequest` without changing existing call-site defaults. During same-address coalescing, a safeguard request wins the raw value and upgrades the pending entry's origin. Ordinary requests must not downgrade or overwrite a restoration.

When full, evict the oldest eligible ordinary request; never evict an in-flight or safeguard entry. Return `DROPPED_FULL` if none is eligible. In `pop_ready`, search eligible safeguard entries first, then ordinary entries, retaining all existing dedupe/cooldown semantics.

- [ ] **Step 4: Run queue and existing lifecycle tests**

Run: `python3 -m pytest tests/test_write_queue.py tests/test_write_status.py -v`

Expected: all PASS. No existing write timing, readback confirmation, or one-shot alarm behavior changes.

- [ ] **Step 5: Commit**

```bash
git add components/heatwhisper/write_queue.h tests/test_write_queue.py
git commit -m "prioritize safeguard restoration in write queue"
```

---

### Task 3: Persist and validate safeguards; enforce external-write gates

**Agent:** `[agent: general]` with the architecture model from `AGENTS.md` — NVS, authorization, and fail-closed integration.

**Files:**
- Create: `components/heatwhisper/safeguard.cpp`
- Modify: `components/heatwhisper/heatwhisper.h`
- Modify: `components/heatwhisper/heatwhisper.cpp`
- Modify: `components/heatwhisper/nibe_bus.cpp`
- Modify: `tests/test_runtime_catalog.py`
- Create: `tests/test_safeguard_runtime.py`

**Interfaces:**
- Consumes: all Task 1 public types; Task 2 `WriteSource`, `QueueResult::{DROPPED_FULL, DROPPED_UNAUTHORIZED, DROPPED_LATCHED}`, and request origin.
- Produces:
  - `inline constexpr uint32_t HW_SAFEGUARD_TYPE = 0x68777367UL;` with a static comment identifying `"hwsg"`.
  - `QueueResult queue_write(uint16_t addr, int32_t raw, bool dedupe = true, WriteSource source = WriteSource::EXTERNAL_WRITE)`; existing callers may ignore the return.
  - `bool safeguard_fallback_allowed(uint16_t addr, int32_t raw) const`.
  - `bool save_safeguards(const SafeguardConfig *entries, uint16_t count)` for picker use; count 0 clears all entries and permits `entries == nullptr`, otherwise the pointer must reference `count` entries.
  - `bool safeguard_external_write_allowed(uint16_t addr) const` for queue-entry and pre-TX checks.
  - Protected `load_safeguards_()`, `persist_safeguards_()`, and `prune_safeguards_for_selection_()` helpers.
  - `PickerSafeguardSnapshot { uint16_t addr; int32_t fallback_raw; uint32_t timeout_sec; uint32_t remaining_sec; SafeguardPhase phase; RestorePhase restore; bool active; bool latched; bool reset_available; bool persist_failed; }`, plus a bounded 50-entry array/count in `PickerSnapshot` for Task 5.
  - A `safeguard.cpp` translation unit added to `COMPONENT_CPPS`/`COMPONENT_CPP_PATHS` in host tests.

- [ ] **Step 1: Build the failing component persistence/gate harness**

Reuse the in-memory preference store and ESPHome stubs from `test_control_grant.py`. Add tests named:

- `test_save_load_reboot_and_model_binding`: save valid entries, reconstruct the component, verify exact config/latch survival, and reject a record whose model does not match without deleting it;
- `test_reboot_model_and_selection_validation`: unknown models, changed metadata, unselected/read-only registers, malformed versions/counts/model strings, duplicate addresses, invalid timeouts, and invalid fallbacks never authorize a restoration;
- `test_fallback_validation_by_entity_kind`: switch accepts only 0/1, select only declared raw options, bounded number accepts catalog min/max and rejects outside values, and unclamped number is ineligible;
- `test_latch_preserved_on_edit_and_removed_on_disable`: editing timeout/fallback for the same address preserves its latch, omitting it deliberately removes it, and pruning a newly read-only/unselected register removes its saved safeguard;
- `test_external_gate_before_initial_readback_and_when_latched`: `UNINITIALIZED` and `LATCHED` reject external writes, `SAFE` and `OVERRIDE` permit them, and safeguard-origin requests bypass only the latch gate—not normal policy;
- `test_nvs_save_failure_is_truthful`: failed configuration save returns false without replacing the previous saved configuration or active runtime; a loaded persisted latch still gates external writes.

- [ ] **Step 2: Run the new suite and verify it fails**

Run: `python3 -m pytest tests/test_safeguard_runtime.py -v`

Expected: FAIL because safeguard component interfaces/translation unit are absent.

- [ ] **Step 3: Implement validation, persistence, and snapshots**

Load the saved selection before validating safeguards so the active set matches the saved writable selection, then load the separate NVS record before creating safeguard entities. Validate structure before use and bind it to `active_model()->name`. Build runtime entries only for currently saved writable selections under CONTROL. Preserve saved records across model mismatch but do not activate them.

Include `safeguard.h` from `heatwhisper.h`. Implement strict fallback validation using active-model metadata and select options. Do not use type-derived bounds as a substitute for missing catalog number bounds.

`save_safeguards` validates every entry before replacing the saved record, carries forward latches by matching address, updates the picker snapshot, and leaves active runtime unchanged until reboot. All selection-saving paths, including the optimizer preset, prune safeguards that are no longer explicitly writable.

Extend `PickerSnapshot` using bounded fixed arrays, following the existing loop-thread snapshot pattern; do not expose runtime pointers to the web thread.

- [ ] **Step 4: Enforce gates in both write paths**

Change `queue_write` to return its `QueueResult` and add the source argument with a default that preserves existing callers. Return `DROPPED_UNAUTHORIZED` for model/CONTROL/bus policy rejection and `DROPPED_LATCHED` for a protected uninitialized/latched external write, while preserving existing failure diagnostics.

Reject external writes for protected `UNINITIALIZED`/`LATCHED` addresses at queue entry. Repeat the same check after `pop_ready` and before encoding a NIBE write, because an external request may have queued before the latch. Permit `SAFEGUARD_RESTORE` past only this latch check and still call `register_write_allowed`.

Update alarm reset for the return type without changing its one-shot behavior. Do not create restoration scheduling yet; Task 4 owns it.

- [ ] **Step 5: Run focused and regression tests**

Run: `python3 -m pytest tests/test_safeguard_runtime.py tests/test_write_queue.py tests/test_write_status.py tests/test_control_grant.py -v`

Expected: all PASS, including pre-existing CONTROL, selection migration, alarm reset, and readback-only control tests.

- [ ] **Step 6: Commit**

```bash
git add components/heatwhisper/safeguard.cpp components/heatwhisper/heatwhisper.h components/heatwhisper/heatwhisper.cpp components/heatwhisper/nibe_bus.cpp tests/test_runtime_catalog.py tests/test_safeguard_runtime.py
git commit -m "persist safeguards and enforce latched write gates"
```

---

### Task 4: Drive timers, restoration, manual recovery, and HA diagnostics

**Agent:** `[agent: general]` with the architecture model from `AGENTS.md` — safety-critical runtime state and failure recovery.

**Files:**
- Modify: `components/heatwhisper/safeguard.cpp`
- Modify: `components/heatwhisper/heatwhisper.h`
- Modify: `components/heatwhisper/heatwhisper.cpp`
- Modify: `components/heatwhisper/nibe_bus.cpp`
- Modify: `tests/test_safeguard_runtime.py`
- Modify: `tests/test_write_status.py` only if shared stubs need the new entities

**Interfaces:**
- Consumes: Task 1 `RestorePhase`, Task 3 persistence/gates, and Task 2 restoration cancellation/origin.
- Produces:
  - `enum class SafeguardRecoveryResult { RESET, RETRY_QUEUED, NOT_LATCHED, BUSY, NOT_READY, UNAUTHORIZED, SAVE_FAILED };`
  - `SafeguardRecoveryResult safeguard_recovery_action(uint16_t addr)`.
  - Protected `tick_safeguards_(uint32_t now_ms)`, `observe_safeguard_(uint16_t addr, int32_t raw, uint32_t now_ms)`, restoration TX/failure hooks, and `publish_safeguard_diagnostics_()`.
  - `HeatWhisperSafeguardResetButton` with parent/address setters.
  - `const char *safeguard_status_text(SafeguardPhase phase, RestorePhase restore, bool has_observation, bool persist_failed);` returning the stable status strings exactly as listed in the design spec; Task 5 reuses it for picker JSON and Task 4 uses it for HA diagnostics.
  - Dynamic `<Register Name> Safeguard` text sensors and `Reset <Register Name> Safeguard` buttons for active safeguards.

- [ ] **Step 1: Add failing runtime tests for the user-critical timer behavior**

Add `test_safe_readback_stops_timer_and_restarts_full_timeout`:

- enter override from an actual non-fallback readback;
- verify repeated writes/readbacks away from fallback do not extend it;
- observe fallback before expiry and advance beyond the old deadline without latching or restoring;
- observe non-fallback again and verify a complete new timeout;
- request fallback without a readback and verify the old timer is not reset by the request alone.

Add `test_safe_readback_cancels_pending_restore`: once latched, an actual fallback readback cancels any queued restoration, publishes `latched: reset available`, and does not clear the latch automatically.

- [ ] **Step 2: Add failing latch, restoration, and reboot tests**

Cover:

- `test_latch_blocks_entry_and_pre_tx_race`: expiration persists the latch; queued external requests cannot transmit afterward; restoration can transmit; no optimistic entity publication occurs;
- `test_nvs_failure_stays_latched`: failed latch persistence leaves runtime latched and exposes the persistence-error state; failed reset persistence does not clear runtime state;
- `test_reboot_with_latch_or_unknown_override`: persisted latch survives fallback readback/reboot/OTA, and an unlatched boot whose first value is non-fallback latches instead of receiving a fresh timeout;
- `test_restore_waits_for_bus_and_preserves_cooldown`: stale bus produces no TX, recovery permits one restoration, and the normal 60-second same-register cooldown applies;
- `test_restore_rejection_timeout_and_manual_retry`: rejection or 60-second post-TX confirmation timeout produces `latched: restore failed`, causes no automatic retry loop, and the recovery action queues one retry while remaining latched;
- `test_manual_reset_requires_fresh_safe_readback`: fallback readback alone does not reset; healthy CONTROL + recovery action persists the clear and re-enables external writes; stale bus, wrong model, disabled CONTROL, NVS failure, and non-fallback value do not clear it;
- `test_diagnostics_publish_only_on_change`: exact entities/states are created for active safeguards and idle loops do not republish unchanged status.

- [ ] **Step 3: Run the runtime suite and verify the new cases fail**

Run: `python3 -m pytest tests/test_safeguard_runtime.py -v`

Expected: Task 3 cases PASS; new timer/restoration/entity cases FAIL because runtime hooks and recovery entities are absent.

- [ ] **Step 4: Implement observation and deadline processing**

In `on_value`, after recording known raw state and global write confirmation, call `observe_safeguard_` before fanning out entity states. In `loop`, call `tick_safeguards_(millis())` once per iteration.

On a newly latched transition, update runtime immediately, persist the latch once, log one warning, and publish diagnostics. On fallback observation while latched, call `cancel_safeguard_restore`, set restoration to `IDLE`, and retain the latch. On safe observation while unlatched, no NVS operation is allowed.

- [ ] **Step 5: Implement bounded restoration and recovery**

When latched with a non-fallback observation, queue restoration only when normal policy permits. Use a 1000 ms retry delay for pending conditions such as stale bus or full queue; these are not failed transmit attempts. Mark `QUEUED` only after accepted enqueue/coalescing. Mark `SENT` from the actual `0x6B` transmission hook.

Pump rejection or 60 seconds without matching post-TX readback enters `FAILED`; CONTROL/model/bus policy denial before TX and full-queue delays remain pending. Do not automatically retry a transmitted failure. The manual recovery action maps to the exact result enum: return `RETRY_QUEUED` only after an immediate restoration enqueue/coalesce is accepted, otherwise return the truthful busy/not-ready/unauthorized result; a reset returns `RESET` only after persistence succeeds.

Create the per-register text sensor/button during `create_entities()` for active configurations. Publish only state transitions; remaining time belongs in picker snapshots, not a repeatedly updated HA text state.

- [ ] **Step 6: Run all core safety and write tests**

Run: `python3 -m pytest tests/test_safeguard.py tests/test_safeguard_runtime.py tests/test_write_queue.py tests/test_write_status.py tests/test_control_grant.py tests/test_ota_alarm_reset.py -v`

Expected: all PASS with no repeated restoration TX, no unexpected preference writes on readbacks, and unchanged OTA/alarm behavior.

- [ ] **Step 7: Commit**

```bash
git add components/heatwhisper/safeguard.cpp components/heatwhisper/heatwhisper.h components/heatwhisper/heatwhisper.cpp components/heatwhisper/nibe_bus.cpp tests/test_safeguard_runtime.py tests/test_write_status.py
git commit -m "add latched safeguard restoration and recovery"
```

---

### Task 5: Add authenticated picker safeguard commands and JSON

**Agent:** `[agent: general]` — multi-file picker backend and HTTP integration tests.

**Files:**
- Modify: `components/heatwhisper/picker.h`
- Modify: `components/heatwhisper/picker_handler.cpp`
- Modify: `components/heatwhisper/heatwhisper.h` only for picker-command transport types
- Create: `tests/test_safeguard_picker.py`

**Interfaces:**
- Consumes: Task 1 parser/templates, Task 3 save/snapshot APIs, Task 4 recovery result enum and `safeguard_status_text(...)`.
- Produces:
  - `POST /heatwhisper/safeguards/save` with form field `safeguards=<addr:fallback:timeout_minutes,...>`; empty field deliberately disables all.
  - `POST /heatwhisper/safeguards/reset` with form field `addr=<uint16_t>`.
  - `PickerCommand::{SAVE_SAFEGUARDS, RESET_SAFEGUARD}` and bounded config/address fields transported through the existing loop-thread dispatcher.
  - Per-row JSON: optional `"sg_template":<raw>`; optional `"sg":{"fallback":<raw>,"timeout":<seconds>,"active":<0|1>,"state":"<stable status>","remaining":<seconds>,"latched":<0|1>,"reset":<0|1>,"persist_failed":<0|1>}`; select rows also expose `"opts":"0:Eco;1:Normal;..."` using their declared active-model options. `active:0` means saved but awaiting restart.

- [ ] **Step 1: Write failing HTTP/security/validation tests**

Model the harness on `test_control_grant.py` and assert:

- locked picker, unclaimed device, missing CSRF header, and GET mutation attempts are rejected using existing access rules;
- valid CSV returns 200 and persists raw fallback/converted timeout; empty CSV deliberately clears configurations;
- empty/zero/overflow timeout, unknown address, duplicate address, invalid select option, out-of-range number, unclamped number, read-only/unselected register, unknown model, and model-reboot-required state are rejected with no partial save;
- JSON contains the six template markers only on supported rows, never `43005`, includes saved state/remaining time, and escapes select options;
- reset returns 200 with `reset` or `retry queued` only for the corresponding recovery result; busy/not-ready/unauthorized/save-failed map to truthful 4xx/5xx responses without claiming success;
- all HTTP work still crosses `dispatch_picker_command`; no web-thread direct NVS/runtime mutation is introduced.

- [ ] **Step 2: Run the picker suite and verify it fails**

Run: `python3 -m pytest tests/test_safeguard_picker.py -v`

Expected: FAIL because routes, command types, and safeguard JSON fields are absent.

- [ ] **Step 3: Implement commands and chunked JSON additions**

Use the existing `require_post_access_`, CSRF check, and dispatcher. Validate before saving and never write directly from the HTTP thread. Map recovery results explicitly rather than converting every non-reset to success.

Extend `ListJsonCursor` incrementally; do not build a second monolithic catalog JSON buffer. Match safeguards by address and use `safeguard_template_for` so the C++ template list remains the only source of truth.

- [ ] **Step 4: Run picker and security regressions**

Run: `python3 -m pytest tests/test_safeguard_picker.py tests/test_control_grant.py tests/test_safety.py -v`

Expected: all PASS, including existing picker lock, CONTROL, CSRF, and streaming JSON tests.

- [ ] **Step 5: Commit**

```bash
git add components/heatwhisper/picker.h components/heatwhisper/picker_handler.cpp components/heatwhisper/heatwhisper.h tests/test_safeguard_picker.py
git commit -m "expose safeguards through authenticated picker API"
```

---

### Task 6: Add the inactive-template configuration and recovery UI

**Agent:** `[agent: general]` — picker UI, generated asset, and front-end contracts.

**Files:**
- Modify: `components/heatwhisper/picker.html`
- Modify: `components/heatwhisper/picker_ui.h` via `python3 scripts/build_picker_ui.py`
- Modify: `tests/test_safeguard_picker.py`
- Modify: `tests/test_safety.py` only if an existing exact UI contract needs a deliberate rename

**Interfaces:**
- Consumes: Task 5 JSON and endpoints.
- Produces: a separate Safeguards card that does not mutate register selection/read-only state and uses the existing Save/Restart workflow.

- [ ] **Step 1: Add failing UI contract tests**

Assert the HTML contains:

- a Safeguards card with activation checkbox, fallback editor, empty required `sg_timeout` input in minutes, save/remove actions, and per-register recovery action;
- template fallback prefill without a timeout prefill;
- number conversion by factor, select raw options, and switch 0/1 editing;
- dirty-state tracking and refresh preservation independent of unsaved register selection edits;
- visible copy explaining that only readbacks reset the timer, repeated unsafe values do not extend it, expiration blocks all external writes, restart does not clear a latch, and boot with an unknown non-fallback value latches;
- no behavior that checking a safeguard also checks the register or clears Read-only.

Keep these as structural/security contract checks; backend behavior remains covered by executable HTTP tests.

- [ ] **Step 2: Run UI tests and verify they fail**

Run: `python3 -m pytest tests/test_safeguard_picker.py tests/test_safety.py::test_picker_ui_sync -v`

Expected: new UI assertions FAIL; the existing gzip check initially remains valid until the HTML is edited.

- [ ] **Step 3: Implement the smallest picker card**

Render controls only for saved writable/eligible rows. On template activation, prefill fallback and leave timeout empty. On custom activation, require both fallback and timeout. Disable safeguard editing when unsaved register-selection changes make eligibility ambiguous and tell the user to save/restart that selection first.

Submit the complete desired safeguard CSV to the save endpoint. Display saved/runtime state and remaining seconds only on explicit status refresh; do not add a polling timer. Provide reset/retry based on the returned text and refresh status afterward. Require confirmation when removing a latched safeguard or pruning one through read-only selection.

Regenerate the compressed header with the repository script rather than editing bytes manually.

- [ ] **Step 4: Run UI and complete picker verification**

Run: `python3 scripts/build_picker_ui.py --check`

Run: `python3 -m pytest tests/test_safeguard_picker.py tests/test_safety.py tests/test_web_flasher.py -v`

Expected: all PASS; decompressed `picker_ui.h` exactly equals `picker.html` and remains below 10240 compressed bytes.

- [ ] **Step 5: Commit**

```bash
git add components/heatwhisper/picker.html components/heatwhisper/picker_ui.h tests/test_safeguard_picker.py tests/test_safety.py
git commit -m "add safeguard templates and recovery to picker"
```

---

### Task 7: Document behavior and run complete verification

**Agent:** `[agent: general]` — documentation, release-facing contracts, and full build verification.

**Files:**
- Modify: `README.md`
- Modify: `docs/testing/hardware-in-loop.md`
- Modify: `CHANGELOG.md`
- Modify: `tests/test_release_docs.py`

**Interfaces:**
- Consumes: completed behavior from Tasks 1–6; no new runtime interfaces.

- [ ] **Step 1: Add failing documentation contract checks**

Update the relevant release-doc test to require a safeguards section naming continuous actual-value timing, mandatory timeout, six inactive templates, persistent manual latch, fail-closed reboot behavior, and the fact that safeguards do not grant write permission or replace pump protections.

Run that focused test and observe it FAIL before editing the documents.

- [ ] **Step 2: Write user documentation and hardware checklist**

In README, include a compact configuration example/table and these semantics:

- fallback value versus guaranteed-safe value distinction;
- empty required timeout and valid range;
- actual safe readback stops/resets the timer; new unsafe readback starts a full timeout;
- all external writes blocked after latch and manual per-register recovery;
- boot with non-fallback value latches because elapsed time is unknown;
- restoration pending on bus failure and failed restoration requiring manual retry;
- no automatic permission escalation and no certified freeze-protection claim.

Add HIL steps using a non-critical test window chosen by the operator: configure `47370` fallback ON with an explicit short test timeout; prove early ON readback stops expiry; repeated OFF does not extend; expiry restores ON and rejects OFF; reboot retains latch; reset requires confirmed ON; RS485 loss leaves pending; restart while OFF latches; template activation cannot alter read-only permission. Require EEPROM/write-count observation and restore normal user settings afterward.

Add a concise unreleased changelog entry without declaring HIL completed.

- [ ] **Step 3: Run all host/config checks**

Run and record actual output for:

```bash
python3 -m pytest tests/ -v
python3 scripts/validate_register_maps.py
python3 scripts/build_picker_ui.py --check
esphome config heatwhisper_esp32_s3_rs485.yaml
esphome config heatwhisper_esp32.yaml
esphome config heatwhisper_pico_w.yaml
```

Expected: every command exits 0. If any fails, route the failure to the owning implementation task rather than hiding it with a docs-only edit.

- [ ] **Step 4: Compile every supported board**

Run:

```bash
esphome compile heatwhisper_esp32_s3_rs485.yaml
esphome compile heatwhisper_esp32.yaml
esphome compile heatwhisper_pico_w.yaml
```

Use the repository/CI build isolation convention if shared `.esphome/build/heat-whisper` state affects subsequent builds. Expected: all three exit 0 with no new warnings/errors. Do not mark HIL items complete unless physically executed and observed.

- [ ] **Step 5: Commit**

```bash
git add README.md docs/testing/hardware-in-loop.md CHANGELOG.md tests/test_release_docs.py
git commit -m "document register safeguard safety semantics"
```

---

### Task 8: Final specification and whole-branch safety review

**Agent:** `[agent: general]` with the architecture model from `AGENTS.md` — required final whole-branch review for safety-critical behavior.

**Files:**
- Review only unless a verified finding requires a focused fix and corresponding regression test.

- [ ] **Step 1: Obtain independent specification and quality reviews**

Use `general` with the integration model to compare the complete diff with the design and this plan, then `general` with the architecture model for whole-branch review. Pay particular attention to the five Review Focus classes, queue ownership/coalescing, mutex boundaries, NVS failure handling, dynamic-entity naming collisions, and web-thread dispatch.

- [ ] **Step 2: Reproduce and fix every confirmed finding test-first**

For each accepted finding, add the smallest failing regression test in the owning suite, observe failure, fix root cause once in shared code, and rerun its focused tests. Do not suppress tests or relax validation to make the branch pass.

- [ ] **Step 3: Re-run final verification and inspect the final diff**

Run: `python3 -m pytest tests/ -v`, picker sync, register-map validation, and all three board config/compile commands after the last fix. Inspect `git diff --check` and the complete changeset for unrelated files, generated drift, or uncommitted user work.

Expected: observed successful output for every host/build command. Report HIL separately as `not run` unless the operator supplied actual hardware results.

- [ ] **Step 4: Commit only verified review fixes**

```bash
git add <only-reviewed-fix-and-test-paths>
git commit -m "harden safeguard recovery after review"
```

If no fixes were needed, do not create an empty commit.
