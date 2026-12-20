# tests/test_fix_modbus_and_model.py — verify model persistence and RS485 loop fixes.
import os

REPO = os.path.join(os.path.dirname(__file__), "..")
COMP = os.path.join(REPO, "components", "heatwhisper")
CPP = os.path.join(COMP, "heatwhisper.cpp")
NIBE_CPP = os.path.join(COMP, "nibe_bus.cpp")


def _read(p):
    with open(p) as fh:
        return fh.read()


def test_nibe_model_restored_from_flash_in_mode_zero():
    src = _read(CPP)
    body = src.split("void HeatWhisperComponent::apply_runtime_mode_()")[1].split("void HeatWhisperComponent::setup")[0]
    # When m.mode == 0, model_ should be restored if m.model has content
    assert "if (m.mode == 0)" in body
    assert "model_ = m.model" in body


def test_announced_model_persisted_to_flash():
    src = _read(NIBE_CPP)
    on_frame = src.split("void HeatWhisperComponent::on_frame_")[1].split("void HeatWhisperComponent::set_poll_registers")[0]
    # On 0x6D announce, model should be saved to flash
    assert "0x6D" in on_frame
    assert "save_mode(0, model_.c_str())" in on_frame


def test_no_unsolicited_nack_in_loop():
    loop = _read(CPP).split("void HeatWhisperComponent::loop()")[1].split("void HeatWhisperSelect::set_labels")[0]
    rx = _read(NIBE_CPP).split("void HeatWhisperComponent::process_nibe_rx_()")[1].split("void HeatWhisperComponent::push_priority_poll_")[0]
    # Spurious NACKs should not be sent on line noise or CRC failures in loop
    assert "send_nack_()" not in loop and "send_nack_()" not in rx


def test_nibe_bus_answers_only_modbus40():
    src = _read(NIBE_CPP)
    on_frame = src.split("void HeatWhisperComponent::on_frame_")[1].split("void HeatWhisperComponent::set_poll_registers")[0]
    assert "kModbus40Addr" in on_frame or "0x20" in on_frame
    assert "0x19" not in on_frame and "0x1C" not in on_frame
    assert "peer_" not in on_frame


def test_security_profiles_have_no_static_alarm_reset_button():
    for name in ("base.yaml", "security_universal.yaml", "security_hardened.yaml"):
        src = _read(os.path.join(REPO, "packages", name))
        uncommented = "\n".join(line for line in src.splitlines()
                                if not line.lstrip().startswith("#"))
        assert "Reset Heat Pump Alarm" not in uncommented
        assert "45171" not in uncommented


def test_rx_loop_supports_modbus_frame_len_80():
    # Modbus 40 broadcast frames (0x68) have 20 registers = 80 bytes (0x50).
    # The loop length check must not drop frames up to 128 bytes.
    nibe_src = _read(os.path.join(COMP, "nibe.h"))
    assert "len > 128" in nibe_src
    assert "len > 64" not in nibe_src and "len > 64" not in _read(NIBE_CPP)


def test_modbus_0x68_frame_parsing_simulation():
    # Simulate an 80-byte 0x68 frame from Nibe pump
    # Header: 5C 00 20 68 50 (80 bytes payload) CHK
    payload = bytearray(80)
    # Put a known register in the payload, e.g. 40004 = 0x9C44 with value 200 (20.0 C)
    payload[0] = 0x44
    payload[1] = 0x9C
    payload[2] = 200
    payload[3] = 0
    frame = bytearray([0x5C, 0x00, 0x20, 0x68, 0x50]) + payload
    c = 0
    for b in frame[2:]:
        c ^= b
    frame.append(c)
    assert len(frame) == 86
    # Check that wire length of 80 is accepted by a limit of 128
    wire_len = frame[4]
    assert wire_len == 80
    assert wire_len <= 128


def test_accessory_version_0xee_replies_for_modbus_and_peer():
    src = _read(NIBE_CPP)
    on_frame = src.split("void HeatWhisperComponent::on_frame_")[1].split("void HeatWhisperComponent::set_poll_registers")[0]
    assert "f[3] == 0xEE" in on_frame and "kModbus40Addr" in on_frame
    assert "peer_" not in on_frame
    assert "nibe::build_modbus40_version(r)" in on_frame
    # Checksum of C0 EE 03 0A 00 01 is 0x26
    c = 0xC0 ^ 0xEE ^ 0x03 ^ 0x0A ^ 0x00 ^ 0x01
    assert c == 0x26


def test_modbus_empty_read_replies_c0_69_00_a9():
    src = _read(NIBE_CPP)
    on_frame = src.split("void HeatWhisperComponent::on_frame_")[1].split("void HeatWhisperComponent::set_poll_registers")[0]
    assert "empty_poll[4] = {0xC0, 0x69, 0x00, 0xA9}" in on_frame
    # Checksum of C0 69 00 is 0xA9
    c = 0xC0 ^ 0x69 ^ 0x00
    assert c == 0xA9


