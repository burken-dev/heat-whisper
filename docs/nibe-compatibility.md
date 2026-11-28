# NIBE Compatibility Matrix

Only **NIBE F/VVM** models in `NIBE_STABLE_MODELS` (`F1145`, `F1155`, `F1245`, `F1255`, `F1345`, `F1355`, `F370`, `F470`, `F730`, `F750`, `VVM225`, `VVM310`, `VVM320`, `VVM325`, `VVM500`) are compiled into default builds. Non-NIBE maps, `SMO40`, and `modbus_rtu` require `experimental_models: true`.

> **Evidence policy:** A combination is marked `verified` only after a dated hardware-in-loop test (see [`docs/testing/hardware-in-loop.md`](testing/hardware-in-loop.md)) and optional sanitized frame capture. Synthetic CI replay tests are **not** hardware proof and do not promote rows from `pending`.

## Tested Model Matrix

| Model / Controller | Pump Firmware | Board | HeatWhisper Version | Read Status | Write Status | Evidence | Tester / Date |
|---|---|---|---|---|---|---|---|
| `F750` (native NIBE `0x20`) | `pending` | ESP32-S3 RS485-CAN (`waveshare`) | `pending` | `pending` *(synthetic replay only)* | `pending` | [`tests/fixtures/nibe/f750_synthetic.json`](../tests/fixtures/nibe/f750_synthetic.json) (`synthetic`) | `pending` |
| `F1255` (native NIBE `0x20`) | `pending` | ESP32 (`esp32dev`) | `pending` | `pending` | `pending` | `pending` | `pending` |
| `F1145` / `F1155` / `F1245` / `F1345` / `F1355` | `pending` | `pending` | `pending` | `pending` | `pending` | `pending` | `pending` |
| `F370` / `F470` / `F730` | `pending` | `pending` | `pending` | `pending` | `pending` | `pending` | `pending` |
| `VVM225` / `VVM310` / `VVM320` / `VVM325` / `VVM500` | `pending` | `pending` | `pending` | `pending` | `pending` | `pending` | `pending` |

## Hardware Capture Checklist (For Maintainers / Testers)

When submitting a verified row or sanitized capture fixture under `tests/fixtures/nibe/`:

1. Record pump model, pump controller firmware version, HeatWhisper board, and HeatWhisper release/tag.
2. Follow [`docs/testing/hardware-in-loop.md`](testing/hardware-in-loop.md) from cold boot through `CLAIMED`, `Unlock Register Picker`, `CONTROL`, one bounded write, stale bus recovery, and clean removal.
3. Capture raw RS485 frames covering `0x6D` announcement, `0x68`/`0x6A`/`0x62` reads, and `0x6B` write-slot confirmation (redact any personal/serial identifiers if present).
4. Submit a JSON fixture with `"origin": "hardware"`, `"synthetic": false`, `"capture_date": "YYYY-MM-DD"`, and `"tester": "<handle>"`.
5. Update the matrix row above only with the exact tested board/firmware/version combination.
