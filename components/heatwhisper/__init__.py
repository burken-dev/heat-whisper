# components/heatwhisper/__init__.py
import os, json, logging, subprocess, esphome.codegen as cg
import esphome.config_validation as cv
import esphome.final_validate as fv
from esphome import pins
from esphome.components import sensor, text_sensor, uart, web_server_base
from .registers import (CATALOG_MODELS, NIBE_STABLE_MODELS, generate_catalog_header,
                         MAX_SELECTION, canon_unit, device_class_for_unit)
_LOGGER = logging.getLogger(__name__)
CODEOWNERS = ["@andreas"]
AUTO_LOAD = ["sensor", "text_sensor", "number", "switch", "select", "button", "web_server_base"]  # runtime entities; no YAML platforms required
heatwhisper_ns = cg.esphome_ns.namespace("heatwhisper")
HeatWhisper = heatwhisper_ns.class_("HeatWhisperComponent", cg.Component, uart.UARTDevice)
HeatWhisperPickerHandler = heatwhisper_ns.class_("HeatWhisperPickerHandler", cg.Component)
CONF_EXTRA_POLL = "extra_poll"
CONF_PICKER_ID = "picker_id"
CONF_LAST_WRITE_REGISTER_ID = "last_write_register_id"
CONF_LAST_WRITE_STATUS_ID = "last_write_status_id"
CONF_WEB_SERVER_BASE_ID = web_server_base.CONF_WEB_SERVER_BASE_ID  # attr, not submodule import (see tests/conftest.py stubs)
def resolve_fw_version():
    # ponytail: git tag is the single source of truth; never hand-bump.
    try:
        out = subprocess.run(
            ["git", "describe", "--tags", "--dirty", "--always"],
            capture_output=True, text=True, timeout=10,
            cwd=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."),
            check=True,
        ).stdout.strip()
    except Exception:
        return "dev"
    if not out:
        return "dev"
    # ponytail: tag-safe by construction; allow-list so the -D quote can't break.
    safe = "".join(c for c in out if (c.isascii() and c.isalnum()) or c in "._-+")
    return safe or "dev"
def _consume_picker_sockets(config):
    if not hasattr(web_server_base, "add_httpd_clients"):
        raise cv.Invalid(
            "heatwhisper needs ESPHome with web_server_base.add_httpd_clients; "
            "upgrade with: pip install -r requirements.txt"
        )
    web_server_base.add_httpd_clients(3, "heatwhisper")
    return config


def _validate_experimental_gate(config):
    if config["protocol"] == "modbus_rtu" and not config["experimental_models"]:
        raise cv.Invalid("protocol: modbus_rtu is experimental; set experimental_models: true to opt in")
    return config


CONFIG_SCHEMA = cv.All(
    cv.Schema({
        cv.GenerateID(): cv.declare_id(HeatWhisper),
        cv.Optional("protocol", default="nibe"): cv.one_of("nibe", "modbus_rtu"),
        cv.Optional("security_profile", default="universal"): cv.one_of("universal", "hardened"),
        cv.Optional("experimental_models", default=False): cv.boolean,
        cv.Optional("model", default=""): cv.string,
        cv.Optional("modbus_address", default=1): cv.int_range(min=1, max=247),
        cv.Optional(CONF_EXTRA_POLL, default=[]): cv.ensure_list(cv.int_),
        cv.Optional("flow_control_pin"): pins.gpio_output_pin_schema,
        cv.Optional(CONF_LAST_WRITE_REGISTER_ID): cv.use_id(sensor.Sensor),
        cv.Optional(CONF_LAST_WRITE_STATUS_ID): cv.use_id(text_sensor.TextSensor),
        cv.GenerateID(CONF_PICKER_ID): cv.declare_id(HeatWhisperPickerHandler),
        cv.GenerateID(CONF_WEB_SERVER_BASE_ID): cv.use_id(web_server_base.WebServerBase),
    }).extend(uart.UART_DEVICE_SCHEMA),  # provides uart_id (register_uart_device needs it)
    _validate_experimental_gate,
    _consume_picker_sockets,
)


def _has_real_secret(val):
    return isinstance(val, str) and bool(val.strip()) and "YOUR_" not in val


def _final_validate_security(config):
    from esphome.core import CORE

    full = fv.full_config.get()
    profile = config["security_profile"]
    ota_list = full.get("ota") or []
    ota_items = [item for item in ota_list if isinstance(item, dict)]
    ota_platforms = [item.get("platform") for item in ota_items]
    update_list = [item for item in (full.get("update") or []) if isinstance(item, dict)]
    wifi_conf = full.get("wifi") or {}
    web_conf = full.get("web_server")
    api_conf = full.get("api") or {}

    if "captive_portal" in full:
        raise cv.Invalid("captive_portal is not permitted in P0 security profiles")
    if isinstance(wifi_conf, dict) and "ap" in wifi_conf:
        raise cv.Invalid("wifi.ap is not permitted in P0 security profiles")
    if "web_server" in ota_platforms:
        raise cv.Invalid("ota platform 'web_server' is not permitted")
    if not isinstance(api_conf, dict) or "encryption" not in api_conf:
        raise cv.Invalid("api.encryption is required in all security profiles")

    if isinstance(web_conf, dict):
        if web_conf.get("ota") is not False:
            raise cv.Invalid("web_server.ota must be explicitly set to false")
        auth = web_conf.get("auth")
        if not isinstance(auth, dict) or auth.get("type") != "digest":
            raise cv.Invalid("web_server requires auth.type: digest")
        if not _has_real_secret(auth.get("username")) or not _has_real_secret(auth.get("password")):
            raise cv.Invalid("web_server.auth requires non-placeholder credentials")

    api_enc = api_conf.get("encryption")
    api_key = api_enc.get("key") if isinstance(api_enc, dict) else None

    if profile == "universal":
        if isinstance(web_conf, dict):
            raise cv.Invalid("universal security_profile forbids generic web_server")
        if "esphome" in ota_platforms:
            raise cv.Invalid("universal security_profile forbids ota platform 'esphome'")
        if not _has_real_secret(api_key) and "provisioning" not in full:
            raise cv.Invalid("universal runtime api.encryption requires provisioning window")
        if CORE.is_rp2 and (ota_platforms or update_list or "http_request" in full):
            raise cv.Invalid("universal Pico W forbids network OTA and http_request updates")
        return config

    # profile == "hardened"
    if not _has_real_secret(api_key):
        raise cv.Invalid("hardened security_profile requires a non-placeholder api.encryption.key")
    if (
        "http_request" in full
        or "http_request" in ota_platforms
        or any(item.get("platform") == "http_request" for item in update_list)
    ):
        raise cv.Invalid("hardened security_profile forbids public http_request updates")

    if CORE.is_esp32:
        esphome_otas = [item for item in ota_items if item.get("platform") == "esphome"]
        if not esphome_otas:
            raise cv.Invalid("hardened ESP32/S3 requires ota platform 'esphome' with encryption")
        for item in esphome_otas:
            if "password" in item:
                raise cv.Invalid("hardened ota.esphome must use encryption, not password")
            ota_key = (item.get("encryption") or {}).get("key")
            if ota_key != api_key:
                raise cv.Invalid("hardened ota.esphome encryption.key must match api.encryption.key")
    elif CORE.is_rp2 and ota_platforms:
        raise cv.Invalid("hardened Pico W forbids network OTA; use manual UF2")

    return config


FINAL_VALIDATE_SCHEMA = _final_validate_security
async def to_code(config):
    var = cg.new_Pvariable(config[cv.GenerateID()])
    await cg.register_component(var, config)
    # ponytail: factory sensors carry delta/throttle filters but no YAML
    # sensor platform exists to trigger it — define what sensor codegen would.
    cg.add_define("USE_SENSOR_FILTER")
    try:
        from esphome.components import ota as ota_comp
        if hasattr(ota_comp, "request_ota_state_listeners"):
            ota_comp.request_ota_state_listeners()
    except ImportError:
        pass
    await uart.register_uart_device(var, config)
    cg.add_define("HW_FW_VERSION", resolve_fw_version())
    if "flow_control_pin" in config:
        pin = await cg.gpio_pin_expression(config["flow_control_pin"])
        cg.add(var.set_flow_control_pin(pin))
    if CONF_LAST_WRITE_REGISTER_ID in config:
        lw_reg = await cg.get_variable(config[CONF_LAST_WRITE_REGISTER_ID])
        cg.add(var.set_last_write_register_sensor(lw_reg))
    if CONF_LAST_WRITE_STATUS_ID in config:
        lw_status = await cg.get_variable(config[CONF_LAST_WRITE_STATUS_ID])
        cg.add(var.set_last_write_status_sensor(lw_status))
    cg.add(var.set_poll_registers(config[CONF_EXTRA_POLL]))
    base = await cg.get_variable(config[CONF_WEB_SERVER_BASE_ID])
    picker = cg.new_Pvariable(config[CONF_PICKER_ID], base, var)
    await cg.register_component(picker, config)
    models = {}
    experimental = config["experimental_models"]
    mdir = os.path.join(os.path.dirname(__file__), "models")  # ponytail: vendored MIT maps, see models/LICENSE
    model_names = (
        sorted(f[:-5] for f in os.listdir(mdir) if f.endswith(".json"))
        if experimental else NIBE_STABLE_MODELS
    )
    for name in model_names:
        with open(os.path.join(mdir, f"{name}.json")) as fh:
            models[name] = json.load(fh)
    hints_path = os.path.join(os.path.dirname(__file__), "entity_hints.json")
    hints = json.load(open(hints_path)) if os.path.exists(hints_path) else {}
    transports_path = os.path.join(os.path.dirname(__file__), "transports.json")
    transports = ({k: v for k, v in json.load(open(transports_path)).items()
                   if k in models} if os.path.exists(transports_path) else {})
    protocol = config["protocol"]
    if protocol == "modbus_rtu":
        if not config["model"] or config["model"] not in transports:
            raise cv.Invalid("modbus_rtu protocol requires model: one of " + ", ".join(sorted(transports)))
        _LOGGER.warning(
            "HeatWhisper protocol 'modbus_rtu' is experimental: HW_TRANSPORTS baud/parity are not applied dynamically; ensure YAML uart: settings match the bus"
        )
    cg.add(var.set_experimental_models(experimental))
    cg.add(var.set_protocol_is_modbus(protocol == "modbus_rtu"))
    profile = config["security_profile"].upper()
    cg.add(var.set_security_profile(cg.RawExpression(
        f"esphome::heatwhisper::SecurityProfile::{profile}")))
    cg.add(var.set_modbus_address(config["modbus_address"]))
    cg.add(var.set_model(config["model"]))
    # ponytail: entity strings (unit/device_class) live in codegen string tables;
    # runtime-created entities can only reference them by index, so register the
    # catalog's distinct strings here and bake the indices into catalog.h.
    from esphome.core import entity_helpers as _eh  # local: host pytest stubs esphome
    str_idx = {"uom": {}, "dc": {}}
    for regs in models.values():
        for r in regs:
            u = canon_unit(r.get("unit"))
            if not u or u in str_idx["uom"]:
                continue
            str_idx["uom"][u] = _eh.register_unit_of_measurement(u)
            dc = device_class_for_unit(u)
            if dc and dc not in str_idx["dc"]:
                str_idx["dc"][dc] = _eh.register_device_class(dc)
    if str_idx["uom"]:
        cg.add_define("USE_ENTITY_UNIT_OF_MEASUREMENT")
    if str_idx["dc"]:
        cg.add_define("USE_ENTITY_DEVICE_CLASS")
    catalog_out = os.path.join(os.path.dirname(__file__), "catalog.h")
    catalog_src = generate_catalog_header(models, hints, transports, str_idx)
    try:
        with open(catalog_out) as fh:
            if fh.read() == catalog_src:
                catalog_src = None  # up to date; skip write + rebuild churn
    except OSError:
        pass
    if catalog_src is not None:
        with open(catalog_out, "w") as fh:
            fh.write(catalog_src)
    # ponytail: App entity slots are StaticVectors sized from codegen counts and
    # push_back silently drops on overflow; the boot factory new up to
    # MAX_SELECTION entities at runtime, so reserve slots here (also defines
    # USE_SELECT when no YAML select platform exists).
    from esphome.core import CORE  # local: host pytest stubs esphome (see tests/conftest.py)
    for _ in range(MAX_SELECTION):
        CORE.register_platform_component("sensor", var)
        CORE.register_platform_component("number", var)
        CORE.register_platform_component("switch", var)
        CORE.register_platform_component("select", var)
    CORE.register_platform_component("switch", var)  # Unlock Register Picker
    CORE.register_platform_component("switch", var)  # Unlock Firmware Upload (universal ESP32/S3)
    CORE.register_platform_component("button", var)  # Reset Heat Pump Alarm (CONTROL)
