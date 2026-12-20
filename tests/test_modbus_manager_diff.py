# tests/test_modbus_manager_diff.py — unit tests for clean-room ModbusManager CSV diff tool & doc hygiene.
import json
import os
import subprocess
import sys

REPO = os.path.join(os.path.dirname(__file__), "..")
SCRIPT = os.path.join(REPO, "scripts", "diff_modbus_manager_csv.py")


def test_clean_match_semicolon_csv_with_bom_and_preamble(tmp_path):
    csv_file = tmp_path / "export.csv"
    json_file = tmp_path / "model.json"
    csv_file.write_text(
        "\ufeffNIBE ModbusManager Export;F750\n"
        "Title;Info;ID;Unit;Size;Factor;Min;Max;Default;Mode\n"
        "BT1 Outdoor;Outdoor temp;40004;°C;s16;10;-500;500;0;R\n"
        "Heat Offset S1;Offset;47011;;s8;1;-10;10;0;R/W\n",
        encoding="utf-8",
    )
    json_file.write_text(json.dumps([
        {"register": "40004", "factor": 10, "size": "s16", "mode": "R", "titel": "BT1", "min": "-500", "max": "500"},
        {"register": "47011", "factor": 1, "size": "s8", "mode": "R/W", "titel": "Offset", "min": "-10", "max": "10"},
    ]), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, SCRIPT, str(csv_file), str(json_file), "--json", "--fail-on-diff"],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["mismatches"] == []
    assert data["json_only"] == []
    assert data["csv_only"] == []


def test_detects_mismatches_dead_registers_and_tsv(tmp_path):
    tsv_file = tmp_path / "export.tsv"
    json_file = tmp_path / "model.json"
    tsv_file.write_text(
        "Title\tInfo\tID\tUnit\tSize\tFactor\tMin\tMax\tDefault\tMode\n"
        "BT1 Outdoor\t\t40004\t°C\ts16\t10\t-500\t500\t0\tR\n"
        "Heat Offset S1\t\t47011\t\ts16\t1\t-10\t10\t0\tR\n"
        "Extra Reg\t\t47999\t\ts16\t1\t0\t100\t0\tR/W\n",
        encoding="utf-8",
    )
    json_file.write_text(json.dumps([
        {"register": "40004", "factor": 10, "size": "s16", "mode": "R", "titel": "BT1", "min": "-500", "max": "500"},
        {"register": "47011", "factor": 1, "size": "s8", "mode": "R/W", "titel": "Offset", "min": "-10", "max": "10"},
        {"register": "47208", "factor": 1, "size": "s16", "mode": "R/W", "titel": "Dead", "min": "0", "max": "100"},
    ]), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, SCRIPT, str(tsv_file), str(json_file), "--json", "--fail-on-diff"],
        capture_output=True, text=True,
    )
    assert proc.returncode == 1
    data = json.loads(proc.stdout)
    fields = {(m["register"], m["field"]) for m in data["mismatches"]}
    assert fields == {(47011, "size"), (47011, "mode")}
    assert data["json_only"] == [47208]
    assert data["csv_only"] == [47999]


def test_license_hygiene_and_archived_superpowers():
    assert not os.path.exists(os.path.join(REPO, "docs", "nibe-specs"))
    proto_doc = open(os.path.join(REPO, "docs", "protocol-references.md"), encoding="utf-8").read()
    assert "MIT" in proto_doc and "GPL-3.0" in proto_doc and "EPL-2.0" in proto_doc
    assert "5.2.4" in proto_doc and "> 3000" in proto_doc
    assert os.path.exists(os.path.join(REPO, "docs", "archive", "README.md"))
    archived_plans = os.listdir(os.path.join(REPO, "docs", "archive", "superpowers", "plans"))
    archived_specs = os.listdir(os.path.join(REPO, "docs", "archive", "superpowers", "specs"))
    assert len(archived_plans) >= 20
    assert len(archived_specs) >= 15
