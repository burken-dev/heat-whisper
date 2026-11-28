# tests/conftest.py — stub `esphome` (unavailable in sandbox) so the
# component package imports without the ESPHome toolchain.
import sys
from unittest.mock import MagicMock

for _name in ("esphome", "esphome.codegen", "esphome.config_validation",
              "esphome.components", "esphome.components.uart",
              "esphome.final_validate", "esphome.core"):
    sys.modules.setdefault(_name, MagicMock(name=_name))
