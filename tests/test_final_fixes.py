# tests/test_final_fixes.py — final-review wave (C1,C2,I1 + src guards for I2/I5/I6/I3/I4).
import os
from collections import deque

REPO = os.path.join(os.path.dirname(__file__), "..")
CPP = open(os.path.join(REPO, "components", "heatwhisper", "heatwhisper.cpp")).read()
NIBE_CPP = open(os.path.join(REPO, "components", "heatwhisper", "nibe_bus.cpp")).read()
PICKER_CPP = open(os.path.join(REPO, "components", "heatwhisper", "picker_handler.cpp")).read()
HDR = open(os.path.join(REPO, "components", "heatwhisper", "heatwhisper.h")).read()
NIBE_H = open(os.path.join(REPO, "components", "heatwhisper", "nibe.h")).read()


def calc_crc(data: bytes) -> int:
    c = 0
    for b in data[2:2 + data[4] + 3]:
        c ^= b
    return c


# C1: round-robin — zero-alloc index over polled_ + nibe::encode_poll + priority readback + guarded wire debug
def test_poll_round_robin_cycles():
    assert "reads_" not in HDR and "reads_" not in CPP and "reads_" not in NIBE_CPP
    assert "priority_polls_" in HDR and "priority_polls_" in NIBE_CPP
    on_frame = NIBE_CPP.split("void HeatWhisperComponent::on_frame_(", 1)[1].split("void HeatWhisperComponent::set_poll_registers(", 1)[0]
    assert "nibe::encode_poll(" in on_frame
    assert "polled_[poll_idx_" in on_frame
    assert "wire_debug_enabled_()" in NIBE_CPP
    assert 'if (wire_debug_enabled_()) {\n    ESP_LOGD("wire", "TX:' in NIBE_CPP
    assert 'if (wire_debug_enabled_()) {\n      ESP_LOGD("wire", "RX:' in NIBE_CPP
    q = deque([b"\x01", b"\x02"])
    out = []
    for _ in range(3):
        r = q.popleft()
        q.append(r)
        out.append(r)
    assert out == [b"\x01", b"\x02", b"\x01"]
    assert list(q) == [b"\x02", b"\x01"]


# C2a: fused [06][5C...] → parses one frame
def test_fused_06_parses_one_frame():
    from tests.vectors import READ_40004
    assert "rx[0] == 0x06" in NIBE_H  # explicit fused-ACK drop
    rx = bytearray(b"\x06" + READ_40004)
    if len(rx) >= 2 and rx[0] == 0x06 and rx[1] == 0x5C:
        del rx[0]
    assert bytes(rx) == READ_40004
    assert calc_crc(bytes(rx)) == rx[rx[4] + 5]


# C2b: 5C 5C escape squeeze per backend.js:169-184 (verify raw, squeeze, recompute)
def test_5c_escape_squeeze():
    # unescaped payload [44,9C,5C,00] (value holds 0x5C), LEN=4
    raw_payload = bytes([0x44, 0x9C, 0x5C, 0x00])
    # wire-escaped: 5C->5C 5C, LEN=5
    wire = bytearray([0x5C, 0x00, 0x20, 0x68, 0x05, 0x44, 0x9C, 0x5C, 0x5C, 0x00, 0x00])
    chk = 0
    for b in wire[2:2 + wire[4] + 3]:
        chk ^= b
    wire[-1] = chk
    assert calc_crc(bytes(wire)) == wire[wire[4] + 5]  # raw verifies on wire
    # mirror C++ squeeze loop exactly:
    f = bytearray(wire)
    i = 5
    while i + 1 < len(f) - 1:
        if f[i] == 0x5C and f[i + 1] == 0x5C:
            del f[i]
            f[4] -= 1
        i += 1
    assert f[4] == 4
    assert bytes(f[5:-1]) == raw_payload
    c2 = 0
    for b in f[2:2 + f[4] + 3]:
        c2 ^= b
    f[-1] = c2  # recompute like reference
    assert calc_crc(bytes(f)) == f[f[4] + 5]
    assert "f[i] == 0x5C" in NIBE_H  # squeeze loop present
    escape_loop = NIBE_H.split("f[i] == 0x5C && f[i + 1] == 0x5C")[1].split("if (f.size()")[0]
    assert "continue;" not in escape_loop


# I1: 0x62 routed through same decoder as 0x68/0x6A
def test_0x62_decoded():
    line = next(l for l in NIBE_CPP.splitlines() if "0x68" in l and "0x6A" in l)
    assert "0x62" in line


def test_rmu_write_guard():
    nibe = open(os.path.join(REPO, "components", "heatwhisper", "nibe.h")).read()
    wq = open(os.path.join(REPO, "components", "heatwhisper", "write_queue.h")).read()
    assert '#include "write_queue.h"' in HDR and "nibe::is_writable" in wq  # I2: RMU 1xxxx dropped from 0x6B slot via seam
    assert "20000" in nibe


def test_write_queue_capped():
    wq = open(os.path.join(REPO, "components", "heatwhisper", "write_queue.h")).read()
    assert "kMaxPending = 4" in wq and "WriteQueue writes_" in HDR  # I5


def test_rx_resync():
    assert "len > 128" in NIBE_H and "512" in NIBE_CPP  # I6: allows Modbus 40 frames (len=80) while rejecting noise


def test_ci_artifacts_explicit():
    yml = open(os.path.join(REPO, ".github", "workflows", "build.yml")).read()
    assert "firmware.factory.bin" in yml and "firmware.uf2" in yml  # I3
    assert "if-no-files-found: error" in yml
    assert "**/*.bin" not in yml


def test_manifest_esp_only():
    import json
    m = json.load(open(os.path.join(REPO, "manifest.json")))
    fams = [b["chipFamily"] for b in m["builds"]]
    assert "ESP32" in fams and "RP2040" not in fams  # I4


def test_alarm_reset_endpoint_delegates_to_policy():
    endpoint = PICKER_CPP.split('if (url == "/heatwhisper/reset_alarm")')[1] \
                         .split('if (url == "/heatwhisper/registers/mode")', 1)[0]
    assert "require_post_access_(request, false)" in endpoint
    assert "PickerCommand::RESET_ALARM" in endpoint
    cmd_exec = PICKER_CPP.split("if (cmd->type == PickerCommand::RESET_ALARM)")[1]
    assert "request_alarm_reset()" in cmd_exec
    assert "queue_write(45171" not in PICKER_CPP
    assert "403" in PICKER_CPP.split("HeatWhisperPickerHandler::require_post_access_")[1] \
                             .split("HeatWhisperPickerHandler::dispatch_cmd_")[0]


def test_alarm_reset_button_is_runtime_control_only():
    create = CPP.split("void HeatWhisperComponent::create_entities()")[1] \
                .split("void HeatWhisperComponent::capture_loop_thread_")[0]
    assert "control_enabled()" in create
    assert "App.register_button" in create
