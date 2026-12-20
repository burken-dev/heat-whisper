# HeatWhisper Quality Roadmap: Ease of Use, Security & Performance

> **How to run one step at a time:** Start a fresh session and ask to implement one milestone at a time, e.g.:
> `Implement Milestone 1 from docs/superpowers/plans/2026-11-28-quality-ux-security-perf-roadmap.md`

**Goal:** Improve HeatWhisper's user experience, port-80 security, and runtime performance across three independent, PR-sized milestones—starting with zero-risk onboarding docs and web flash pages, moving to the Register Picker UI and CSRF/streaming hardening, and finishing with RS485 hot-path optimizations and physical hardware-in-loop verification.

**Architecture:** Preserve all P0 security boundaries (`UNCLAIMED` → `CLAIMED` → `CONTROL`), conservative read-only defaults, and EEPROM write deduplication while tightening browser/port-80 ergonomics, eliminating unnecessary heap allocations, and streamlining first-time setup around the recommended Waveshare ESP32-S3-RS485-CAN + NIBE F/VVM path.

---

## Global Constraints

- **P0 security invariants:** Never weaken `UNCLAIMED` → `CLAIMED` → `CONTROL`, USB-only Improv provisioning, absence of fallback AP/captive portal, absence of generic `web_server:`, absence of always-on web OTA, or `FINAL_VALIDATE_SCHEMA` checks in `components/heatwhisper/__init__.py`.
- **Stable model scope:** Keep `NIBE_STABLE_MODELS` (the 15 NIBE F/VVM models) as the default stable catalog; keep `modbus_rtu` and non-NIBE maps behind `experimental_models: true`.
- **Home Assistant entity stability:** Preserve `name: heat-whisper`, `friendly_name: HeatWhisper`, and all 17 default register entity IDs.
- **Evidence policy:** Never mark a model/board row `verified` in `docs/nibe-compatibility.md` without dated physical hardware-in-loop evidence (`docs/testing/hardware-in-loop.md`).
- **Verification after every milestone:** `python3 scripts/validate_register_maps.py`, `python3 -m pytest tests/ -v`, and (for firmware milestones) `esphome config` + `esphome compile` on all three boards must stay green.

---

## File Structure Overview

| Milestone | File | Action | Purpose |
|---|---|---|---|
| M1 | `docs/advanced-hardware.md` | Create | DIY ESP32, Pico W, `security_hardened.yaml`, MQTT, and experimental Modbus-RTU reference |
| M1 | `README.md` | Modify | Sharper Waveshare ESP32-S3 + NIBE F/VVM quickstart, merged troubleshooting, complete entity table |
| M1 | `index.html` | Modify | Responsive card UI, pinned `esp-web-tools`, Stable/Beta version banner & switcher, WebSerial notice, embedded diagrams |
| M1 | `.github/workflows/build.yml` | Modify | Copy `docs/pics/` assets into both Stable and Beta GitHub Pages output directories |
| M1 | `tests/test_board_naming.py` / `tests/test_web_flasher.py` | Modify / Create | Verify channel switcher, no stale placeholders, and Pages asset copy |
| M2 | `components/heatwhisper/picker.h` | Modify | CSRF check helper and streaming/chunked JSON response declarations |
| M2 | `components/heatwhisper/heatwhisper.cpp` | Modify | CSRF enforcement, security headers, chunked `list_json_()`, Picker UI v2 (`HW_PICKER_HTML`) |
| M2 | `tests/test_runtime_catalog.py`, `tests/test_control_grant.py`, `tests/test_ota_upload.py` | Modify | Header support in C++ host stubs + CSRF negative/positive tests + streaming checks |
| M3 | `components/heatwhisper/heatwhisper.h` & `heatwhisper.cpp` | Modify | Log-level-guarded `hw_hex()`, zero-alloc `polled_` read round-robin, post-write priority readback, push-based `Last Write` |
| M3 | `packages/base.yaml` | Modify | Event-driven `update_interval: never` on `heatwhisper_last_write_register` and `heatwhisper_last_write_status` |
| M3 | `tests/test_final_fixes.py`, `tests/test_write_status.py`, `tests/test_nibe_replay.py` | Modify | Update hot-path & YAML checks and add post-write priority + hardware replay tests |
| M3 | `tests/fixtures/nibe/*`, `docs/nibe-compatibility.md`, `CHANGELOG.md` | Create / Modify | Sanitized hardware capture fixture, first `verified` matrix row, changelog entry |

---

## Milestone 1: Zero-Friction Onboarding — Sharper README, Step-by-Step Guide & Redesigned Web Flash Pages

*Scope: Documentation and GitHub Pages only (zero firmware changes, zero OTA/flash risk).*

### Tasks

- [ ] **Task 1.1: Extract advanced hardware & YAML reference into `docs/advanced-hardware.md`**
  - Create `docs/advanced-hardware.md` containing:
    - DIY ESP32 (`heatwhisper_esp32.yaml`) and Raspberry Pi Pico W (`heatwhisper_pico_w.yaml`) wiring, UART pins, 12 V-to-5 V/3.3 V buck converter notes, and Pico W `.uf2` BOOTSEL flashing steps.
    - Optional `flow_control_pin` notes for DIY transceivers vs. onboard `GPIO21` on Waveshare ESP32-S3-RS485-CAN.
    - `packages/security_hardened.yaml` static-key local build guide.
    - Opt-in MQTT configuration notes (`packages/base.yaml`).
    - Experimental `experimental_models: true` and `modbus_rtu` caveats (`uart:` static baud/parity, `FC01`/`FC02` skipped, single-register `FC16` writes only).
  - Link clearly to `docs/advanced-hardware.md` from `README.md`.

- [ ] **Task 1.2: Rewrite `README.md` around Waveshare ESP32-S3-RS485-CAN + NIBE F/VVM**
  - Lead with a clear hero section featuring `docs/pics/waveshare_esp32_s3.jpg`, explaining why the **Waveshare ESP32-S3-RS485-CAN** is the recommended plug-and-play board (4 screw terminals, 7–36 V powered directly from NIBE's 12 V bus, no soldering) and listing the 15 seamless NIBE F/VVM models (`F1145`, `F1155`, `F1245`, `F1255`, `F1345`, `F1355`, `F370`, `F470`, `F730`, `F750`, `VVM225`, `VVM310`, `VVM320`, `VVM325`, `VVM500`).
  - Write a crisp **5-Step Quickstart** in exact execution order:
    1. **Flash & configure Wi-Fi from browser** (Improv over USB via Stable or Beta GitHub Pages flasher).
    2. **Wire 4 screw terminals** to `AA3-X4` (`docs/pics/wiring_esp32_s3_f750.png`), set the onboard `120R` jumper to ON for a single-drop bus, and unplug USB-C.
    3. **Enable MODBUS 40 on the heat pump** in service menu `5.2` (hold Back 7s, enable Modbus, keep all RMU systems OFF).
    4. **Add to Home Assistant within 15 minutes of boot** (auto-provisions 32-byte Noise encryption key and auto-detects pump model + reboots once to expose all 17 model-supported default sensors).
    5. *(Optional)* Turn ON **Unlock Register Picker** in Home Assistant, open `http://<node>/heatwhisper/registers`, enable `CONTROL` / select up to 50 registers, save, and press **Restart HeatWhisper**.
  - Update the **Built-in device entities** table to include `Update Channel` (`select.heatwhisper_update_channel`) and `Unlock Firmware Upload` (`switch.heatwhisper_unlock_firmware_upload`).
  - Merge the two duplicate `Troubleshooting` sections into one concise section.
  - Keep affiliate/support links tidy and non-intrusive.
  - Summarize security, compatibility, and optimizer links cleanly while keeping all test-asserted strings intact (see Pitfalls below).

- [ ] **Task 1.3: Redesign `index.html` and update `.github/workflows/build.yml` Pages asset copying**
  - Redesign `index.html` with a clean, dependency-free, responsive card layout supporting both light and dark themes (`prefers-color-scheme`), focused on **Waveshare ESP32-S3-RS485-CAN** + **NIBE F/VVM**.
  - Pin `esp-web-tools` to an exact `10.x` version instead of floating `@10` (check the latest exact `10.x` release at implementation time).
  - Fetch `./manifest.json` on load to display:
    - Live **firmware version badge**.
    - Dynamic **Stable / Beta channel banner** and a working channel switcher link (`./beta/` when on Stable, `../` when on Beta—fixing the broken `./beta/` link on the Beta page).
  - Show a clear browser compatibility warning when `!('serial' in navigator)` (Chrome/Edge desktop required for WebSerial).
  - Align steps with the 5-step order (flash & Wi-Fi → wire 4 terminals + `120R` jumper → menu 5.2 MODBUS 40 → add in Home Assistant within 15 min → optional register picker). Remove the `https://<user>.github.io/heat-whisper/` placeholder and internal `"reference-only in P0"` wording.
  - Embed `./pics/waveshare_esp32_s3.jpg` and `./pics/wiring_esp32_s3_f750.png` alongside the 4-wire terminal table.
  - Collapse Pico W (`.uf2`), DIY ESP32, and advanced Modbus-RTU instructions under `<details>`.
  - Update `.github/workflows/build.yml` (`pages` job) to copy `docs/pics/waveshare_esp32_s3.jpg` and `docs/pics/wiring_esp32_s3_f750.png` into both `$DEST/pics/` and `$OTHER/pics/` so images work on both Stable and Beta pages.
  - Add/update tests (in `tests/test_board_naming.py` or a new `tests/test_web_flasher.py`) checking channel switcher logic, absence of `<user>` placeholder and `"reference-only in P0"`, pinned `esp-web-tools`, and `build.yml` copying `pics/` into both `$DEST` and `$OTHER`.

### Pitfalls & Test Contracts (Milestone 1)

- **`tests/test_release_docs.py` (`README.md`):** Must contain `"NIBE F/VVM stable"`, `"experimental_models: true"`, `"UNCLAIMED"`, `"CLAIMED"`, `"CONTROL"`, `"Unlock Register Picker"`, `"docs/nibe-security-migration.md"`, `"docs/nibe-compatibility.md"`, `"docs/testing/hardware-in-loop.md"`, `"SECURITY.md"`, `"CONTRIBUTING.md"`, `"CHANGELOG.md"`, `"Not for internet exposure"`, and `"HTTPS"`.
- **`tests/test_board_naming.py` (`README.md`):** Must contain `"17 registers"` and all 13 default HA entity IDs (`sensor.heatwhisper_bt1_outdoor`, `sensor.heatwhisper_supply_temp_s1`, `sensor.heatwhisper_return_temp`, `sensor.heatwhisper_calculated_supply`, `sensor.heatwhisper_electrical_addition_power`, `sensor.heatwhisper_operating_priority`, `sensor.heatwhisper_degree_minutes`, `sensor.heatwhisper_heat_offset_s1`, `sensor.heatwhisper_hot_water_comfort_mode`, `sensor.heatwhisper_temporary_lux`, `sensor.heatwhisper_allow_additive_heating`, `sensor.heatwhisper_allow_heating`, `sensor.heatwhisper_hot_water_production`), and must NOT contain `"doens't"` or `"forcast"`.
- **`tests/test_runtime_modbus.py` (`README.md`):** Must contain `"Picker-based mode changes require a known active model"` and ``"set `protocol` and `model` in YAML and flash"``.
- **`tests/test_optimizer_contracts.py` (`README.md`):** Must link `docs/integrations/effektguard.md`, `docs/integrations/energywizard.md`, and `docs/integrations/emhass.md`.
- **`tests/test_board_naming.py` (`index.html`):** Must contain `"17 model-supported default sensors"` (not `"18 defaults"`), `"Improv over USB"` at least 2 times, `"click <b>Add</b> within 15 minutes of boot"`, `"Unlock Register Picker"`, `"reboots once automatically"`, and must NOT contain `"fallback AP"` or `"captive portal"`.
- **`tests/test_runtime_modbus.py` (`index.html`):** Must contain `"require a known active model"` and `"set <code>protocol</code> and <code>model</code> in YAML and flash"`.

### Verification (Milestone 1)

- [ ] Run `python3 -m pytest tests/ -v` and confirm all tests pass.
- [ ] Preview locally with `python3 -m http.server` (testing both `/` and a simulated `/beta/` copy) in Chrome/Edge and a narrow mobile viewport to verify images, channel switcher, and WebSerial notice.

---

## Milestone 2: Register Picker UI v2 + Port-80 CSRF Security + Chunked JSON Streaming

*Scope: Focused firmware PR (`components/heatwhisper/picker.h`, `components/heatwhisper/heatwhisper.cpp`) and host C++ tests.*

### Tasks

- [ ] **Task 2.1: Add Port-80 CSRF protection & response security headers (`picker.h`, `heatwhisper.cpp`)**
  - Implement a shared `check_csrf_(AsyncWebServerRequest *request)` helper on `HeatWhisperPickerHandler` and invoke it on every mutating `POST` route:
    - `/heatwhisper/registers/save`
    - `/heatwhisper/registers/mode`
    - `/heatwhisper/control/enable`
    - `/heatwhisper/control/disable`
    - `/heatwhisper/reset_alarm`
    - `/heatwhisper/ota/upload` (both `handleBody` at `index == 0` and `handle_ota_upload_response_`)
  - Enforce:
    - Required custom header `X-HeatWhisper-Request: 1` (forces CORS preflight, preventing browser simple-request CSRF).
    - If `Origin` is present, its host must match the `Host` header; if `Sec-Fetch-Site` is present, reject cross-site/cross-origin requests (`HTTP 403` with a clear plain-text message).
  - Update every `fetch()` and `XMLHttpRequest` call in `HW_PICKER_HTML` to send `X-HeatWhisper-Request: 1`.
  - Add `Cache-Control: no-store` and `X-Content-Type-Options: nosniff` headers to picker HTML and JSON responses.
  - Extend host C++ test stubs (`STUBS` in `tests/test_runtime_catalog.py`) with `hasHeader`/`header` support, update existing POST test helpers to send `X-HeatWhisper-Request: 1`, and add tests in `tests/test_control_grant.py` and `tests/test_ota_upload.py` verifying missing custom header or cross-origin `Origin` returns `403`.

- [ ] **Task 2.2: Stream `list_json_()` in chunks to eliminate the ~145–290 KB heap spike (`picker.h`, `heatwhisper.cpp`)**
  - Replace the single huge `std::string o` allocation in `list_json_()` (which reserves `n * 88 + 512`, ~145 KB on 1,632-register models like `F1355`) with chunked streaming (e.g., `AsyncResponseStream` or `beginChunkedResponse` in ~1–2 KB buffers), while retaining a clean host-testable path for unit tests.
  - Eliminate unnecessary O(N × 50) selection scans (e.g., pre-index or sort/lookup the at-most-50 selected slots cleanly) while keeping metadata lookup consistent with `create_entities()`.
  - Include compact catalog bounds `"min"`, `"max"`, and `"f"` (factor) for numeric/writable rows (omitted when `min == 0 && max == 0` and `factor == 1`) so the UI can display valid ranges inline.

- [ ] **Task 2.3: Redesign `HW_PICKER_HTML` into Register Picker UI v2 (`heatwhisper.cpp`)**
  - Clean responsive layout with a guided **3-step status header** (`1. Unlock in HA → 2. Configure / Enable Control → 3. Restart HeatWhisper in HA`) plus a **Refresh status** button that re-fetches `?format=json` without wiping unsaved checkbox edits.
  - Add one-click preset buttons above the register list:
    - **Defaults (17 sensors):** selects the 17 default registers all marked read-only.
    - **Smart Optimizer Essentials:** ensures the 17 defaults are selected and marks the standard optimizer controls (`47011`, `47041`, `47370`, `47371`, `47387`, `48132`) writable while keeping `43005` (Degree Minutes) read-only by default.
  - Add a **sticky bottom Save bar** showing live count (`X / 50 selected`), an *"Unsaved changes"* indicator, and the **Save selection** button.
  - Show unit and catalog `min..max` range (scaled by factor) inline on register rows.
  - De-clutter advanced sections:
    - Hide `#mdet` (Modbus-RTU setup) when `!j.experimental_models && j.proto !== 'modbus'`.
    - Group model override, alarm reset, and custom `.ota.bin` upload into a clean, collapsible "Device & Maintenance" area below the primary workflow.
  - **Fix existing `#nmmsg` bug:** `NMG.onclick` and `NMA.onclick` currently call `mpost(...)`, which writes status into `#mmsg` inside the collapsed Modbus `<details>`. Parameterize `mpost(body, okMsg, targetEl)` so NIBE model actions report into `#nmmsg` and Modbus actions report into `#mmsg`.
  - **Fix browser JS O(N²) bottleneck:** replace `sync()` (`regs.find(...)` per checkbox) and full `innerHTML` re-renders on every click with a `Map(addr -> reg)`, event delegation on `#list` updating only the clicked row's state/read-only toggle, and ~120 ms debounced search input.

### Pitfalls & Test Contracts (Milestone 2)

- **Function-slicing tests in Python:**
  - `tests/test_runtime_catalog.py:645-649` slices `heatwhisper.cpp` between `HeatWhisperPickerHandler::list_json_` and `HeatWhisperPickerHandler::handle_save_` and asserts `"parent_->meta_for"` and `"active_model()"` appear inside it.
  - `tests/test_safety.py:301`, `tests/test_fixwave.py:39`, and `tests/test_runtime_modbus.py:39` also slice `heatwhisper.cpp` between `HeatWhisperPickerHandler::list_json_` and `HeatWhisperPickerHandler::handle_save_`.
  - Keep those method boundaries and assertions intact (or update the tests in the same commit if refactoring the streaming helper signature).
- **`HW_PICKER_HTML` string contracts:**
  - `tests/test_safety.py`: `'id="adv"'`, `'id="tf"'`, `'Read-only (sensor)'`, `':r'`, `'confirm('`.
  - `tests/test_ota_upload.py`: `'id="otabox"'`, `'/heatwhisper/ota/upload'`, `'.factory.bin'`, `'application/octet-stream'`.
  - `tests/test_runtime_modbus.py`: `'mm'`, `'Detect'`, `'<details'`, `'suggest_modbus'`.
  - `tests/test_fixwave.py`: `'&amp;'`, `'esc(r.t)'`, `'\\u%04X'`.
- **Route slice test:** `tests/test_final_fixes.py:110` slices `handleRequest` on `if (url == ESPHOME_F("/heatwhisper/control/enable"))`—preserve that route check structure.

### Verification (Milestone 2)

- [ ] Run `python3 scripts/validate_register_maps.py && python3 -m pytest tests/ -v`.
- [ ] Run `esphome config` and `esphome compile` on all three boards (clearing `.esphome/build/heat-whisper` between boards) and confirm flash/RAM usage fits cleanly:
  ```bash
  rm -rf .esphome/build/heat-whisper && esphome config heatwhisper_esp32_s3_rs485.yaml && esphome compile heatwhisper_esp32_s3_rs485.yaml
  rm -rf .esphome/build/heat-whisper && esphome config heatwhisper_esp32.yaml && esphome compile heatwhisper_esp32.yaml
  rm -rf .esphome/build/heat-whisper && esphome config heatwhisper_pico_w.yaml && esphome compile heatwhisper_pico_w.yaml
  ```
- [ ] Verify `/heatwhisper/registers` manually on a flashed Waveshare ESP32-S3 (desktop + mobile viewport, preset buttons, sticky save bar, `#nmmsg` feedback, and CSRF 403 rejection when `X-HeatWhisper-Request` header is omitted).

---

## Milestone 3: Firmware Hot-Path Performance & First Hardware-in-Loop (HIL) Verification

*Scope: RS485 loop performance, event-driven diagnostic publishing, and real hardware verification evidence.*

### Tasks

- [ ] **Task 3.1: Eliminate RS485 hot-path heap allocations & add post-write priority readback (`heatwhisper.h`, `heatwhisper.cpp`)**
  - Guard `ESP_LOGD("wire", ...)` calls in `tx_()` and `loop()` so `hw_hex()` is only invoked when the active ESPHome logger level is `>= ESPHOME_LOG_LEVEL_DEBUG` (eliminating per-frame `std::string` allocations at default `INFO` level).
  - Replace `std::queue<std::vector<uint8_t>> reads_` copy-pop-push rotation in `0x69` handling with a zero-allocation round-robin index over `polled_` and a 6-byte stack array encoded via `nibe::encode_poll()`.
  - Add `priority_read_addr_` (set when a `0x6B` write is sent and cleared once polled on the next `0x69` slot) so `HeatWhisper Last Write Status` confirms in ~1–2s instead of waiting up to 50 poll slots.
  - Add host C++ tests covering zero-alloc round-robin polling and post-write priority readback confirmation (`tests/test_final_fixes.py`, `tests/test_write_status.py`, or `tests/test_nibe_replay.py`).

- [ ] **Task 3.2: Make `Last Write` diagnostics event-driven (`packages/base.yaml`, `heatwhisper.h`, `heatwhisper.cpp`)**
  - Replace `update_interval: 1s` polling on `heatwhisper_last_write_register` and `heatwhisper_last_write_status` in `packages/base.yaml` with `update_interval: never` (or component-driven publishing on status/register change) so idle nodes do not run 1 Hz template lambdas indefinitely.
  - Keep exact entity IDs (`sensor.heatwhisper_last_write_register`, `sensor.heatwhisper_last_write_status`) and names intact.

- [ ] **Task 3.3: Run physical Hardware-in-Loop validation & record the first `verified` matrix row**
  - Execute the full checklist in `docs/testing/hardware-in-loop.md` on a **Waveshare ESP32-S3-RS485-CAN** wired to a real **NIBE F-series** heat pump (`UNCLAIMED` → `CLAIMED` → `Unlock Register Picker` → `CONTROL` → bounded write + readback confirmation → stale bus recovery → clean removal).
  - Save a sanitized frame capture fixture under `tests/fixtures/nibe/` with `"origin": "hardware"`, `"synthetic": false`, `"capture_date": "YYYY-MM-DD"`, and `"tester": "<handle>"`.
  - Add a replay test in `tests/test_nibe_replay.py` exercising the hardware fixture.
  - Promote the exact tested pump model / pump firmware / board / HeatWhisper version row from `pending` to `verified` in `docs/nibe-compatibility.md`, and update `CHANGELOG.md`.

### Pitfalls & Test Contracts (Milestone 3)

- **`static std::string hw_hex` slice anchor:** `tests/test_control_grant.py:1132` and `tests/test_runtime_catalog.py:654` split `heatwhisper.cpp` on `"static std::string hw_hex"`. Keep that function definition/signature intact or update those slices cleanly.
- **`reads_.push(` assertion:** `tests/test_final_fixes.py:20` currently asserts `"reads_.push(" in CPP`—replace that check with assertions verifying the zero-allocation `polled_` round-robin + `nibe::encode_poll` behavior.
- **`base.yaml` entity IDs:** `tests/test_write_status.py:464-466` checks `packages/base.yaml` for `heatwhisper_last_write_status` and `heatwhisper_last_write_register`. Preserve both IDs and verify `test_write_status.py` passes.

### Verification (Milestone 3)

- [ ] Run `python3 scripts/validate_register_maps.py && python3 -m pytest tests/ -v`.
- [ ] Run `esphome config` and `esphome compile` on all three boards (clearing `.esphome/build/heat-whisper` between boards).
- [ ] Confirm `git diff` is clean and all HIL evidence rows match the exact tested versions.
