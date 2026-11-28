# Security Policy

## Threat Model & Deployment Boundary

- **Not for internet exposure:** HeatWhisper is designed strictly for a private, trusted local LAN/VLAN alongside Home Assistant. Do **not** port-forward port `80` or `6053`, expose mDNS/API to untrusted Wi-Fi networks, or place a HeatWhisper node on the public internet.
- **Physical pump safety:** Turning wrong/unclamped heat pump parameters writable can affect heating operation, compressors, immersion heaters, or alarm state. HeatWhisper separates pairing from control and separates control from entity selection:
  1. `UNCLAIMED` — initial boot before Home Assistant provisions an API Noise key (first 15 min provisioning window after boot). All exposed registers stay read-only sensors; picker mutations return `HTTP 403`.
  2. `CLAIMED` — Home Assistant has provisioned a unique per-device 32-byte Noise PSK. Unauthenticated API clients are blocked, and port-80 picker edits stay locked (`HTTP 403`) until **Unlock Register Picker** is turned ON in Home Assistant (auto-locks after 15 minutes).
  3. `CONTROL` — requires `CLAIMED` plus explicit unlocked-picker confirmation of active model, transport protocol, and firmware version, followed by a reboot. Default registers still remain read-only sensors until explicitly saved as writable.

## Supported Versions

| Version / Channel | Status | Security Fixes |
|---|---|---|
| Current `main` & latest `v0.x` stable/beta tags | Supported | Yes |
| Pre-P0 (`0.2.x` open `web_server` / plaintext API builds) | End of life — upgrade advised | No |

## USB Pairing, Recovery & Fallback Surface

- **No fallback AP or captive portal:** Wi-Fi credentials are configured via **Improv over USB** during flashing.
- **No native network push OTA or always-on web OTA in universal builds:** Encrypted native push (`platform: esphome`) and ESPHome's always-on `ota: platform: web_server` remain disabled in `security_universal.yaml`. Optional custom `.ota.bin` upload (`POST /heatwhisper/ota/upload`) requires `CLAIMED` state, stays `HTTP 403` locked by default, and opens only while **Unlock Firmware Upload** is explicitly turned ON in Home Assistant (5-minute auto-lock, one-shot auto-relock after upload).
- **Recovery:** If you lose Home Assistant's encryption key, move to a new controller/Wi-Fi network, or need to revoke everything cleanly, plug the board into USB and re-run **Improv over USB** or re-flash/erase flash via USB.

## Update & Trust Boundaries

- **Universal profile (`packages/security_universal.yaml`, default):** ESP32 / ESP32-S3 builds use ESPHome's `provisioning:` runtime API key exchange during the 15-minute post-boot window and pull firmware updates strictly over HTTPS from the official GitHub Pages release manifest (`packages/ota_update.yaml`), with an **Update Channel** (`Stable` / `Beta`) selector persisted in flash so Home Assistant users can switch between stable and beta feeds (`MD5` is used only as an integrity/corruption check, not cryptographic signing). When custom firmware is needed without detaching the board, Home Assistant can separately unlock a 5-minute one-shot `.ota.bin` upload window via **Unlock Firmware Upload** (`OTA` partition write, not available when `UNCLAIMED`, on Pico W, or in `hardened` builds). Pico W updates remain manual USB `.uf2`.
- **Hardened YAML profile (`packages/security_hardened.yaml`, opt-in):** Users who compile locally and want zero public HTTPS update dependencies, zero web firmware upload, or static compile-time secrets can use `security_hardened.yaml` (`!secret heatwhisper_api_key` shared with encrypted native `ota: esphome`, no `http_request`).

## Reporting a Vulnerability

Please report suspected security issues **privately** rather than opening a public issue:

- Use GitHub **Security Advisories → Report a vulnerability** on the repository (`burken-dev/heat-whisper`), or contact the maintainer privately via the security advisory template ([`.github/ISSUE_TEMPLATE/security_report.yml`](.github/ISSUE_TEMPLATE/security_report.yml) guidance — do **not** post live secrets, Noise PSKs, or public IPs).
- Include the HeatWhisper version, board target, `security_profile` / `HeatWhisper Security Mode`, reproduction steps, and impact assessment.
