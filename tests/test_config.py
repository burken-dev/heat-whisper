# tests/test_config.py — source-level contract (esphome is stubbed; see conftest.py).
import os
import types

import pytest
SRC = open(os.path.join(os.path.dirname(__file__), "..", "components", "heatwhisper", "__init__.py")).read()

def test_protocol_keys_present():
    for key in ('"protocol"', '"model"', '"modbus_address"'):
        assert key in SRC, key


def test_no_rmu_slave_address():
    assert '"slave_address"' not in SRC
    assert "set_modbus_address" in SRC

def test_modbus_model_required():
    assert "modbus" in SRC and "model" in SRC
    assert "transports" in SRC

def test_base_yaml_logger_configuration():
    base = open(os.path.join(os.path.dirname(__file__), "..", "packages", "base.yaml")).read()
    assert "level: DEBUG" in base
    assert "initial_level: INFO" in base
    assert "platform: logger" in base
    assert 'name: "Log Level"' in base
    assert "entity_category: config" in base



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
