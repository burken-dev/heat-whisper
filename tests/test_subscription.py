# tests/test_subscription.py
import os
REPO = os.path.join(os.path.dirname(__file__), "..")
HDR = open(os.path.join(REPO, "components", "heatwhisper", "heatwhisper.h")).read()

def test_disabled_path_removed():
    assert "set_register_enabled" not in HDR
    assert "is_enabled" not in HDR
    assert "disabled_" not in HDR

def test_ensure_polled_present():
    assert "ensure_polled" in HDR
REPO2 = os.path.join(os.path.dirname(__file__), "..")
COMP2 = os.path.join(REPO2, "components", "heatwhisper")
CPP = open(os.path.join(COMP2, "heatwhisper.cpp")).read()
ALL_CPPS = "".join(open(os.path.join(COMP2, f)).read()
                   for f in ("heatwhisper.cpp", "nibe_bus.cpp", "picker_handler.cpp", "ota_upload.cpp"))

def test_cpp_gates_present():
    assert "is_enabled" not in ALL_CPPS
    assert "disabled_" not in ALL_CPPS
    assert "ensure_polled" in ALL_CPPS

def test_number_control_still_queues_when_disabled():
    # spec §4: explicit user write is honored even if readbacks are suppressed;
    # control() must NOT consult the disabled set.
    body = CPP.split("HeatWhisperNumber::control")[1].split("}  // namespace")[0]
    assert "queue_write" in body
    assert "disabled_" not in body and "is_enabled" not in body
OLD_ENTITY_REGS = (40004, 40008, 40012, 40013, 40014, 40033,
                   43005, 43009, 43084, 43086, 45001,
                   47011, 47041, 47370, 47371, 47387, 48132)

def _base_text():
    return open(os.path.join(os.path.dirname(__file__), "..", "packages", "base.yaml")).read()

def _base_names_table():
    # HW_FACTORY_NAMES is the post-base.yaml name authority; extract addr->name.
    import re
    cpp = open(os.path.join(os.path.dirname(__file__), "..", "components", "heatwhisper", "heatwhisper.cpp")).read()
    block = cpp.split("HW_FACTORY_NAMES[] = {", 1)[1].split("};", 1)[0]
    return {int(a): n for a, n in re.findall(r"\{(\d+),\s*\"([^\"]+)\"\}", block)}

def test_base_yaml_has_no_static_entities():
    # Picker contract: per-register sensor/number/switch blocks live in
    # flash now; base.yaml keeps only infra + the model text_sensor.
    base = _base_text()
    assert "platform: heatwhisper" not in base
    assert "set_register_enabled(" not in base
    assert "on_boot" not in base
    assert "RESTORE_DEFAULT_ON" not in base
    assert "Heat Pump Model" in base
    assert "picked at runtime" in base

def test_fallback_metadata_uses_only_default_sensor_subset():
    from components.heatwhisper.registers import generate_catalog_header
    hdr = generate_catalog_header({}, {})
    block = hdr.split("HW_FALLBACK_META[] = {", 1)[1].split("};", 1)[0]
    import re
    addrs = [int(a) for a in re.findall(r"\{(\d+),", block)]
    assert addrs == [40004, 40008, 40012, 40013, 40014, 40033,
                     43009, 43084, 43086, 45001]


def test_factory_covers_old_entity_set():
    # Factory defaults must cover the optimizer-ready 17-register set in
    # ascending address order (required by std::lower_bound in base_name_for).
    from components.heatwhisper.registers import DEFAULT_ENABLED
    table = _base_names_table()
    assert list(table.keys()) == sorted(table.keys())
    assert sorted(table) == sorted(OLD_ENTITY_REGS)
    assert sorted(table) == sorted(DEFAULT_ENABLED)
    assert len(set(table.values())) == len(table)
    # ponytail: hardcoded snapshot of the 17 factory names; catches silent renames.
    EXPECTED_BASE_NAMES = [
        "BT1 Outdoor", "Supply Temp S1", "Return Temp",
        "Hot Water Top BT7", "Hot Water BT6", "Room Temp S1",
        "Degree Minutes", "Calculated Supply",
        "Electrical Addition Power", "Operating Priority", "Alarm",
        "Heat Offset S1", "Hot Water Comfort Mode",
        "Allow Additive Heating", "Allow Heating",
        "Hot Water Production", "Temporary Lux",
    ]
    assert sorted(table.values()) == sorted(EXPECTED_BASE_NAMES)
