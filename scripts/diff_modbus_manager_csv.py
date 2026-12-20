#!/usr/bin/env python3
"""Clean-room diff tool comparing a NIBE ModbusManager CSV/TSV export against a HeatWhisper model JSON."""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

EXPECTED_HEADERS = ("Title", "Info", "ID", "Unit", "Size", "Factor", "Min", "Max", "Default", "Mode")
VALID_SIZES = {"s8", "s16", "s32", "u8", "u16", "u32"}


def _norm_int(val: str) -> int:
    s = (val or "").strip()
    if not s or s == "-":
        return 0
    return int(float(s)) if "." in s else int(s)


def _norm_size(val: str) -> str:
    s = (val or "").strip().lower()
    if s in VALID_SIZES:
        return s
    mapping = {
        "signed8": "s8",
        "int8": "s8",
        "signed16": "s16",
        "int16": "s16",
        "signed32": "s32",
        "int32": "s32",
        "unsigned8": "u8",
        "uint8": "u8",
        "unsigned16": "u16",
        "uint16": "u16",
        "unsigned32": "u32",
        "uint32": "u32",
    }
    return mapping.get(s, s)


def _norm_mode(val: str) -> str:
    s = (val or "").strip().upper().replace(" ", "")
    if s in ("R/W", "RW", "W", "READ/WRITE", "READWRITE"):
        return "R/W"
    return "R"


def parse_modbus_manager_csv(csv_path: Path) -> dict[int, dict]:
    """Parse an official NIBE ModbusManager CSV/TSV export into register-indexed dicts."""
    raw_lines = csv_path.read_text(encoding="utf-8-sig").splitlines()
    header_idx = None
    delimiter = ";"
    for idx, line in enumerate(raw_lines):
        for delim in (";", "\t", ","):
            cols = [c.strip() for c in next(csv.reader([line], delimiter=delim))]
            if "ID" in cols and "Size" in cols and "Mode" in cols:
                header_idx = idx
                delimiter = delim
                break
        if header_idx is not None:
            break

    if header_idx is None:
        raise ValueError(f"Could not find ModbusManager header row (expected ID/Size/Mode columns) in {csv_path}")

    rows: dict[int, dict] = {}
    reader = csv.DictReader(raw_lines[header_idx:], delimiter=delimiter)
    for row in reader:
        norm = {k.strip(): (v or "").strip() for k, v in row.items() if k is not None}
        id_raw = norm.get("ID", "")
        if not id_raw.isdigit():
            continue
        addr = int(id_raw)
        rows[addr] = {
            "register": str(addr),
            "title": norm.get("Title", ""),
            "size": _norm_size(norm.get("Size", "")),
            "factor": _norm_int(norm.get("Factor", "1")) or 1,
            "min": _norm_int(norm.get("Min", "0")),
            "max": _norm_int(norm.get("Max", "0")),
            "mode": _norm_mode(norm.get("Mode", "R")),
        }
    return rows


def diff_export_against_json(csv_path: Path, json_path: Path) -> dict:
    """Compare a NIBE ModbusManager CSV export with a HeatWhisper model JSON."""
    csv_rows = parse_modbus_manager_csv(csv_path)
    json_list = json.loads(json_path.read_text(encoding="utf-8"))
    json_rows = {
        int(item["register"]): {
            "register": str(int(item["register"])),
            "title": item.get("titel", ""),
            "size": _norm_size(str(item.get("size", ""))),
            "factor": _norm_int(str(item.get("factor", 1))) or 1,
            "min": _norm_int(str(item.get("min", 0))),
            "max": _norm_int(str(item.get("max", 0))),
            "mode": _norm_mode(str(item.get("mode", "R"))),
        }
        for item in json_list
    }

    mismatches = []
    for addr in sorted(set(csv_rows) & set(json_rows)):
        c = csv_rows[addr]
        j = json_rows[addr]
        for field in ("size", "factor", "mode", "min", "max"):
            if c[field] != j[field]:
                mismatches.append({
                    "register": addr,
                    "field": field,
                    "json": j[field],
                    "csv": c[field],
                    "title": j["title"] or c["title"],
                })

    return {
        "json_path": str(json_path),
        "csv_path": str(csv_path),
        "csv_count": len(csv_rows),
        "json_count": len(json_rows),
        "mismatches": mismatches,
        "json_only": sorted(set(json_rows) - set(csv_rows)),
        "csv_only": sorted(set(csv_rows) - set(json_rows)),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("csv_path", type=Path, help="Path to official NIBE ModbusManager CSV/TSV export")
    ap.add_argument("json_path", type=Path, help="Path to HeatWhisper model JSON (e.g. components/heatwhisper/models/F750.json)")
    ap.add_argument("--json", action="store_true", help="Emit JSON summary to stdout")
    ap.add_argument("--fail-on-diff", action="store_true", help="Exit non-zero if mismatches or json_only registers exist")
    args = ap.parse_args(argv)

    result = diff_export_against_json(args.csv_path, args.json_path)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"Compared CSV ({result['csv_count']} regs) vs JSON ({result['json_count']} regs)")
        print(f"Field mismatches: {len(result['mismatches'])}")
        for m in result["mismatches"][:50]:
            print(f"  {m['register']} {m['field']}: json={m['json']!r} vs csv={m['csv']!r} ({m['title']})")
        print(f"JSON-only (potential dead registers): {len(result['json_only'])} -> {result['json_only'][:30]}")
        print(f"CSV-only (not in JSON): {len(result['csv_only'])} -> {result['csv_only'][:30]}")

    if args.fail_on_diff and (result["mismatches"] or result["json_only"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
