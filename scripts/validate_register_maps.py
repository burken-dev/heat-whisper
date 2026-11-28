#!/usr/bin/env python3
"""Deterministic validator for vendored HeatWhisper register JSON maps."""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "components", "heatwhisper"))
from registers import (  # noqa: E402
    DEVICE_CLASS_FOR_UNIT,
    SIZE_CODES,
    _FC_ALLOWED,
    _WO_CODES,
    _meta_fields,
)

ALLOWED_NON_HA_UNITS = frozenset({
    "", "%", "1", "1/min", "GM", "Min", "Months", "bar(g)", "dagar", "days",
    "hour", "hrs", "l/h", "l/m", "l/min", "m3/h", "mins", "n/a", "rpm",
    "sec", "seconds", "secs", "step",
})
ALLOWED_UNITS = frozenset(DEVICE_CLASS_FOR_UNIT) | ALLOWED_NON_HA_UNITS


def _strict_int(val, field, *, required=False, non_zero=False):
    if val is None or (isinstance(val, str) and val.strip() == ""):
        if required:
            return None, f"missing integer {field}"
        return 0, None
    if isinstance(val, bool):
        return None, f"invalid boolean for {field}"
    if isinstance(val, int):
        n = val
    elif isinstance(val, str):
        s = val.strip()
        try:
            n = int(s, 10)
        except ValueError:
            return None, f"non-integer {field} {val!r}"
    else:
        return None, f"non-integer {field} {val!r}"
    if non_zero and n == 0:
        return None, f"{field} must be non-zero"
    return n, None


def validate_map_file(path, hints):
    name = os.path.basename(path)
    errors = []
    try:
        with open(path, encoding="utf-8") as fh:
            rows = json.load(fh)
    except Exception as exc:
        return [f"{name}: register -: invalid JSON: {exc}"]

    if not isinstance(rows, list) or not rows:
        return [f"{name}: register -: top-level JSON must be a non-empty list"]

    seen = {}
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            errors.append(f"{name}: register #{idx}: entry must be an object")
            continue

        raw_addr = row.get("register")
        addr_label = str(raw_addr) if raw_addr not in (None, "") else f"#{idx}"
        for req in ("register", "factor", "size", "mode"):
            if req not in row or row[req] in (None, ""):
                errors.append(f"{name}: register {addr_label}: missing required field '{req}'")

        addr, addr_err = _strict_int(raw_addr, "register", required=True)
        if addr_err:
            errors.append(f"{name}: register {addr_label}: {addr_err}")
            addr = None
        elif addr < 0 or addr > 65535:
            errors.append(f"{name}: register {addr_label}: register out of 0..65535 range ({addr})")
            addr = None

        if not row.get("titel"):
            errors.append(f"{name}: register {addr_label}: missing non-empty 'titel'")

        size = row.get("size")
        if size not in SIZE_CODES:
            errors.append(f"{name}: register {addr_label}: invalid size {size!r}")

        mode = row.get("mode")
        if mode not in ("R", "R/W"):
            errors.append(f"{name}: register {addr_label}: invalid mode {mode!r}")

        fc_raw = row.get("mb_fc", 3)
        fc, fc_err = _strict_int(fc_raw, "mb_fc", required=True)
        if fc_err or fc not in _FC_ALLOWED:
            errors.append(f"{name}: register {addr_label}: invalid mb_fc {fc_raw!r}")

        wo_raw = row.get("word_order", "ABCD")
        if not isinstance(wo_raw, str) or wo_raw.upper() not in _WO_CODES:
            errors.append(f"{name}: register {addr_label}: invalid word_order {wo_raw!r}")

        _, factor_err = _strict_int(row.get("factor"), "factor", required=True, non_zero=True)
        if factor_err:
            errors.append(f"{name}: register {addr_label}: {factor_err}")

        lo, lo_err = _strict_int(row.get("min"), "min", required=False)
        if lo_err:
            errors.append(f"{name}: register {addr_label}: {lo_err}")
        hi, hi_err = _strict_int(row.get("max"), "max", required=False)
        if hi_err:
            errors.append(f"{name}: register {addr_label}: {hi_err}")
        if lo_err is None and hi_err is None and (lo != 0 or hi != 0) and lo > hi:
            errors.append(f"{name}: register {addr_label}: min ({lo}) > max ({hi})")

        unit = row.get("unit", "")
        if not isinstance(unit, str):
            errors.append(f"{name}: register {addr_label}: non-string unit {unit!r}")
        else:
            if "\ufffd" in unit or "º" in unit:
                errors.append(f"{name}: register {addr_label}: mojibake in unit {unit!r}")
            elif unit != unit.strip():
                errors.append(f"{name}: register {addr_label}: leading/trailing whitespace in unit {unit!r}")
            elif unit not in ALLOWED_UNITS:
                errors.append(f"{name}: register {addr_label}: unknown unit {unit!r}")

        if addr is not None and not errors:
            try:
                ident = _meta_fields(row, hints, None)
            except Exception as exc:
                errors.append(f"{name}: register {addr_label}: metadata error: {exc}")
                continue
            prev = seen.get(addr)
            if prev is not None and prev != ident:
                errors.append(f"{name}: register {addr_label}: duplicate register with conflicting metadata")
            seen[addr] = ident
        elif addr is not None and size in SIZE_CODES and mode in ("R", "R/W") and factor_err is None:
            ident = (
                addr,
                int(str(row["factor"]).strip()),
                size,
                mode,
                row.get("min", ""),
                row.get("max", ""),
                fc,
                str(wo_raw).upper(),
                row.get("unit", ""),
                row.get("titel", ""),
            )
            prev = seen.get(addr)
            if prev is not None and prev != ident:
                errors.append(f"{name}: register {addr_label}: duplicate register with conflicting metadata")
            seen[addr] = ident

    return errors


def validate_directory(models_dir, hints_path=None):
    if hints_path is None:
        hints_path = os.path.join(REPO, "components", "heatwhisper", "entity_hints.json")
    hints = json.load(open(hints_path, encoding="utf-8")) if os.path.exists(hints_path) else {}
    files = sorted(
        os.path.join(models_dir, f)
        for f in os.listdir(models_dir)
        if f.endswith(".json")
    )
    if not files:
        return [f"{models_dir}: register -: no JSON register maps found"]
    errors = []
    for path in files:
        errors.extend(validate_map_file(path, hints))
    return errors


def main(argv=None):
    args = argv if argv is not None else sys.argv[1:]
    models_dir = args[0] if args else os.path.join(REPO, "components", "heatwhisper", "models")
    errors = validate_directory(models_dir)
    if errors:
        for err in errors:
            print(err, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
