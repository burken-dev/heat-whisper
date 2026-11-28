# tests/test_optimizer_contracts.py — pins optimizer entity IDs, units, ranges, and opt-in rules.
import json
import os
import re

from components.heatwhisper.registers import (
    DEFAULT_ENABLED,
    DEFAULT_SENSORS,
    TIER_STANDARD,
    register_tier,
)
from tests.test_catalog import _row

REPO = os.path.join(os.path.dirname(__file__), "..")
CAT_H = open(os.path.join(REPO, "components", "heatwhisper", "catalog.h"), encoding="utf-8").read()
CPP = open(os.path.join(REPO, "components", "heatwhisper", "heatwhisper.cpp"), encoding="utf-8").read()
HINTS = json.load(open(os.path.join(REPO, "components", "heatwhisper", "entity_hints.json"), encoding="utf-8"))
README = open(os.path.join(REPO, "README.md"), encoding="utf-8").read()


def _factory_names():
    block = CPP.split("HW_FACTORY_NAMES[] = {", 1)[1].split("};", 1)[0]
    return {int(a): name for a, name in re.findall(r"\{(\d+),\s*\"([^\"]+)\"\}", block)}


def _entity_id(domain, title):
    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
    return f"{domain}.heatwhisper_{slug}"


def test_effektguard_contract_matches_catalog_and_opt_in_rules():
    doc = open(os.path.join(REPO, "docs", "integrations", "effektguard.md"), encoding="utf-8").read()
    names = _factory_names()

    assert "pending" in doc and "verified" not in doc.lower()
    assert "Unlock Register Picker" in doc
    assert "NIBE Smart Control" in doc
    assert "Unavailable" in doc
    assert "EEPROM" in doc

    expected = (
        ("number", 47011, "number.heatwhisper_heat_offset_s1"),
        ("sensor", 40004, "sensor.heatwhisper_bt1_outdoor"),
        ("sensor", 40008, "sensor.heatwhisper_supply_temp_s1"),
        ("sensor", 40012, "sensor.heatwhisper_return_temp"),
        ("sensor", 40033, "sensor.heatwhisper_room_temp_s1"),
        ("sensor", 43005, "sensor.heatwhisper_degree_minutes"),
        ("select", 48132, "select.heatwhisper_temporary_lux"),
        ("sensor", 43084, "sensor.heatwhisper_electrical_addition_power"),
        ("sensor", 43086, "sensor.heatwhisper_operating_priority"),
    )
    for domain, addr, eid in expected:
        assert addr in DEFAULT_ENABLED
        assert _entity_id(domain, names[addr]) == eid
        assert eid in doc and str(addr) in doc

    r47011 = _row(CAT_H, "HW_MODEL_F750", 47011)
    assert (int(r47011[1]), int(r47011[4]), int(r47011[5])) == (1, -10, 10)
    assert register_tier(47011, "R/W") == TIER_STANDARD
    assert "-10..10" in doc

    assert 43005 not in DEFAULT_SENSORS  # requires explicit v2 writable opt-in even in CONTROL
    assert "Read-only sensor by default even in `CONTROL`" in doc

    assert HINTS["48132"]["type"] == "select"
    assert [opt[1] for opt in HINTS["48132"]["options"]] == ["Off", "3h", "6h", "12h", "One time"]

    # Default firmware entities stay read-only sensors unless saved selection opts in under CONTROL.
    create = CPP.split("void HeatWhisperComponent::create_entities()")[1] \
                .split("void HeatWhisperComponent::setup()")[0]
    assert "sel.set_ro_mask(~uint64_t{0});" in create
    assert "UNCLAIMED" in doc and "CLAIMED" in doc and "CONTROL" in doc


def test_energywizard_and_emhass_guides_and_readme_links():
    ew = open(os.path.join(REPO, "docs", "integrations", "energywizard.md"), encoding="utf-8").read()
    em = open(os.path.join(REPO, "docs", "integrations", "emhass.md"), encoding="utf-8").read()
    names = _factory_names()

    for doc in (ew, em):
        assert "pending" in doc
        assert "Unlock Register Picker" in doc
        assert "UNCLAIMED" in doc and "CLAIMED" in doc and "CONTROL" in doc
        assert "NIBE Smart Control" in doc
        assert "Unavailable" in doc
        assert "EEPROM" in doc

    for eid in (
        "number.heatwhisper_heat_offset_s1",
        "sensor.heatwhisper_bt1_outdoor",
        "sensor.heatwhisper_supply_temp_s1",
        "sensor.heatwhisper_return_temp",
        "sensor.heatwhisper_hot_water_top_bt7",
        "sensor.heatwhisper_degree_minutes",
        "select.heatwhisper_hot_water_comfort_mode",
    ):
        assert eid in ew

    for domain, addr in (
        ("number", 47011),
        ("select", 47041),
        ("switch", 47370),
        ("switch", 47371),
        ("switch", 47387),
        ("select", 48132),
        ("sensor", 40004),
        ("sensor", 40008),
        ("sensor", 40012),
        ("sensor", 43084),
        ("sensor", 43005),
    ):
        assert _entity_id(domain, names[addr]) in em

    assert "docs/integrations/effektguard.md" in README
    assert "docs/integrations/energywizard.md" in README
    assert "docs/integrations/emhass.md" in README
