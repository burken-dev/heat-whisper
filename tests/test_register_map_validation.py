# tests/test_register_map_validation.py — deterministic register map validator tests.
import json
import os
import subprocess
import sys

import pytest

REPO = os.path.join(os.path.dirname(__file__), "..")
SCRIPT = os.path.join(REPO, "scripts", "validate_register_maps.py")
MODELS_DIR = os.path.join(REPO, "components", "heatwhisper", "models")


def _run_validator(models_dir):
    return subprocess.run(
        [sys.executable, SCRIPT, str(models_dir)],
        capture_output=True,
        text=True,
        check=False,
    )


def _valid_row(**overrides):
    row = {
        "register": "40004",
        "factor": 10,
        "size": "s16",
        "mode": "R",
        "titel": "BT1 Outdoor",
        "unit": "°C",
        "min": "-500",
        "max": "500",
        "mb_fc": 3,
        "word_order": "ABCD",
    }
    row.update(overrides)
    return row


def test_shipped_register_maps_and_provenance_pass():
    proc = _run_validator(MODELS_DIR)
    assert proc.returncode == 0, proc.stderr
    prov = open(os.path.join(MODELS_DIR, "PROVENANCE.md"), encoding="utf-8").read()
    for fname in sorted(os.listdir(MODELS_DIR)):
        if fname.endswith(".json"):
            assert fname[:-5] in prov, f"{fname[:-5]} missing from PROVENANCE.md"


def test_validator_accepts_valid_synthetic_map(tmp_path):
    p = tmp_path / "Valid.json"
    p.write_text(json.dumps([_valid_row(), _valid_row(register="47011", mode="R/W", min="-10", max="10", factor=1, unit="")]))
    proc = _run_validator(tmp_path)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("bad_rows,needle", [
    ([_valid_row(register="")], "missing required field 'register'"),
    ([_valid_row(factor="")], "missing required field 'factor'"),
    ([_valid_row(size="")], "missing required field 'size'"),
    ([_valid_row(mode="")], "missing required field 'mode'"),
    ([_valid_row(), _valid_row(titel="Changed Title")], "conflicting metadata"),
    ([_valid_row(size="f32")], "invalid size"),
    ([_valid_row(mode="W")], "invalid mode"),
    ([_valid_row(mb_fc=6)], "invalid mb_fc"),
    ([_valid_row(word_order="DCBA")], "invalid word_order"),
    ([_valid_row(factor="1.5")], "non-integer factor"),
    ([_valid_row(min="-29.9")], "non-integer min"),
    ([_valid_row(max="99.9")], "non-integer max"),
    ([_valid_row(min="50", max="10")], "min (50) > max (10)"),
    ([_valid_row(unit="\ufffdC")], "mojibake"),
    ([_valid_row(unit="ºC")], "mojibake"),
    ([_valid_row(unit=" ")], "whitespace"),
    ([_valid_row(unit="furlongs")], "unknown unit"),
    ([_valid_row(register="-1")], "0..65535"),
    ([_valid_row(register="65536")], "0..65535"),
])
def test_validator_rejects_malformed_maps(tmp_path, bad_rows, needle):
    p = tmp_path / "Bad.json"
    p.write_text(json.dumps(bad_rows), encoding="utf-8")
    proc = _run_validator(tmp_path)
    assert proc.returncode == 1, f"expected rejection for {needle}"
    assert "Bad.json: register " in proc.stderr
    assert needle in proc.stderr
