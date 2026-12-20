# tests/test_security_config.py — resolved universal/hardened security contracts.
import base64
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
def universal_configs(component_source, tmp_path_factory):
    root = tmp_path_factory.mktemp("universal-security")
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


def _write_fixture(directory, board, profile, component_source, *,
                   extra="", include_ota_update=False, manual_uf2=False,
                   api_key=None):
    directory.mkdir(parents=True, exist_ok=True)
    config = directory / f"{directory.name}.yaml"
    secrets_file = directory / "secrets.yaml"
    if api_key is None:
        api_key = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    secrets_file.write_text(f"heatwhisper_api_key: {api_key}\n")
    packages = [
        f"  base: !include {REPO / 'packages/base.yaml'}",
        f"  hw: !include {REPO / HARDWARE[board]}",
        f"  security: !include {REPO / f'packages/security_{profile}.yaml'}",
    ]
    if include_ota_update:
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
        "  - source:\n"
        "      type: local\n"
        f"      path: {component_source}\n"
        + ("\nota: !remove\n" if manual_uf2 else "")
        + ("\n" + extra if extra else "")
    )
    return config


def _assert_universal(config, *, public_update):
    assert config["heatwhisper"]["security_profile"] == "universal"
    assert "encryption" in config["api"]
    assert "key" not in config["api"]["encryption"]
    assert "password" not in config["api"]
    assert "provisioning" in config
    assert "improv_serial" in config
    assert "web_server" not in config
    assert "captive_portal" not in config
    assert "ap" not in config["wifi"]
    assert config["wifi"]["reboot_timeout"] == "0s"
    assert config["api"]["reboot_timeout"] == "0s"

    buttons = [item.get("name") for item in config.get("button", [])]
    assert "Restart HeatWhisper" in buttons
    assert "Reset Heat Pump Alarm" not in buttons
    text_sensors = [item.get("name") for item in config.get("text_sensor", [])]
    assert "HeatWhisper Security Mode" in text_sensors

    platforms = [item["platform"] for item in config.get("ota", [])]
    updates = [item["platform"] for item in config.get("update", [])]
    selects = {item.get("name"): item for item in config.get("select", [])}
    if public_update:
        assert platforms == ["http_request"]
        assert updates == ["http_request"]
        assert "http_request" in config
        assert "Update Channel" in selects
        assert selects["Update Channel"]["options"] == ["Stable", "Beta"]
        assert selects["Update Channel"]["restore_value"] is True
    else:
        assert not platforms
        assert not updates
        assert "http_request" not in config
        assert "Update Channel" not in selects


def _assert_hardened(config, *, native_ota=True):
    assert config["heatwhisper"]["security_profile"] == "hardened"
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
        assert not config.get("ota")
    assert "web_server" not in config
    assert "http_request" not in config
    assert not config.get("update")
    assert "captive_portal" not in config
    assert "ap" not in config["wifi"]
    assert config["wifi"]["reboot_timeout"] == "0s"
    assert config["api"]["reboot_timeout"] == "0s"


@pytest.mark.parametrize("board", ESP_BOARDS)
def test_universal_esp_boards_have_runtime_api_and_pull_update_only(board, universal_configs):
    _assert_universal(universal_configs[board], public_update=True)


def test_universal_pico_is_usb_only_without_network_ota(universal_configs):
    _assert_universal(universal_configs["heatwhisper_pico_w.yaml"], public_update=False)


@pytest.fixture(scope="module")
def hardened_configs(component_source, tmp_path_factory):
    root = tmp_path_factory.mktemp("hardened-security")
    return {
        board: _resolve(_write_fixture(
            root / board.removesuffix(".yaml"),
            board,
            "hardened",
            component_source,
            manual_uf2=(board == "heatwhisper_pico_w.yaml"),
        ))
        for board in BOARDS
    }


@pytest.mark.parametrize("board", ESP_BOARDS)
def test_hardened_esp_boards_use_shared_key_without_public_http_update(board, hardened_configs):
    _assert_hardened(hardened_configs[board], native_ota=True)


def test_hardened_pico_disables_network_ota(hardened_configs):
    _assert_hardened(hardened_configs["heatwhisper_pico_w.yaml"], native_ota=False)


def test_universal_rejects_web_server(tmp_path, component_source):
    out = _resolve(_write_fixture(
        tmp_path / "u-web", "heatwhisper_esp32.yaml", "universal", component_source,
        include_ota_update=True,
        extra="web_server:\n  ota: false\n  auth:\n    type: digest\n    username: admin\n    password: strong-password\n",
    ), valid=False)
    assert "web_server" in out


def test_universal_rejects_plaintext_api(tmp_path, component_source):
    out = _resolve(_write_fixture(
        tmp_path / "u-plain-api", "heatwhisper_esp32.yaml", "universal", component_source,
        include_ota_update=True,
        extra="api:\n  encryption: !remove\n",
    ), valid=False)
    assert "api.encryption" in out


def test_universal_rejects_keyless_api_without_provisioning(tmp_path, component_source):
    out = _resolve(_write_fixture(
        tmp_path / "u-no-prov", "heatwhisper_esp32.yaml", "universal", component_source,
        include_ota_update=True,
        extra="provisioning: !remove\n",
    ), valid=False)
    assert "provisioning" in out


def test_universal_rejects_esphome_ota(tmp_path, component_source):
    out = _resolve(_write_fixture(
        tmp_path / "u-ota", "heatwhisper_esp32.yaml", "universal", component_source,
        include_ota_update=True,
        extra="ota:\n  - platform: esphome\n",
    ), valid=False)
    assert "esphome" in out


def test_universal_rejects_captive_portal_and_wifi_ap(tmp_path, component_source):
    out_cp = _resolve(_write_fixture(
        tmp_path / "u-cp", "heatwhisper_esp32.yaml", "universal", component_source,
        extra="captive_portal:\n",
    ), valid=False)
    assert "captive_portal" in out_cp

    out_ap = _resolve(_write_fixture(
        tmp_path / "u-ap", "heatwhisper_esp32.yaml", "universal", component_source,
        extra="wifi:\n  ap:\n    ssid: heatwhisper\n",
    ), valid=False)
    assert "wifi.ap" in out_ap


def test_universal_pico_rejects_http_request_ota(tmp_path, component_source):
    out = _resolve(_write_fixture(
        tmp_path / "u-pico-ota", "heatwhisper_pico_w.yaml", "universal", component_source,
        include_ota_update=True,
        extra="http_request:\n  verify_ssl: false\n",
    ), valid=False)
    assert "Pico W" in out


def test_hardened_rejects_http_request_update(tmp_path, component_source):
    out = _resolve(_write_fixture(
        tmp_path / "h-http", "heatwhisper_esp32.yaml", "hardened", component_source,
        include_ota_update=True,
    ), valid=False)
    assert "http_request" in out


def test_hardened_rejects_placeholder_or_missing_api_key(tmp_path, component_source):
    out = _resolve(_write_fixture(
        tmp_path / "h-placeholder", "heatwhisper_esp32.yaml", "hardened", component_source,
        api_key="YOUR_32_BYTE_NOISE_PSK",
    ), valid=False)
    assert "Invalid key format" in out or "non-placeholder" in out

    out_missing = _resolve(_write_fixture(
        tmp_path / "h-missing-enc", "heatwhisper_esp32.yaml", "hardened", component_source,
        extra="api:\n  encryption: !remove\n",
    ), valid=False)
    assert "api.encryption" in out_missing


def test_hardened_rejects_password_ota_or_mismatched_key(tmp_path, component_source):
    out_pw = _resolve(_write_fixture(
        tmp_path / "h-ota-pw", "heatwhisper_esp32.yaml", "hardened", component_source,
        extra="ota:\n  - platform: esphome\n    password: weak\n",
    ), valid=False)
    assert "encryption, not password" in out_pw

    other_key = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    out_mismatch = _resolve(_write_fixture(
        tmp_path / "h-ota-mismatch", "heatwhisper_esp32.yaml", "hardened", component_source,
        extra=f"ota:\n  - platform: esphome\n    encryption:\n      key: {other_key}\n",
    ), valid=False)
    assert "must match" in out_mismatch


def test_hardened_pico_rejects_native_ota(tmp_path, component_source):
    out = _resolve(_write_fixture(
        tmp_path / "h-pico-ota", "heatwhisper_pico_w.yaml", "hardened", component_source,
        manual_uf2=False,
    ), valid=False)
    assert "Pico W" in out


def test_experimental_smo40_and_removed_modbus_protocol(tmp_path, component_source):
    out_denied = _resolve(_write_fixture(
        tmp_path / "modbus-removed", "heatwhisper_esp32.yaml", "universal", component_source,
        include_ota_update=True,
        extra="heatwhisper:\n  protocol: modbus_rtu\n  model: F750\n",
    ), valid=False)
    assert "protocol" in out_denied

    cfg_ok = _resolve(_write_fixture(
        tmp_path / "smo40-allowed", "heatwhisper_esp32.yaml", "universal", component_source,
        include_ota_update=True,
        extra="heatwhisper:\n  experimental_models: true\n  model: SMO40\n",
    ), valid=True)
    assert cfg_ok["heatwhisper"]["experimental_models"] is True
    assert cfg_ok["heatwhisper"]["model"] == "SMO40"


def test_schema_reserves_picker_httpd_clients(monkeypatch):
    import sys
    from types import SimpleNamespace
    import components.heatwhisper as hw_init

    recorded = []
    fake_wsb = SimpleNamespace(add_httpd_clients=lambda n, name: recorded.append((n, name)))
    monkeypatch.setattr(hw_init, "web_server_base", fake_wsb)
    assert "web_server_base" in hw_init.AUTO_LOAD
    cfg = {"protocol": "nibe"}
    assert hw_init._consume_picker_sockets(cfg) is cfg
    assert recorded == [(3, "heatwhisper")]


def test_esp_boards_configure_1024_byte_uart_rx_buffer(universal_configs):
    for board in ESP_BOARDS:
        assert universal_configs[board]["uart"][0]["rx_buffer_size"] == 1024


def test_esp_boards_include_boot_button_pairing_recovery(universal_configs, hardened_configs):
    for resolved in (universal_configs, hardened_configs):
        for board in ESP_BOARDS:
            boot = next(
                (b for b in resolved[board].get("binary_sensor", [])
                 if b.get("id") == "heatwhisper_boot_recovery"),
                None,
            )
            assert boot is not None, f"{board} missing heatwhisper_boot_recovery"
            assert boot["platform"] == "gpio"
            assert boot["internal"] is True
            assert boot["pin"]["number"] in (0, "GPIO0")
            assert boot["pin"]["inverted"] is True
            assert any(f.get("delayed_on") in ("10s", 10000) for f in boot.get("filters", []))
        pico_boots = [
            b for b in resolved["heatwhisper_pico_w.yaml"].get("binary_sensor", [])
            if b.get("id") == "heatwhisper_boot_recovery"
        ]
        assert pico_boots == []
