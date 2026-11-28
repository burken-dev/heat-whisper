# tests/test_security_config.py — resolved factory/adopted configuration contracts.
import base64
import copy
import re
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
ESP_BOARDS = ("heatwhisper_esp32.yaml", "heatwhisper_esp32_s3_rs485.yaml")
BOARDS = (*ESP_BOARDS, "heatwhisper_pico_w.yaml")
HARDWARE = {
    "heatwhisper_esp32.yaml": "packages/esp32_base.yaml",
    "heatwhisper_esp32_s3_rs485.yaml": "packages/esp32_s3_rs485.yaml",
    "heatwhisper_pico_w.yaml": "packages/pico_w_base.yaml",
}
ANSI = re.compile(r"\x1b\[[0-9;]*m")


class ResolvedLoader(yaml.SafeLoader):
    pass


def _resolved_tag(loader, _tag_suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_mapping(node)


ResolvedLoader.add_multi_constructor("!", _resolved_tag)


def _resolve(path, *, valid=True):
    proc = subprocess.run(
        ["esphome", "config", "--show-secrets", str(path)],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=120,
    )
    output = proc.stdout + proc.stderr
    if not valid:
        assert proc.returncode != 0, f"invalid fixture was accepted:\n{path}"
        return output
    assert proc.returncode == 0, f"config failed:\n{output}"
    text = ANSI.sub("", "\n".join(
        line for line in proc.stdout.splitlines()
        if not line.startswith(("INFO ", "WARNING ", "ERROR "))
    ))
    config = yaml.load(text, Loader=ResolvedLoader)
    assert isinstance(config, dict)
    return config


@pytest.fixture(scope="module")
def component_source(tmp_path_factory):
    source = tmp_path_factory.mktemp("security-components") / "components"
    shutil.copytree(REPO / "components", source, ignore=shutil.ignore_patterns("__pycache__"))
    return source


@pytest.fixture(scope="module")
def factory_configs(component_source, tmp_path_factory):
    root = tmp_path_factory.mktemp("factory-security")
    configs = {}
    for board in BOARDS:
        directory = root / board.removesuffix(".yaml")
        directory.mkdir()
        source = (REPO / board).read_text()
        source = source.replace("!include packages/", f"!include {REPO}/packages/")
        source = source.replace("path: components", f"path: {component_source}")
        config = directory / board
        config.write_text(source)
        configs[board] = _resolve(config)
    return configs


def _write_fixture(directory, board, profile, component_source, *, manual_uf2=False):
    directory.mkdir(parents=True, exist_ok=True)
    config = directory / f"{directory.name}.yaml"
    secrets_file = directory / "secrets.yaml"
    key = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    password = base64.urlsafe_b64encode(secrets.token_bytes(24)).decode("ascii")
    secrets_file.write_text(
        f"heatwhisper_api_key: {key}\n"
        f"heatwhisper_web_password: {password}\n"
    )
    packages = [
        f"  base: !include {REPO / 'packages/base.yaml'}",
        f"  hw: !include {REPO / HARDWARE[board]}",
        f"  security: !include {REPO / f'packages/security_{profile}.yaml'}",
    ]
    if profile == "factory" and board in ESP_BOARDS:
        packages.append(f"  ota_update: !include {REPO / 'packages/ota_update.yaml'}")
    config.write_text(
        "substitutions:\n"
        "  ota_manifest_url: https://burken-dev.github.io/heat-whisper/manifest.json\n"
        "esphome:\n"
        "  name: heat-whisper\n"
        "  friendly_name: HeatWhisper\n"
        "packages:\n"
        + "\n".join(packages)
        + "\nexternal_components:\n"
        f"  - source:\n"
        f"      type: local\n"
        f"      path: {component_source}\n"
        + ("\nota: !remove\n" if manual_uf2 else "")
    )
    return config


def _assert_factory(config, *, public_update):
    assert config["heatwhisper"]["security_profile"] == "factory"
    assert "encryption" not in config["api"]
    assert "password" not in config["api"]
    assert config["web_server"]["ota"] is False
    assert "auth" not in config["web_server"]
    assert "captive_portal" not in config
    assert "ap" not in config["wifi"]
    assert not config.get("button")

    platforms = [item["platform"] for item in config.get("ota", [])]
    updates = [item["platform"] for item in config.get("update", [])]
    if public_update:
        assert platforms == ["http_request"]
        assert updates == ["http_request"]
        assert "http_request" in config
    else:
        assert not platforms
        assert not updates
        assert "http_request" not in config


def _assert_adopted(config, *, native_ota=True):
    assert config["heatwhisper"]["security_profile"] == "adopted"
    assert "encryption" in config["api"]
    key = config["api"]["encryption"]["key"]
    assert key and "YOUR_" not in key
    assert len(base64.b64decode(key, validate=True)) == 32
    if native_ota:
        assert config.get("ota")
        assert [item["platform"] for item in config["ota"]] == ["esphome"]
        assert "encryption" in config["ota"][0]
        assert config["ota"][0]["encryption"]["key"] == key
    else:
        assert "ota" not in config
    assert config["web_server"]["ota"] is False
    assert "auth" in config["web_server"]
    auth = config["web_server"]["auth"]
    assert auth["type"] == "digest"
    assert auth["username"]
    assert auth["password"] and "YOUR_" not in auth["password"]
    assert "http_request" not in config
    assert not config.get("update")
    assert "captive_portal" not in config
    assert "ap" not in config["wifi"]


@pytest.mark.parametrize("board", ESP_BOARDS)
def test_factory_esp_boards_are_read_only_with_public_pull_update_only(board, factory_configs):
    _assert_factory(factory_configs[board], public_update=True)


def test_factory_pico_is_usb_only_without_network_ota(factory_configs):
    _assert_factory(factory_configs["heatwhisper_pico_w.yaml"], public_update=False)


def test_adopted_pico_keeps_web_security_without_network_ota(tmp_path, component_source):
    config = _resolve(_write_fixture(
        tmp_path / "adopted-pico", "heatwhisper_pico_w.yaml", "adopted",
        component_source, manual_uf2=True))
    _assert_adopted(config, native_ota=False)


@pytest.fixture(scope="module")
def adopted_configs(component_source, tmp_path_factory):
    root = tmp_path_factory.mktemp("adopted-security")
    return {
        board: _resolve(_write_fixture(
            root / board.removesuffix(".yaml"), board, "adopted", component_source))
        for board in ESP_BOARDS
    }


@pytest.mark.parametrize("board", ESP_BOARDS)
def test_adopted_esp_boards_require_encrypted_native_ota_and_digest_web_auth(
        board, adopted_configs):
    _assert_adopted(adopted_configs[board])


def test_each_adopted_board_uses_a_unique_api_key(adopted_configs):
    keys = {config["api"]["encryption"]["key"] for config in adopted_configs.values()}
    assert len(keys) == len(ESP_BOARDS)


@pytest.mark.parametrize("missing", ("api_key", "ota", "ota_key", "web_auth", "digest"))
def test_adopted_contract_rejects_missing_protections(missing, adopted_configs):
    config = copy.deepcopy(adopted_configs[ESP_BOARDS[0]])
    if missing == "api_key":
        del config["api"]["encryption"]
    elif missing == "ota":
        del config["ota"]
    elif missing == "ota_key":
        del config["ota"][0]["encryption"]
    elif missing == "web_auth":
        del config["web_server"]["auth"]
    else:
        config["web_server"]["auth"]["type"] = "basic"
    with pytest.raises(AssertionError):
        _assert_adopted(config)


@pytest.mark.parametrize("unsafe", ("native_ota", "web_ota", "captive_portal", "ap"))
def test_factory_contract_rejects_network_upload_or_ap(unsafe, factory_configs):
    config = copy.deepcopy(factory_configs[ESP_BOARDS[0]])
    if unsafe == "native_ota":
        config["ota"].append({"platform": "esphome"})
    elif unsafe == "web_ota":
        config["web_server"]["ota"] = True
    elif unsafe == "captive_portal":
        config["captive_portal"] = {}
    else:
        config["wifi"]["ap"] = {"ssid": "HeatWhisper"}
    with pytest.raises(AssertionError):
        _assert_factory(config, public_update=True)


def _write_custom_yaml(directory, body):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "test.yaml"
    path.write_text(body)
    return path


@pytest.mark.parametrize("bad_case", (
    "missing_api_key",
    "missing_ota",
    "ota_no_encryption",
    "missing_web_auth",
    "basic_web_auth",
    "public_ota_update",
))
def test_esphome_final_validate_rejects_invalid_adopted_esp32(
        bad_case, tmp_path, component_source):
    d = tmp_path / f"bad-adopted-{bad_case}"
    d.mkdir(parents=True, exist_ok=True)
    key = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    pw = base64.urlsafe_b64encode(secrets.token_bytes(24)).decode("ascii")
    (d / "secrets.yaml").write_text(
        f"heatwhisper_api_key: {key}\nheatwhisper_web_password: {pw}\n"
    )
    api_block = "api:\n" if bad_case == "missing_api_key" else "api:\n  encryption:\n    key: !secret heatwhisper_api_key\n"
    if bad_case == "missing_ota":
        ota_block = ""
    elif bad_case == "ota_no_encryption":
        ota_block = "ota:\n  - platform: esphome\n"
    else:
        ota_block = "ota:\n  - platform: esphome\n    encryption:\n      key: !secret heatwhisper_api_key\n"
    if bad_case == "missing_web_auth":
        web_block = "web_server:\n  port: 80\n  ota: false\n"
    elif bad_case == "basic_web_auth":
        web_block = "web_server:\n  port: 80\n  ota: false\n  auth:\n    username: admin\n    password: !secret heatwhisper_web_password\n    type: basic\n"
    else:
        web_block = "web_server:\n  port: 80\n  ota: false\n  auth:\n    username: admin\n    password: !secret heatwhisper_web_password\n    type: digest\n"
    extra = (
        f"packages:\n  ota_update: !include {REPO / 'packages/ota_update.yaml'}\n"
        if bad_case == "public_ota_update" else ""
    )
    cfg = _write_custom_yaml(
        d,
        "substitutions:\n"
        "  ota_manifest_url: https://burken-dev.github.io/heat-whisper/manifest.json\n"
        "esphome:\n  name: heat-whisper\n"
        "esp32:\n  board: esp32dev\n  framework:\n    type: arduino\n"
        "wifi:\n  ssid: probe\n  password: probe-probe\n"
        "uart:\n  id: heatwhisper_uart\n  tx_pin: GPIO17\n  rx_pin: GPIO16\n  baud_rate: 9600\n"
        + api_block + ota_block + web_block + extra +
        "heatwhisper:\n  id: heatwhisper_bridge\n  uart_id: heatwhisper_uart\n  security_profile: adopted\n"
        f"external_components:\n  - source:\n      type: local\n      path: {component_source}\n",
    )
    _resolve(cfg, valid=False)


def test_esphome_final_validate_rejects_adopted_pico_with_network_ota(
        tmp_path, component_source):
    cfg = _write_fixture(
        tmp_path / "adopted-pico-ota", "heatwhisper_pico_w.yaml", "adopted",
        component_source, manual_uf2=False,
    )
    _resolve(cfg, valid=False)


@pytest.mark.parametrize("bad_case", (
    "native_ota",
    "web_ota_platform",
    "web_ota_true",
    "captive_portal",
    "wifi_ap",
    "button",
))
def test_esphome_final_validate_rejects_unsafe_factory(
        bad_case, tmp_path, component_source):
    d = tmp_path / f"bad-factory-{bad_case}"
    d.mkdir(parents=True, exist_ok=True)
    extra = ""
    ota_block = ""
    web_block = "web_server:\n  port: 80\n  ota: false\n"
    wifi_block = "wifi:\n  ssid: probe\n  password: probe-probe\n"
    if bad_case == "native_ota":
        ota_block = "ota:\n  - platform: esphome\n"
    elif bad_case == "web_ota_platform":
        ota_block = "ota:\n  - platform: web_server\n"
    elif bad_case == "web_ota_true":
        web_block = "web_server:\n  port: 80\n"
    elif bad_case == "captive_portal":
        extra = "captive_portal: {}\n"
    elif bad_case == "wifi_ap":
        wifi_block += "  ap:\n    ssid: HeatWhisper\n"
    elif bad_case == "button":
        extra = "button:\n  - platform: restart\n    name: Restart\n"
    cfg = _write_custom_yaml(
        d,
        "esphome:\n  name: heat-whisper\n"
        "esp32:\n  board: esp32dev\n  framework:\n    type: arduino\n"
        + wifi_block +
        "uart:\n  id: heatwhisper_uart\n  tx_pin: GPIO17\n  rx_pin: GPIO16\n  baud_rate: 9600\n"
        "api: {}\n" + ota_block + web_block + extra +
        "heatwhisper:\n  id: heatwhisper_bridge\n  uart_id: heatwhisper_uart\n  security_profile: factory\n"
        f"external_components:\n  - source:\n      type: local\n      path: {component_source}\n",
    )
    _resolve(cfg, valid=False)


def test_component_rejects_unknown_security_profile(tmp_path, component_source):
    config = tmp_path / "invalid-profile.yaml"
    config.write_text(
        "esphome:\n"
        "  name: invalid-profile\n"
        "esp32:\n"
        "  board: esp32dev\n"
        "  framework:\n"
        "    type: arduino\n"
        "wifi:\n"
        "  ssid: probe\n"
        "  password: probe-probe\n"
        "web_server:\n"
        "  ota: false\n"
        "api: {}\n"
        "uart:\n"
        "  id: heatwhisper_uart\n"
        "  tx_pin: GPIO17\n"
        "  rx_pin: GPIO16\n"
        "  baud_rate: 9600\n"
        "heatwhisper:\n"
        "  id: heatwhisper_bridge\n"
        "  uart_id: heatwhisper_uart\n"
        "  security_profile: invalid\n"
        "external_components:\n"
        "  - source:\n"
        "      type: local\n"
        f"      path: {component_source}\n"
    )
    output = _resolve(config, valid=False)
    assert "security_profile" in output
