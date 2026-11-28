# NIBE Frame Replay Fixtures

This directory holds wire-level frame replay fixtures executed by `tests/test_nibe_replay.py`.

## Labeling Rules (Strict Origin Separation)

- **Synthetic fixtures** (`"origin": "synthetic"`) **must** set `"synthetic": true`. They are constructed from known NIBE wire specifications and regression bugs and **never** count as physical hardware validation in `docs/nibe-compatibility.md`.
- **Hardware fixtures** (`"origin": "hardware"`) **must** omit `"synthetic": true` (or set `"synthetic": false`) and include both `"capture_date"` (`YYYY-MM-DD`) and `"tester"` (GitHub handle or tester ID).

## Fixture JSON Schema

Every `*.json` file in this directory must contain:

- `origin`: `"synthetic"` or `"hardware"`
- `synthetic`: boolean (`true` required when `origin == "synthetic"`)
- `model`: NIBE model name (e.g., `"F750"`)
- `board`: target board or `"host-synthetic"`
- `pump_firmware`: pump controller firmware version or `"synthetic"`
- `heatwhisper_version`: firmware tag/commit
- `capture_date` & `tester`: required when `origin == "hardware"`
- `frames`: non-empty list of frame objects:
  - `name`: short descriptive test case ID
  - `direction`: `"pump_to_bridge"` or `"bridge_to_pump"`
  - `raw`: space-separated hex byte string
  - `expected`: expected parser/component outcome (`type`, decoded values/registers, expected TX bytes or `"none"`)
