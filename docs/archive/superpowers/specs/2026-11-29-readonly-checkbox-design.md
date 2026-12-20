# Read-only Checkbox Disabled Until Control — Short Design

- Intent/why: picker `/heatwhisper/registers` lets users uncheck “Read-only (sensor)” while pump control is inactive, shows “Saved”, then silently forces everything back to sensor on load (`load_selection` force_ro when `security_mode != CONTROL`). Users think they enabled control. Make impossible state unclickable.
- Goals: (1) ro checkbox disabled when control not ACTIVE; (2) reason visible without hover (mobile-safe); (3) Save never appears to accept writable when it won’t stick.
- Non-goals: no server API change; no staging of dormant writable selections; no flasher `index.html` change; no change to tier logic / 50-cap / presets.
- Anti-goals: silent no-op save; hover-only explanation.
- Constraints: dependency-free picker page (`HW_PICKER_HTML` in `components/heatwhisper/heatwhisper.cpp`); backend truth stays `security_mode != CONTROL → force_ro`, `control_pending_reboot` counts as inactive; keep existing control-enable flow + restart step.
- Approaches: A) disabled+title only (~5 lines, fails touch); B) disabled+title+inline explainer (picked); C) warn-on-uncheck but keep editable (keeps footgun). Picked B because explicit on all devices and still tiny.
- Decided (B): `roHtml()` disables `.roc` when `curMeta.security_mode !== 'control'` with `title="Enable Heat Pump Control first — writable needs control ACTIVE"`; `applyStatus()/render()` shows one inline note near list/control box when disabled (“Writable needs control — enable control above, then restart, to edit Read-only checkboxes.”); keep `updateWarn()` + save-confirm unchanged; pending-reboot stays disabled.
- Left to builder: exact wording/placement of inline note, `disabled` attribute propagation on re-render, one grep test that picker HTML/JS ties `roc` disabled to `security_mode`.
