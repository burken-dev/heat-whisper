# NIBE security profiles, adoption, and recovery

HeatWhisper has two compiled security profiles and three effective modes:

| Profile/grant | Effective mode | Network update path | Pump writes |
|---|---|---|---|
| Factory | `FACTORY` | ESP32/S3: manual public HTTPS manifest; Pico W: none | Denied |
| Adopted, no valid grant | `ADOPTED` | Personalized encrypted ESPHome native OTA | Denied |
| Adopted, valid model/protocol grant | `CONTROL` | Personalized encrypted ESPHome native OTA | Allowed only after reboot and while model/bus policy permits |

Factory is the default and needs no secrets. It has a plaintext, read-only native
API for Home Assistant discovery, a diagnostics web UI, and USB Improv Wi-Fi
setup. It has no native or web upload OTA, fallback AP, or captive portal.
Adopted has one unique API encryption key shared by the native API and native
OTA, digest-authenticated web administration, and no public-manifest update
path. Both profiles keep USB Improv.

## Conservative entity defaults

The default set contains up to 17 registers, filtered against the active model's
own map. Missing addresses are skipped. Every default is exposed as a sensor in
`FACTORY` and `ADOPTED`. An unpinned setup immediately registers ten conservative
read-only fallback sensors so already-connected Home Assistant clients can list
them; there is no delayed entity-registration timer. Model announcements persist
and activate metadata, while model-specific entities are created on the
adoption/control reboot.

In `CONTROL`, default control-capable rows still remain sensors unless a saved
selection explicitly enables them as writable. Register `43005` (degree minutes)
requires an explicit v2 opt-in; legacy v1 selections are migrated with it
read-only. Saved rows absent from the active model are skipped and logged, while
valid selections and their per-row read-only choices survive OTA.

Picker-based mode changes require a known active model. A fresh or unknown
MODBUS40 install cannot use the picker to bootstrap its model: set
`protocol: modbus_rtu` and `model` in YAML, then flash the device. After a known
model is active, the picker can save supported transport changes for the next
reboot.

## New ESP32/S3 installation: factory first

1. Flash the public factory binary for the correct board with the ESP Web Tools
   browser flasher. This is the only stage that uses ESP Web Tools.
2. Connect USB and use ESPHome's Improv serial workflow to install Wi-Fi
   credentials. There is no fallback AP/captive portal.
3. Add the discovered `heat-whisper` device in Home Assistant. The factory API is
   plaintext and read-only; do not expect pump controls.
4. Adopt over USB as described below. Factory has no adoption deadline.

On ESP32/S3, the factory **Firmware Update** entity checks the fixed public HTTPS
manifest and downloads only when a user starts the update. The manifest MD5 is a
corruption check, not an authenticity guarantee. Any LAN client can trigger this
factory public update and its reboot; this is an accepted factory limitation.

## Generate a personalized adopted configuration

Use ESPHome Device Builder or the ESPHome dashboard to create a device-specific
copy of the matching board YAML. Generate unique secrets for every device; never
reuse the public factory identity or another device's key.

The adopted package expects these entries in `secrets.yaml`:

```yaml
heatwhisper_api_key: "<unique base64 32-byte key>"
heatwhisper_web_password: "<unique digest web-admin password>"
```

Use the editor/dashboard secret generator, or generate them locally:

```bash
openssl rand -base64 32
openssl rand -base64 24
```

Keep `secrets.yaml` private and backed up. In the device copy, replace the
factory security package and remove the factory public-update package:

```yaml
packages:
  base: !include packages/base.yaml
  hw: !include packages/esp32_base.yaml  # or packages/esp32_s3_rs485.yaml
  security: !include packages/security_adopted.yaml
  # Do not include packages/ota_update.yaml.
```

For Pico W, use `packages/pico_w_base.yaml` and retain manual UF2 updates by
removing the native OTA platform after the adopted package is merged:

```yaml
packages:
  base: !include packages/base.yaml
  hw: !include packages/pico_w_base.yaml
  security: !include packages/security_adopted.yaml
ota: !remove
```

Validate the personalized file with `esphome config <device>.yaml` before
flashing. The resolved adopted ESP32/S3 configuration must have the same
non-placeholder key under `api.encryption.key` and
`ota[platform=esphome].encryption.key`, `web_server.auth.type: digest`, and
`web_server.ota: false`.

## USB adoption and Home Assistant re-keying

Adoption is one serial USB reflash of the personalized adopted application, not
a network transition:

```bash
esphome run --device /dev/ttyUSB0 heatwhisper_esp32_adopted.yaml
```

Use the generated adopted YAML created above (for example
`heatwhisper_esp32_adopted.yaml`). **Do not point this command at the checked-in
`heatwhisper_esp32.yaml` or any public factory file**: those include
`security_factory.yaml` and `ota_update.yaml` and would reflash the device into
factory mode.

Use the matching generated S3 or Pico adopted configuration when applicable.
Replace `/dev/ttyUSB0` with the board's serial port. For Pico W, compile the
personalized configuration and copy its `.uf2` to the board in BOOTSEL mode
instead.

**Do not use ESP Web Tools for adoption.** It consumes public factory artifacts,
not a personalized encrypted native-API image, and cannot perform the required
per-device key reconfiguration. Physical USB is the trusted adoption boundary.

After the adopted firmware boots:

1. Remove the old plaintext `heat-whisper` entry from Home Assistant.
2. Add it again with the new API encryption key. Seamless continuation of the
   old plaintext entry is not promised.
3. Sign in to `http://heat-whisper.local` as `admin` with the digest web password.
4. Verify the **Heat Pump Model** and **HeatWhisper version** diagnostic entities.

Saved register selections, runtime mode, and Wi-Fi credentials remain in NVS.
On load, selection rows are validated against the active model; unknown rows are
skipped and logged, and read-only bits are compacted onto the surviving rows.
Outside `CONTROL`, saved rows are exposed as sensors. Factory reflash clears any
control grant. Adopted boot preserves a valid grant only while its confirmed
model and protocol still match.

## Enable pump control

Control enablement is an authenticated adopted web action. It supports native
NIBE (`protocol=0`) and NIBE Modbus-RTU (`protocol=1`), requires the protocol to
match the active transport and a known active model, and requires the exact
firmware version shown by the device:

```bash
curl --digest -u admin \
  -X POST http://heat-whisper.local/heatwhisper/control/enable \
  --data-urlencode 'model=F750' \
  --data-urlencode 'protocol=0' \
  --data-urlencode 'firmware=<exact HeatWhisper version>'
```

Use `protocol=1` instead when the active transport is Modbus-RTU. Alarm reset
remains native-NIBE-only even when Modbus control is enabled.

A successful response is `saved,reboot`. The device persists a model/protocol
control grant with `pending_reboot=1`; it remains effectively adopted and accepts
no pump writes until reboot. Reboot with the adopted **Restart HeatWhisper**
entity, ESPHome, or the native API. After reboot, normal model, read-only, and
fresh-bus checks apply. Writable entities are created only for rows that a saved
selection explicitly enables; `43005` specifically requires a v2 opt-in.
Defaults remain sensors.

A matching grant survives adopted OTA; firmware version is not part of the grant.
A model or protocol change invalidates it and requires explicit re-enablement.
Factory reflash also invalidates it.

## Alarm, stale bus, and model changes

Alarm reset is an explicit user action in **CONTROL + native NIBE (protocol 0)
only**. It requires a healthy bus, writes `1` to register `45171` without
deduplication, and is never sent automatically at startup. Factory and adopted
modes cannot reset alarms.

Freshness advances only after a decoded NIBE data frame, a successfully decoded
Modbus read, or a validated Modbus write ACK. Poll slots and model announcements
do not count. After 120 seconds without fresh NIBE data (30 seconds for
Modbus-RTU), register telemetry becomes unavailable and writes are blocked until
fresh pump data returns. Controls retain their last observed value; a requested
value is not published optimistically as confirmed state.

`HeatWhisper Last Write Status` distinguishes `pending`, `sent`, `accepted`,
`confirmed`, and `failed`. `CONFIRMED` means a later readback from the same
register matching the expected raw value for stateful controls (or any readback
for a one-shot alarm reset), not proof that a physical actuator completed its
work. The pump may clamp, reject, or revert the write, so the readback can
differ; unconfirmed writes time out to `failed` after 60 seconds. A sent frame
or Modbus acknowledgement alone is not proof of physical state.

While fallback sensors are active, announcements persist and activate model
metadata without rebuilding entities; model-specific controls appear on reboot.
If a different model is announced after model-specific entities have been
created, writes and the control grant are revoked immediately. Existing entities
keep their frozen active-model metadata, and the picker labels those rows with
that frozen model and shows that reboot is required. Repeated unknown
announcements while fallback sensors are active do not create a permanent
reboot-required state.

## Existing beta upgrade

Upgrade an existing beta device through its current trusted LAN OTA path before
adoption. Wi-Fi credentials, saved selections, and runtime mode are kept in NVS;
the new factory image boots read-only, exposes defaults as sensors, filters saved
rows through the active model, and clears any control grant. Then perform the USB
adoption and Home Assistant re-keying above. Do not expose the old open beta OTA
path to an untrusted network.

## Adopted updates and downgrade boundary

Adopted ESP32/S3 devices update only through personalized encrypted ESPHome
native OTA. They do not include `http_request`, the public update entity, or a
public-manifest path. Regular web upload OTA remains disabled. Use ESPHome or
Home Assistant with the device's API encryption key.

Removing unauthenticated network downgrade paths is not cryptographic
anti-rollback against someone holding the API key or physically reflashing USB.
Those key holders and physical USB access are trusted administrators.

## Recovery matrix

| Problem | Recovery |
|---|---|
| Lost web password | Generate a new web password and USB-flash the adopted image. If the API key is unchanged, Home Assistant can keep its entry. |
| Lost API encryption key | Generate a new unique API key, USB-flash the adopted image, then remove/re-add the device in Home Assistant with that key. |
| Suspected compromise | USB-flash factory first to clear the control grant, then USB-flash a known-good adopted image with new API/web secrets. Re-add Home Assistant and review Wi-Fi/network trust. |
| Lost Wi-Fi | Use USB Improv serial provisioning. Do not look for a fallback AP; P0 has none. |
| Pico W recovery/update | Hold BOOTSEL and copy the known-good `.uf2` over USB. Pico W has no network OTA or public HTTP update path. |
| Unbootable adopted firmware | Use the board's physical USB recovery/flash procedure; public network downgrade is intentionally unavailable. |

After any credential rotation, remove/re-add Home Assistant if the API key
changed. After a factory recovery flash, repeat adoption before enabling control.
