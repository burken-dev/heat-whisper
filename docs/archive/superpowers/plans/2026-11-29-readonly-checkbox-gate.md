# Read-only Checkbox Gate Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Disable “Read-only (sensor)” checkboxes until pump control is ACTIVE, with a touch-safe inline explanation.

**Architecture:** Frontend-only change inside `HW_PICKER_HTML` JS in `heatwhisper.cpp`; gate on `curMeta.security_mode !== 'control'` (pending-reboot counts as inactive, matching `load_selection` force_ro). No backend/API change.

**Tech Stack:** Embedded JS in C++ raw string, Python pytest grep checks.

**Spec:** `docs/superpowers/specs/2026-11-29-readonly-checkbox-design.md`

## Global Constraints

- Dependency-free picker page; no new libs.
- Backend truth unchanged: `security_mode != CONTROL → force_ro`.
- `control_pending_reboot` counts as inactive (still disabled).
- Keep tier logic, 50-cap, presets, save-confirm unchanged.

## Review Focus

- Pending-reboot after enabling control still shows disabled + note, not editable — user expects ACTIVE only after restart.
- Tier-0 rows never show a ro checkbox — no disabled empty label appears.
- Picker locked (unclaimed/locked) still disables Save via existing logic — ro gate does not re-enable anything.
- Touch device with no hover still learns why via inline note, not title alone.
- Direct POST with `ro=false` while inactive still forces RO server-side — UI gate does not promise otherwise.

---

### Task 1: Gate ro checkbox on control state

**Files:**
- Modify: `components/heatwhisper/heatwhisper.cpp:1211-1220` (`roHtml`, `rowHtml`), `1244-1288` (`applyStatus`/`render` inline note)
- Test: `tests/test_safety.py:288-306` (`test_heatwhisper_wires_safety_and_picker_ui`)

**Interfaces:**
- Consumes: `curMeta.security_mode` (`'unclaimed'|'claimed'|'control'`), `curMeta.control_pending_reboot` (bool as 0/1), existing `roHtml(r)`, `applyStatus(j, preserveEdits)`.
- Produces: `roHtml(r)` returns disabled checkbox + `title` when `security_mode !== 'control'`; `applyStatus` sets inline note text when gated.

- [ ] **Step 1: Write the failing test**

```python
def test_picker_ro_checkbox_gated_on_control():
    cpp = open(CPP).read()
    html = cpp.split("HW_PICKER_HTML[] =")[1].split("bool HeatWhisperPickerHandler::canHandle")[0]
    assert "security_mode" in html and "control" in html
    # ro checkbox must be disabled when control is not active
    assert "roc" in html and "disabled" in html
    assert "Enable Heat Pump Control" in html
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_safety.py -v -k "ro_checkbox_gated or wires_safety"`
Expected: FAIL (no `disabled` tied to `roc`/`security_mode` yet)

- [ ] **Step 3: Implement gate in `components/heatwhisper/heatwhisper.cpp`**

Update `roHtml(r)` to compute `ctrlActive = curMeta && curMeta.security_mode === 'control'` and emit `<input type="checkbox" class="roc" disabled title="Enable Heat Pump Control first...">` when not active. Add/refresh one inline note element (reuse `#warn` or `#ctlstate` area) in `applyStatus()` with text like `Writable needs control — enable control above, then restart, to edit Read-only checkboxes.` Ensure `L.onchange` ignores disabled `roc` (native disabled already blocks events) and `render()` preserves gate after preset/filter.

- [ ] **Step 4: Run tests to verify it passes**

Run: `pytest tests/test_safety.py tests/test_control_grant.py tests/test_runtime_catalog.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add components/heatwhisper/heatwhisper.cpp tests/test_safety.py docs/superpowers/specs/2026-11-29-readonly-checkbox-design.md docs/superpowers/plans/2026-11-29-readonly-checkbox-gate.md
git commit -m "fix(picker): disable read-only checkboxes until control active"
```
