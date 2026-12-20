# Test failures mitigation plan — 2026-11-28

Status: Fixed and verified 2026-11-28 — ESPHome upgraded to 2026.11.0,
`tests/test_security_config.py` 18 passed, full suite 234 passed.

## Symptom

After syncing `main` to `a842c62` (#45), `pytest tests/` reports
9 failed + 6 errors, all in `tests/test_security_config.py`
(plus `test_modbus_rtu_requires_experimental_models`, which shares the same helper):

- 6 ERRORs: `esphome config` fixture setup crashes.
- 9 FAILEDs: invalid fixtures are rejected, but with the wrong error message.

219 other tests pass.

## Root cause (single, environmental — not a code bug)

`components/heatwhisper/__init__.py:35` calls
`web_server_base.add_httpd_clients(3, "heatwhisper")`, an API that exists
only in newer ESPHome. Every failing test shells out to `esphome config`,
which crashes before reaching the component's `FINAL_VALIDATE_SCHEMA`:

```
AttributeError: module 'esphome.components.web_server_base'
  has no attribute 'add_httpd_clients'
```

- `add_httpd_clients` was introduced in `3a26e53` (P0-3 Option A rewrite).
- `requirements.txt` pins `esphome==2026.11.0` (bump `09814a6`).
- This machine still has **ESPHome 2026.9.0** installed — predates the pin.
- Valid configs crash (ERRORs); invalid configs exit non-zero for the wrong
  reason, so content assertions like `assert "api.encryption" in out` FAIL.

Corroboration: CI `build` on `origin/main` after the #45 merge is green
(run 46175763549), and CI installs from `requirements.txt`. Code is fine.

## Fix

1. `pip install -r requirements.txt` (brings ESPHome 2026.9.0 → 2026.11.0).
2. Re-run the failing file: `python3 -m pytest tests/test_security_config.py -q`.
3. Re-run the full suite: `python3 -m pytest tests/ -q` — expect all green.
4. If anything still fails after the upgrade, treat it as a NEW issue and
   investigate from scratch (do not assume it is related).

## Optional hardening (implemented 2026-11-28)

- `_consume_picker_sockets` raises a clear `cv.Invalid` (telling the user
  to `pip install -r requirements.txt`) when
  `web_server_base.add_httpd_clients` is missing, instead of an
  `AttributeError` traceback. Covered by
  `test_picker_sockets_guard_rejects_old_esphome`.
- `test_installed_esphome_matches_pin` fails fast with a readable message
  when the installed ESPHome drifts from `requirements.txt`.

## Risks

- Upgrading ESPHome locally is a one-way env change; virtualenvs from other
  projects pinning older ESPHome are unaffected only if this uses its own env.
- No code or test changes are proposed — do not "fix" tests to accept the
  `AttributeError`; that would mask real validation failures.
