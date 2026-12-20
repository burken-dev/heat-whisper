# tests/test_fixwave.py — fix-wave regression guards (filter chain, save dedupe,
# factory RMU coercion, disabled-path removal, picker escaping, cap message).
import os

REPO = os.path.join(os.path.dirname(__file__), "..")
COMP = os.path.join(REPO, "components", "heatwhisper")
CPP = open(os.path.join(COMP, "heatwhisper.cpp")).read()
PICKER_CPP = open(os.path.join(COMP, "picker_handler.cpp")).read()
PICKER_HTML = open(os.path.join(COMP, "picker.html")).read()
HDR = open(os.path.join(COMP, "heatwhisper.h")).read()
INIT = open(os.path.join(COMP, "__init__.py")).read()


def test_factory_sensors_carry_stock_filters_without_heartbeat():
    # Stale telemetry is invalidated explicitly; never republish it on a timer.
    body = CPP.split("void HeatWhisperComponent::create_entities")[1].split("void HeatWhisperComponent::setup")[0]
    assert "set_filters" in body
    assert "ThrottleWithPriorityNanFilter(60000)" in body
    assert "DeltaFilter(0.4f / (float) meta->factor" in body
    assert "DeltaFilter(0.5f" in body
    assert body.index("ThrottleWithPriorityNanFilter(60000)") < body.index("DeltaFilter(0.4f / (float) meta->factor")
    assert "HeartbeatFilter" not in body
    assert 'cg.add_define("USE_SENSOR_FILTER")' in INIT


def test_save_dedupes_before_cap():
    body = PICKER_CPP.split("HeatWhisperPickerHandler::handle_save_")[1].split("#endif")[0]
    assert "parse_selection_csv" in body and "dupe" in body
    assert '"too many (max 50)"' not in body
    assert '"too many (max %u)"' in body and "HW_MAX_SELECTION" in body


def test_factory_coerces_sub20k_to_sensor():
    body = CPP.split("void HeatWhisperComponent::create_entities")[1].split("void HeatWhisperComponent::setup")[0]
    assert "addr < 20000 && kind != 0" in body


def test_picker_escapes_titles_and_controls():
    assert "&amp;" in PICKER_HTML and "esc(r.t)" in PICKER_HTML
    assert "\\u%04X" in PICKER_CPP


def test_picker_model_list_nibe_only():
    body = PICKER_CPP.split("HeatWhisperPickerHandler::list_json_")[1].split("HeatWhisperPickerHandler::handle_save_")[0]
    assert '\\"proto\\":\\"nibe\\"' in body and '\\"models\\"' in body
    assert "HW_TRANSPORTS" not in body
    assert "HW_MODELS[m].name" in body


def test_registers_emitter_gone():
    assert "generate_header" not in INIT
    assert "common_and_deltas" not in open(os.path.join(COMP, "registers.py")).read()
    for name in ("heatwhisper.cpp", "nibe_bus.cpp", "picker_handler.cpp", "ota_upload.cpp"):
        assert '#include "registers.h"' not in open(os.path.join(COMP, name)).read()
