# NIBE MODBUS 40 Protocol & Clean-Room References

This document summarizes HeatWhisper's **clean-room MIT** wire specification for NIBE F/VVM/SMO heat pumps (`0x20` MODBUS 40 emulation) and lists official manufacturer documentation and validation tooling.

---

## Clean-Room NIBE `0x20` Wire Specification

### Physical Layer & Electrical Rating

- **UART:** `9600` baud, `8N1`, half-duplex RS485 (`120 Ω` termination for single-drop bus).
- **Pump terminal (`AA3-X4` on most F/VVM models; `X6` or `AA101-X10` on F1345/F1355):**
  - Pin 12: `+12 V` auxiliary power (`45–80 mA` nominal accessory rating per NIBE MODBUS 40 manual; always measure peak Wi-Fi draw during hardware bring-up).
  - Pin 9: `GND`
  - Pin 11: `RS485 A`
  - Pin 10: `RS485 B`
- **External enclosure:** Mount the RS485 bridge outside the grounded sheet-metal pump cabinet and isolate 230/400 V mains power before opening the front cover.

### Service Menu Activation & Coexistence

| Pump Series | Service Menu Path | Minimum Pump FW (Menu `3.1`) | Physical RMU 40 Coexistence |
|---|---|---|---|
| F370, F470, F730, F750, F1145, F1155, F1245, F1255 | `5.2` → **MODBUS 40 ON** | `> 3000` | Unconnected RMU channels **OFF**; an installed physical **RMU 40** (`0x19`) may remain active alongside HeatWhisper (`0x20`; max 2 accessories on `AA3-X4`). |
| F1345, F1355, SMO 40, VVM 225/310/320/325/500 | `5.2.4` → **MODBUS 40 ON** | `> 3000` | Same rule (`0x19` + `0x20`). |

### Framing, Checksum & Command Codes

- **Pump → Accessory frames (`0x5C`):** `[0x5C, 0x00, ADDR, CMD, LEN, DATA[0..LEN-1], CHK]`, where `CHK` is the XOR over bytes `[2 .. 2+LEN+2]`.
  - Any `0x5C` byte inside `DATA` is wire-escaped as `0x5C 0x5C` after checksum verification; the frame decoder verifies the raw wire checksum first and then unescapes `0x5C 0x5C` → `0x5C` (decrementing `LEN`).
  - Maximum accepted wire payload length is `128` bytes (broadcast `0x68` holds 20 × 4-byte register slots = `80` bytes).
- **HeatWhisper address:** responds strictly to accessory address `0x20` (`MODBUS40`); ignores other bus devices.
- **Commands on `0x20`:**
  - `0x68` / `0x6A` / `0x62`: pump data frames carrying `[addr_lo, addr_hi, val_lo, val_hi, ...]` pairs (raw 32-bit/16-bit values per active model map); reply with `0x06` ACK.
  - `0x69`: poll request slot — HeatWhisper replies with a single 6-byte priority or round-robin read (`0xC0 0x69 0x02 addr_lo addr_hi CHK`), or empty poll `C0 69 00 A9` when no registers are polled.
  - `0x6B`: write request slot — HeatWhisper replies with a 10-byte write (`0xC0 0x6B 0x06 addr_lo addr_hi val0..val3 CHK`) when permitted and outside the 60s per-register cooldown, else `0x06` ACK.
  - `0x6C`: write status response (`f[5] != 0` accepted → `WriteStatus::ACCEPTED`, `f[5] == 0` rejected → `WriteStatus::FAILED` + clears cooldown); reply `0x06` ACK.
  - `0x6D`: ASCII pump model announcement (e.g., `F750`, `VVM320`); reply `0x06` ACK.
  - `0xEE`: accessory version inquiry — reply `C0 EE 03 0A 00 01 26` (MODBUS 40 v10).
- **Unconnected probe sentinel:** Raw `0x8000` (`-32768` on `s16`) and `0x80` (`-128` on `s8`) decode to `NAN` (`Unavailable` in Home Assistant).

---

## Official Manufacturer Documentation

- NIBE MODBUS 40 Installer Manual (official PDF): <https://assetstore.nibe.se/hcms/v2.4/entity/document/23567/storage/MDIzNTY3LzAvbWFzdGVy/download/Installat%C3%B6rshandbok_Tillbeh%C3%B6r_MODBUS%2040_031725-10.pdf>
- NIBE Software / ModbusManager download portal: <https://www.nibe.eu/>

---

## Clean-Room License Hygiene & Map Validation Rule

- HeatWhisper's code and vendored register maps (`components/heatwhisper/models/*.json`, MIT license in [`components/heatwhisper/models/LICENSE`](../components/heatwhisper/models/LICENSE)) are strictly MIT-compatible.
- **Never copy code, headers, or register tables** from GPL-3.0 repositories (e.g., `yozik04/nibe`) or EPL-2.0 repositories (e.g., openHAB `NibeHeatPumpProtocol.java`) into HeatWhisper.
- To audit or update a NIBE register map against NIBE's official Windows **ModbusManager** export (`,csv`/`;`-separated or TSV), use [`scripts/diff_modbus_manager_csv.py`](../scripts/diff_modbus_manager_csv.py):

```bash
python3 scripts/diff_modbus_manager_csv.py /path/to/ModbusManagerExport.csv components/heatwhisper/models/F750.json
```
