# HeatWhisper Register Safeguards Design

Date: 2026-12-30
Status: Ready for user review

## Intent

Add an optional, device-local backstop for registers controlled by Home Assistant or another external optimizer. A safeguard limits how long the pump's actual register value may remain away from a user-selected fallback value. Once the limit expires, HeatWhisper restores the fallback and latches the register until the user deliberately resets it.

This limits the consequences of HA outages, broken automations, and communication failures without assuming how often an automation writes. It is not a certified safety controller and does not replace the heat pump's built-in protections.

## Goals

- Work with write-once, on-change, periodic, native-API, and MQTT control styles.
- Base timing on authoritative pump readbacks, not external write frequency.
- Stop and clear the override timer whenever an actual readback equals the fallback value.
- Persist a triggered latch across restart and OTA.
- Block every external write to a latched register while allowing its internal restoration write.
- Require a per-register manual recovery action before external writes resume.
- Ship six inactive, convenience templates without default timeouts.
- Reuse CONTROL, explicit writable selection, model validation, bus health, write deduplication, and the 60-second per-register cooldown.
- Provide truthful picker and HA diagnostics, including restoration failure.

## Non-goals

- No heartbeat, expression language, scripts, generic automation engine, allowed-range policy, or automatic inference of whether an automation is logically correct.
- No universal claim that a fallback value or timeout is manufacturer-approved or guarantees freeze protection.
- No automatic enabling of safeguards or writable registers.
- No safeguard template for raw Degree Minutes (`43005`).
- No persistent monotonic timestamps or NVS writes on ordinary value changes.
- No new dependencies or YAML configuration surface.

## Approaches considered

1. **Per-register external-write watchdog:** rejected as the generic mechanism because it assumes periodic writes and cannot detect an active but incorrect automation.
2. **Shared HA heartbeat:** rejected because an independent heartbeat can remain healthy while the heating automation is broken.
3. **Maximum continuous override with a persistent latch:** selected. It is independent of controller style and bounds both missing and actively incorrect control.

## Configuration

Each active safeguard contains:

- register address;
- raw integer fallback value;
- timeout in whole minutes, stored as seconds;
- persisted latch flag.

The timeout is required and has no default. Valid input is `1..43200` minutes (`60..2592000` seconds). Built-in templates prefill only the register and fallback value.

A safeguard can be saved only in CONTROL mode for a register that is already selected as writable in the saved register selection. Saving or activating a safeguard never changes register permissions. Changing a register to read-only or removing it from the selection removes its safeguard configuration during the selection-saving flow.

Fallback validation is strict:

- switches: raw `0` or `1`;
- selects: one of the active model's declared raw options;
- numbers: within the active model's catalog `min..max`; unclamped numbers without catalog bounds are ineligible;
- read-only, unknown-model, and out-of-model registers are ineligible.

Advanced or high-risk registers receive no templates. A custom safeguard is permitted only after the existing explicit writable opt-in and validation; it grants no additional privilege.

## Built-in inactive templates

| Register | Fallback raw value | Display value |
|---|---:|---|
| `47011` Heat Offset S1 | `0` | `0` |
| `47041` Hot Water Comfort Mode | `1` | `Normal` |
| `47370` Allow Additive Heating | `1` | `ON` |
| `47371` Allow Heating | `1` | `ON` |
| `47387` Hot Water Production | `1` | `ON` |
| `48132` Temporary Lux | `0` | `Off` |

Templates appear only for registers supported by the active model. `43005` is deliberately excluded.

## Runtime state machine

`SAFE`, `OVERRIDE`, and `LATCHED` are safeguard phases. Restoration has a separate `IDLE`, `QUEUED`, `SENT`, or `FAILED` state.

### UNINITIALIZED

- State after boot before the first valid readback for an active safeguard.
- External writes are rejected so an unknown pump value cannot be changed before policy initialization.
- First readback equal to fallback: enter `SAFE`.
- First readback different from fallback with no persisted latch: enter `LATCHED`, persist the latch, and begin recovery. Elapsed pre-boot override time is unknowable, so this fail-closed behavior prevents reboot from restarting or bypassing a timeout.
- A persisted latch always enters/remains `LATCHED`, regardless of the first value.

### SAFE

- Timer is stopped and no override timestamp is retained.
- External writes are allowed, subject to all existing write policy.
- Repeated readbacks equal to fallback leave the timer stopped.
- A readback different from fallback enters `OVERRIDE` and records `override_since_ms = now_ms`.

### OVERRIDE

- External writes remain allowed until the deadline.
- A readback different from fallback leaves `override_since_ms` unchanged, even when it differs from the previous non-fallback value.
- External write requests never start, extend, or stop this timer by themselves.
- A readback equal to fallback immediately enters `SAFE` and stops/clears the timer. A later non-fallback readback starts a new full timeout.
- At `uint32_t(now_ms - override_since_ms) >= timeout_sec * 1000`, enter `LATCHED` and persist the latch.

### LATCHED

- Reject all external writes at both queue entry and immediately before NIBE transmission. This closes races with requests queued before expiration.
- Only an internal restoration request for the fallback value may proceed, and it still uses normal CONTROL/model/bus policy and EEPROM cooldown.
- A readback equal to fallback does not clear the latch; it makes manual reset available.
- A readback different from fallback keeps reset unavailable and restoration active or failed.
- Only a successful manual reset clears the latch, persists the cleared flag, and enters `SAFE`.

All timeout arithmetic is unsigned rollover-safe `uint32_t` subtraction.

## Restoration and manual recovery

When latched and the latest authoritative value differs from fallback:

- Keep restoration pending until CONTROL, model, and bus policy permit a write.
- Queue one automatic restoration using the normal deduplicated path and 60-second per-register cooldown. Do not use the one-shot `dedupe=false` path.
- Mark restoration `SENT` only when that safeguard request is transmitted.
- A matching fallback readback completes restoration and makes reset available.
- Pump rejection or 60 seconds without a matching post-transmission readback enters `FAILED`; do not retry indefinitely or wear EEPROM.
- Queue capacity may delay but not silently discard restoration. Normal writes cannot evict or overwrite a queued safeguard restoration.

The per-register recovery action is available from an HA button and the unlocked picker:

- latched + fresh fallback readback + healthy bus + CONTROL: clear the latch and persist it;
- latched + non-fallback value + `FAILED`: queue one manual restoration retry and remain latched;
- pending, queued, sent, or healthy automatic recovery: do not queue a duplicate;
- unlatched: no-op with an explanatory status.

If the picker action cannot reset or retry because of current state, it returns `409` with that state rather than claiming success. Existing authorization failures remain `403`; persistence failure returns `500`.

## Persistence and failure behavior

- Use a new versioned NVS record; do not change the existing selection V1/V2 layouts.
- Bind the record to the exact active model name. A model mismatch disables safeguards without writing or deleting the old record.
- Persist configuration and latch flags only on configuration save, latch transition, or successful reset. Never persist ordinary readbacks or override timestamps.
- Preserve a latch when editing an existing register's timeout/fallback. Removing a safeguard deliberately removes its latch.
- A latch is applied in RAM before attempting persistence. NVS save failure leaves the register latched and exposes a persistence-error diagnostic.
- A reset clears runtime state only after the cleared latch is persisted successfully.
- Structural corruption rejects the record. Entries invalidated by a changed model map are disabled and logged; no unauthorized restoration is attempted.
- On reboot, a previously latched register remains latched even if the pump now reads the fallback value.

## Diagnostics and picker UX

Each active safeguard creates:

- `<Register Name> Safeguard` diagnostic text sensor;
- `Reset <Register Name> Safeguard` config button.

Stable text states avoid countdown publication spam: `waiting for readback`, `safe`, `override active`, `latched: restore pending`, `latched: restore queued`, `latched: restore sent`, `latched: restore failed`, `latched: reset available`, and `latched: state save failed`.

The existing register picker gains a separate Safeguards card. It uses the already saved writable selection; unsaved register edits do not change safeguard eligibility. It provides:

- template fallback prefills and an empty required timeout;
- custom fallback input using the register's number/select/switch type;
- current state and remaining seconds on explicit status refresh;
- save/remove configuration, with restart required to rebuild runtime entities;
- per-register recovery action with truthful reset/retry results;
- a visible explanation of continuous readback timing, persistent latching, and fail-closed reboot behavior.

## Verification

Host tests must prove timer reset/stop/restart, rollover, persistent latching, boot behavior, authorization, queue arbitration, restoration failure/retry, picker validation, and CSRF/unlock enforcement. Full pytest, register-map validation, picker gzip sync, ESPHome config, and all three board compiles are required. Hardware-in-loop verification is required before describing the feature as release-ready; host tests alone do not prove pump behavior.
