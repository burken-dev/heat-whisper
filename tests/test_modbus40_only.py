# tests/test_modbus40_only.py — NIBE bus emulates MODBUS40 (0x20) only; no RMU.
import os
REPO = os.path.join(os.path.dirname(__file__), "..")
COMP = os.path.join(REPO, "components", "heatwhisper")
CPP_FILES = [os.path.join(COMP, f) for f in ("heatwhisper.cpp", "nibe_bus.cpp", "picker_handler.cpp", "ota_upload.cpp")]
NIBE_CPP = os.path.join(COMP, "nibe_bus.cpp")
PICKER_CPP = os.path.join(COMP, "picker_handler.cpp")
PICKER_HTML = os.path.join(COMP, "picker.html")
HDR = os.path.join(COMP, "heatwhisper.h")
PICKER_H = os.path.join(COMP, "picker.h")
NIBE_H = os.path.join(COMP, "nibe.h")


def _read(p):
    with open(p) as fh:
        return fh.read()


def test_no_rmu_slot_concept():
    blob = "".join(_read(p) for p in [*CPP_FILES, HDR, PICKER_H])
    assert "HeatWhisperPeer" not in blob
    assert "load_peer" not in blob and "save_peer" not in blob
    assert "apply_runtime_peer_" not in blob
    assert "build_rmu63" not in blob
    on_frame = _read(NIBE_CPP).split("void HeatWhisperComponent::on_frame_")[1].split("void HeatWhisperComponent::set_poll_registers")[0]
    assert "0x60" not in on_frame


def test_modbus40_address_constant_and_members():
    hdr = _read(HDR)
    assert "kModbus40Addr" in hdr
    assert "modbus_addr_" not in hdr
    assert "modbus40_seen" in hdr
    assert "peer_" not in hdr


def test_no_rmu_selector_in_picker():
    src = _read(PICKER_CPP) + _read(PICKER_HTML)
    assert "RMU slot" not in src and "BT50" not in src
    assert 'modbus40_seen' in _read(PICKER_CPP)
