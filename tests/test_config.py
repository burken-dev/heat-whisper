# tests/test_config.py — source-level contract (esphome is stubbed; see conftest.py).
import os
import types

import pytest
SRC = open(os.path.join(os.path.dirname(__file__), "..", "components", "heatwhisper", "__init__.py")).read()

def test_nibe_only_keys_present_and_modbus_removed():
    for key in ('"model"', '"experimental_models"', '"security_profile"', '"extra_poll"'):
        assert key in SRC, key
    for gone in ('"protocol"', '"modbus_address"', '"slave_address"', '"transports"',
                 'set_modbus_address', 'set_protocol_is_modbus'):
        assert gone not in SRC, gone

def test_base_yaml_logger_configuration():
    base = open(os.path.join(os.path.dirname(__file__), "..", "packages", "base.yaml")).read()
    assert "level: DEBUG" in base
    assert "initial_level: INFO" in base
    assert "platform: logger" in base
    assert 'name: "Log Level"' in base
    assert "entity_category: config" in base



def test_codegen_reserves_safeguard_text_sensor_and_button_capacity(monkeypatch):
    import asyncio
    import sys
    import types
    from collections import defaultdict
    from pathlib import Path
    import yaml

    import components.heatwhisper as hw_init

    repo = Path(__file__).resolve().parents[1]
    base = yaml.safe_load((repo / "packages" / "base.yaml").read_text())
    existing = {
        "sensor": len(base.get("sensor", [])),
        "text_sensor": len(base.get("text_sensor", [])),
        "button": len(base.get("button", [])),
        "number": len(base.get("number", [])),
        "switch": len(base.get("switch", [])),
        "select": len(base.get("select", [])),
    }
    counts = defaultdict(int, existing)

    class FakeCORE:
        def __init__(self):
            self.platform_counts = counts

        def register_platform_component(self, platform_name, var):
            self.platform_counts[platform_name] += 1

    class FakeObj:
        def __getattr__(self, name):
            return lambda *a, **k: None

    fake_core = FakeCORE()

    class FakeCG:
        @staticmethod
        def RawExpression(s):
            return s

        def new_Pvariable(self, *args):
            return FakeObj()

        def add(self, *args):
            pass

        def add_define(self, *args):
            pass

        async def register_component(self, *args):
            pass

        async def get_variable(self, *args):
            return FakeObj()

    fake_core_module = types.ModuleType("esphome.core")
    fake_core_module.CORE = fake_core
    fake_core_module.entity_helpers = types.SimpleNamespace(
        register_unit_of_measurement=lambda u: 1,
        register_device_class=lambda d: 1,
    )

    async def noop(*args, **kwargs):
        pass

    monkeypatch.setitem(sys.modules, "esphome.core", fake_core_module)
    monkeypatch.setattr(hw_init, "cg", FakeCG())
    monkeypatch.setattr(hw_init, "cv", types.SimpleNamespace(GenerateID=lambda: "id"))
    monkeypatch.setattr(hw_init, "uart", types.SimpleNamespace(register_uart_device=noop))
    monkeypatch.setattr(hw_init, "NIBE_STABLE_MODELS", ())
    monkeypatch.setattr(hw_init, "resolve_fw_version", lambda: "test")
    existing_catalog = (repo / "components" / "heatwhisper" / "catalog.h").read_text()
    monkeypatch.setattr(
        hw_init, "generate_catalog_header", lambda *args, **kwargs: existing_catalog
    )

    config = {
        "id": FakeObj(),
        "experimental_models": False,
        "model": "",
        "security_profile": "universal",
        hw_init.CONF_EXTRA_POLL: [],
        hw_init.CONF_WEB_SERVER_BASE_ID: "web_server_base",
        hw_init.CONF_PICKER_ID: "picker",
    }
    asyncio.run(hw_init.to_code(config))

    # Codegen counts include YAML entities plus runtime reservations; these are
    # the values emitted as ESPHOME_ENTITY_*_COUNT and size App StaticVectors.
    assert counts["text_sensor"] >= existing["text_sensor"] + hw_init.MAX_SELECTION
    assert counts["button"] >= existing["button"] + hw_init.MAX_SELECTION + 1
    assert counts["sensor"] >= existing["sensor"] + hw_init.MAX_SELECTION
    assert counts["number"] >= existing["number"] + hw_init.MAX_SELECTION
    assert counts["switch"] >= existing["switch"] + hw_init.MAX_SELECTION + 2
    assert counts["select"] >= existing["select"] + hw_init.MAX_SELECTION


def test_picker_sockets_guard_rejects_old_esphome(monkeypatch):
    # Regression: ESPHome older than the requirements.txt pin has no
    # web_server_base.add_httpd_clients, which used to surface as a bare
    # AttributeError inside `esphome config`. It must fail with a clear error.
    import components.heatwhisper as hw
    import esphome.config_validation as cv_stub

    monkeypatch.setattr(hw, "web_server_base", types.SimpleNamespace())

    class ConfigInvalid(Exception):
        pass

    monkeypatch.setattr(cv_stub, "Invalid", ConfigInvalid)
    with pytest.raises(ConfigInvalid, match="requirements.txt"):
        hw._consume_picker_sockets({})
