# tests/test_nibe_replay.py — NIBE fixture schema validation and frame replay tests.
import glob
import json
import os

REPO = os.path.join(os.path.dirname(__file__), "..")
FIXTURE_DIR = os.path.join(REPO, "tests", "fixtures", "nibe")
COMPAT_DOC = os.path.join(REPO, "docs", "nibe-compatibility.md")


def _fixtures():
    return sorted(glob.glob(os.path.join(FIXTURE_DIR, "*.json")))


def test_compatibility_matrix_keeps_pending_until_hardware_evidence():
    assert os.path.exists(os.path.join(FIXTURE_DIR, "README.md"))
    assert os.path.exists(COMPAT_DOC)
    doc = open(COMPAT_DOC, encoding="utf-8").read()
    for col in ("Model / Controller", "Pump Firmware", "Board", "HeatWhisper Version",
                "Read Status", "Write Status", "Evidence", "Tester / Date"):
        assert col in doc
    for line in doc.splitlines():
        if line.startswith("| `F750`") or line.startswith("| `F1255`"):
            assert "pending" in line and "verified" not in line.lower()


def test_fixture_schemas_are_strictly_labeled():
    files = _fixtures()
    assert files, "expected at least one fixture under tests/fixtures/nibe"
    for path in files:
        data = json.load(open(path, encoding="utf-8"))
        origin = data.get("origin")
        assert origin in ("synthetic", "hardware"), f"{path}: invalid origin {origin!r}"
        for key in ("model", "board", "pump_firmware", "heatwhisper_version"):
            assert data.get(key), f"{path}: missing required key {key}"
        if origin == "synthetic":
            assert data.get("synthetic") is True, f"{path}: synthetic fixture must set synthetic: true"
        else:
            assert data.get("synthetic") is not True, f"{path}: hardware fixture cannot set synthetic: true"
            assert data.get("capture_date") and data.get("tester"), f"{path}: hardware fixture needs capture_date and tester"

        frames = data.get("frames")
        assert isinstance(frames, list) and frames, f"{path}: frames must be non-empty list"
        for frame in frames:
            assert frame.get("direction") in ("pump_to_bridge", "bridge_to_pump")
            raw_bytes = bytes.fromhex(frame["raw"])
            assert raw_bytes
            assert isinstance(frame.get("expected"), dict)
