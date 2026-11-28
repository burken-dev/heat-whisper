# tests/test_registers.py
import json, os


def _pool_rows(hdr):
    import re
    row_re = re.compile(r'\{[^}]+\}')
    return row_re.findall(hdr.split("HW_META_POOL[] = {", 1)[1].split("};", 1)[0])


def _model_entry(hdr, name, addr):
    pool = _pool_rows(hdr)
    idxs = [int(x) for x in hdr.split(f"HW_MODEL_{name}[] = {{", 1)[1].split("};", 1)[0].split(",") if x]
    for idx in idxs:
        if pool[idx].startswith(f"{{{addr},"):
            return pool[idx]
    raise AssertionError(f"{addr} missing in HW_MODEL_{name}")


def test_per_model_bounds_not_merged():
    # P0: a shared global table let one model's 0/0 (or R/W) metadata leak into
    # another model; each model must keep its own bounds.
    from components.heatwhisper.registers import generate_catalog_header
    models = {
        "A": [{"register": "43005", "factor": 10, "size": "s16",
               "mode": "R/W", "min": "0", "max": "0"}],
        "B": [{"register": "43005", "factor": 10, "size": "s16",
               "mode": "R/W", "min": "-30000", "max": "30000"}],
    }
    hdr = generate_catalog_header(models, {})
    assert _model_entry(hdr, "A", 43005).startswith("{43005,10,3,1,0,0,")
    assert _model_entry(hdr, "B", 43005).startswith("{43005,10,3,1,-30000,30000,")


def test_real_43005_resolves_nonzero_minmax():
    from components.heatwhisper.registers import generate_catalog_header
    mdir = os.path.join(os.path.dirname(__file__), "..", "components", "heatwhisper", "models")
    models = {}
    for f in sorted(os.listdir(mdir)):
        if f.endswith(".json"):
            with open(os.path.join(mdir, f)) as fh:
                models[f[:-5]] = json.load(fh)
    hdr = generate_catalog_header(models, {})
    entry = _model_entry(hdr, "F1145", 43005)
    assert "-30000" in entry and "30000" in entry


def test_init_uses_extra_poll():
    import os
    src = open(os.path.join(os.path.dirname(__file__), "..", "components", "heatwhisper", "__init__.py")).read()
    assert "extra_poll" in src
    assert 'CONF_REGISTERS = "registers"' not in src


def test_smart_catalog_decodable_real_models():
    from components.heatwhisper.registers import generate_catalog_header
    import json, os
    mdir = os.path.join(os.path.dirname(__file__), "..", "components", "heatwhisper", "models")
    models = {}
    for f in sorted(os.listdir(mdir)):
        if f.endswith(".json"):
            with open(os.path.join(mdir, f)) as fh:
                models[f[:-5]] = json.load(fh)
    hdr = generate_catalog_header(models, {})
    for a in ["40033", "43144", "43305", "45001", "47011", "47041", "47370", "47371", "47387", "48132", "47043"]:
        assert "{" + a + "," in hdr
