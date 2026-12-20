# tests/test_catalog.py — per-model catalog contract: no global metadata merge,
# model-scoped HwMeta arrays, read-only fallback, conflict rejection.
import json
import os
import re

import pytest

from components.heatwhisper.registers import (
    DEFAULT_ENABLED, DEFAULT_SENSORS, MAX_SELECTION, NIBE_STABLE_MODELS,
    TIER_ADVANCED, TIER_RO, generate_catalog_header, normalize_model,
)

TDIR = os.path.join(os.path.dirname(__file__), "..", "components", "heatwhisper")
COMPILED_NIBE_MODELS = [
    "F1145", "F1155", "F1245", "F1255", "F1345", "F1355",
    "F370", "F470", "F730", "F750",
    "VVM225", "VVM310", "VVM320", "VVM325", "VVM500",
]
REFERENCE_ONLY_MODELS = ["SMO40"]

# One HwMeta row: {addr,factor,size,rw,min,max,title_idx,unit_idx,dc,uom,sc,hint_kind,opts_idx}
ROW_RE = re.compile(
    r'\{(\d+),(-?\d+),(\d+),(\d+),(-?\d+),(-?\d+),'
    r'(\d+),(\d+),(\d+),(\d+),(\d+),(-?\d+),(\d+)\}')


def _array(hdr, name):
    return hdr.split(name + "[] = {", 1)[1].split("};", 1)[0]


def _rows(hdr, name):
    if name == "HW_FALLBACK_META":
        return [m.groups() for m in ROW_RE.finditer(_array(hdr, name))]
    pool = [m.groups() for m in ROW_RE.finditer(_array(hdr, "HW_META_POOL"))]
    idxs = [int(x) for x in _array(hdr, name).split(",") if x.strip()]
    return [pool[i] for i in idxs]


def _row(hdr, name, addr):
    for r in _rows(hdr, name):
        if int(r[0]) == addr:
            return r
    raise AssertionError(f"register {addr} not found in {name}")


def _strings(hdr):
    block = _array(hdr, "HW_STRINGS")
    return [json.loads(f'"{s}"') for s in re.findall(r'"((?:[^"\\]|\\.)*)"', block)]


def _text(hdr, row, field):
    return _strings(hdr)[int(row[field])]


def _real_models():
    mdir = os.path.join(TDIR, "models")
    return {f[:-5]: json.load(open(os.path.join(mdir, f)))
            for f in sorted(os.listdir(mdir)) if f.endswith(".json")}


@pytest.fixture(scope="module")
def real_hdr():
    hints = json.load(open(os.path.join(TDIR, "entity_hints.json")))
    return generate_catalog_header(_real_models(), hints)


def test_normalize_model():
    assert normalize_model("F750-42") == "F75042"
    assert normalize_model("f750") == "F750"
    assert normalize_model("") == ""


def test_default_catalog_has_exact_nibe_model_list():
    assert list(NIBE_STABLE_MODELS) == sorted(COMPILED_NIBE_MODELS)
    hdr = open(os.path.join(TDIR, "catalog.h")).read()
    block = hdr.split("HW_MODELS[] = {", 1)[1].split("};", 1)[0]
    names = re.findall(r'\{"([^"]+)",HW_MODEL_', block)
    assert names == sorted(COMPILED_NIBE_MODELS)
    assert "HW_MODELS_N = 15" in hdr
    for name in COMPILED_NIBE_MODELS:
        want = normalize_model(name)
        assert f'{{"{name}",HW_MODEL_{want},' in block
        assert re.search(rf'\{{"{re.escape(name)}",HW_MODEL_{want},\d+,1\}}', block)


def test_reference_models_remain_on_disk():
    mdir = os.path.join(TDIR, "models")
    files = {f[:-5] for f in os.listdir(mdir) if f.endswith(".json")}
    assert files == set(COMPILED_NIBE_MODELS) | set(REFERENCE_ONLY_MODELS)


def test_catalog_compacts_strings_into_shared_pool():
    models = {"F750": [
        {"register": "40004", "factor": 10, "size": "s16", "mode": "R",
         "titel": "BT1 Outdoor", "unit": "°C", "min": "-500", "max": "500"}]}
    hdr = generate_catalog_header(models, {})
    assert "HW_STRINGS[]" in hdr
    assert "HW_META_POOL[]" in hdr
    assert "uint16_t title_idx; uint16_t unit_idx;" in hdr
    assert "uint16_t opts_idx;" in hdr
    block = hdr.split("HW_MODEL_F750[] = {", 1)[1].split("};", 1)[0]
    assert '"BT1 Outdoor"' not in block
    assert re.fullmatch(r"\d+(,\d+)*", block)
    pool = hdr.split("HW_META_POOL[] = {", 1)[1].split("};", 1)[0]
    assert re.search(r"\{40004,10,3,0,-500,500,\d+,\d+,", pool)


def test_f750_40018_is_readonly_hot_gas(real_hdr):
    r = _row(real_hdr, "HW_MODEL_F750", 40018)
    assert int(r[3]) == TIER_RO
    assert _text(real_hdr, r, 6) == "EB100-EP14-BT14 Hot Gas Temp"


def test_per_model_40018_scope_isolation():
    models = {
        "F750": [{"register": "40018", "factor": 10, "size": "s16", "mode": "R",
                  "titel": "EB100-EP14-BT14 Hot Gas Temp", "unit": "°C"}],
        "OTHER": [{"register": "40018", "factor": 10, "size": "s16", "mode": "R/W",
                   "titel": "Degree Minutes", "unit": "GM", "min": "-30000", "max": "30000"}],
    }
    hdr = generate_catalog_header(models, {})
    r_f750 = _row(hdr, "HW_MODEL_F750", 40018)
    r_other = _row(hdr, "HW_MODEL_OTHER", 40018)
    assert int(r_f750[3]) == TIER_RO
    assert _text(hdr, r_f750, 6) == "EB100-EP14-BT14 Hot Gas Temp"
    assert int(r_other[3]) == TIER_ADVANCED
    assert _text(hdr, r_other, 7) == "GM"
    assert (int(r_other[1]), int(r_other[2]), int(r_other[4]), int(r_other[5])) == (10, 3, -30000, 30000)


def test_f1345_40011_keeps_own_readonly_s16(real_hdr):
    r = _row(real_hdr, "HW_MODEL_F1345", 40011)
    assert int(r[3]) == TIER_RO
    assert (int(r[1]), int(r[2])) == (10, 3)
    assert _text(real_hdr, r, 6) == "EB100-EP15-BT3 Return temp"


def test_no_global_meta_table(real_hdr):
    for gone in ("HW_META[]", "HW_META_N", "HW_TITLES", "HW_STRS", "HW_HINTS"):
        assert gone not in real_hdr, f"global {gone} must not survive per-model emission"


def test_fallback_meta_all_readonly(real_hdr):
    rows = _rows(real_hdr, "HW_FALLBACK_META")
    assert rows, "HW_FALLBACK_META missing"
    assert all(int(r[3]) == TIER_RO for r in rows)
    assert [int(r[0]) for r in rows] == sorted(DEFAULT_SENSORS)
    assert f"HW_FALLBACK_META_N = {len(DEFAULT_SENSORS)}" in real_hdr
    # decode fields come from the documented F1145 reference, not a cross-model merge
    r = _row(real_hdr, "HW_FALLBACK_META", 43009)
    assert (int(r[1]), int(r[2]), int(r[4]), int(r[5])) == (10, 3, 0, 0)
    r = _row(real_hdr, "HW_FALLBACK_META", 40004)
    assert _text(real_hdr, r, 6) == "BT1 Outdoor Temperature"


def test_fallback_without_reference_model_stays_conservative():
    hdr = generate_catalog_header({"X": [{"register": "40004", "factor": 10, "size": "s16",
                                          "mode": "R", "titel": "T", "unit": "°C"}]}, {})
    rows = _rows(hdr, "HW_FALLBACK_META")
    assert [int(r[0]) for r in rows] == sorted(DEFAULT_SENSORS)
    assert all(int(r[3]) == TIER_RO for r in rows)
    r = _row(hdr, "HW_FALLBACK_META", 40004)
    assert tuple(int(v) for v in r[:6]) == (40004, 1, 3, 0, 0, 0)
    assert _text(hdr, r, 6) == "Register 40004"
    assert _text(hdr, r, 7) == "" and _text(hdr, r, 12) == ""


def test_conflicting_rows_same_model_raise():
    base = {"register": "40018", "factor": 10, "size": "s16", "mode": "R",
            "titel": "Hot Gas Temp", "unit": "°C", "min": "0", "max": "0"}
    models = {"M": [base, dict(base, mode="R/W", titel="Degree Minutes")]}
    with pytest.raises(ValueError):
        generate_catalog_header(models, {})


def test_identical_duplicate_rows_dedupe():
    base = {"register": "40018", "factor": 10, "size": "s16", "mode": "R",
            "titel": "Hot Gas Temp", "unit": "°C", "min": "0", "max": "0"}
    hdr = generate_catalog_header({"M": [base, dict(base)], "SMO40": [base], "F750": [base]}, {})
    assert len(_rows(hdr, "HW_MODEL_M")) == 1
    assert '{"M",HW_MODEL_M,1,0}' in hdr
    assert '{"SMO40",HW_MODEL_SMO40,1,0}' in hdr
    assert '{"F750",HW_MODEL_F750,1,1}' in hdr
    assert "HW_META_POOL_N = 1" in hdr


def test_model_rows_sorted_by_address(real_hdr):
    for name in ("HW_MODEL_F750", "HW_MODEL_SMO40", "HW_MODEL_F1345"):
        addrs = [int(r[0]) for r in _rows(real_hdr, name)]
        assert addrs == sorted(set(addrs))


def test_hint_metadata_lives_in_model_rows(real_hdr):
    r = _row(real_hdr, "HW_MODEL_F750", 47041)
    assert int(r[11]) == 3 and _text(real_hdr, r, 12) == "0:Eco;1:Normal;2:Luxury;4:Smart"
    assert int(_row(real_hdr, "HW_MODEL_F750", 47371)[11]) == 2
    r = _row(real_hdr, "HW_MODEL_F750", 40004)
    assert int(r[11]) == -1 and _text(real_hdr, r, 12) == ""


def test_generate_catalog_header_layout():
    models = {"F750": [
        {"register": "40004", "factor": 10, "size": "s16", "mode": "R",
         "titel": "BT1 Outdoor Temperature", "unit": "°C", "min": "-500", "max": "500"},
        {"register": "47041", "factor": 1, "size": "u8", "mode": "R/W",
         "titel": "Comfort", "unit": "", "min": "0", "max": "4"}]}
    hints = {"47041": {"type": "select", "options": [[0, "Eco"], [1, "Normal"]]},
             "47371": {"type": "switch"}}
    hdr = generate_catalog_header(models, hints)
    assert "HW_MODEL_F750" in hdr and "HW_MODELS" in hdr
    assert "HW_DEFAULTS" in hdr and "HW_MAX_SELECTION = 50" in hdr
    assert "struct HwModel { const char *name; const uint16_t *meta_idx; uint16_t meta_n; uint8_t stable; };" in hdr
    assert '{"F750",HW_MODEL_F750,2,1}' in hdr
    r = _row(hdr, "HW_MODEL_F750", 40004)
    assert tuple(int(v) for v in r[:6]) == (40004, 10, 3, 0, -500, 500)
    assert _text(hdr, r, 6) == "BT1 Outdoor Temperature"
    assert _text(hdr, r, 7) == "°C"
    assert "0:Eco;1:Normal" in hdr


def test_generate_catalog_header_unknown_size_falls_back_to_s16():
    models = {"SMO40": [
        {"register": "31561", "factor": "1", "size": "", "mode": "R",
         "titel": "Datum periodisk varmvatten", "unit": "", "min": "", "max": ""}]}
    hdr = generate_catalog_header(models, {})
    assert "{31561,1,3,0,0,0," in hdr
    assert '{"SMO40",HW_MODEL_SMO40,1,0}' in hdr


def test_experimental_16_model_catalog_keeps_stable_flags_and_per_model_scopes(real_hdr):
    assert "HW_MODELS_N = 16" in real_hdr
    block = real_hdr.split("HW_MODELS[] = {", 1)[1].split("};", 1)[0]
    for name in REFERENCE_ONLY_MODELS:
        want = normalize_model(name)
        assert f'{{"{name}",HW_MODEL_{want},' in block
        assert re.search(rf'\{{"{re.escape(name)}",HW_MODEL_{want},\d+,0\}}', block)