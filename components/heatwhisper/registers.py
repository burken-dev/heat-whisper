# components/heatwhisper/registers.py
SIZE_CODES = {"u8": 0, "s8": 1, "u16": 2, "s16": 3, "u32": 4, "s32": 5}
MAX_SELECTION = 50
# Default firmware catalog scope (verified NIBE F/VVM stable set). Other vendored JSON maps remain experimental/opt-in.
CATALOG_MODELS = (
    "F1145", "F1155", "F1245", "F1255", "F1345", "F1355",
    "F370", "F470", "F730", "F750",
    "VVM225", "VVM310", "VVM320", "VVM325", "VVM500",
)
NIBE_STABLE_MODELS = CATALOG_MODELS
DEFAULT_SENSORS = [40004, 40008, 40012, 40013, 40014, 40033,
                   43009, 43084, 43086, 45001]
DEFAULT_ENABLED = sorted(DEFAULT_SENSORS + [43005, 47011, 47041, 47370,
                                            47371, 47387, 48132])

# 2-bit safety tiers packed into HwMeta.rw (must match safety.h HwTier).
TIER_RO = 0
TIER_STANDARD = 1
TIER_ADVANCED = 2
TIER_HIGH_RISK = 3

STANDARD_CONTROL_REGS = frozenset({
    # Factory R/W defaults (all 7)
    43005, 47011, 47041, 47370, 47371, 47387, 48132,
    # Heating curves & offsets (S1-S4) + point offset + external adjustment
    47004, 47005, 47006, 47007,
    47008, 47009, 47010,
    47027, 47028,
    47029, 47030, 47031, 47032, 47033, 47034, 47035, 47036,
    # Degree minutes (32-bit & cooling)
    40940, 44266,
    # Room sensor & climate mode thresholds
    47372, 47374, 47375, 47376,
    47391, 47392, 47393, 47394,
    47395, 47396, 47397, 47398,
    47399, 47400, 47401, 47402,
    # Hot water comfort temperatures
    47043, 47044, 47045, 47047, 47048, 47049,
    48120, 48148,
    # Ventilation / fan mode & night cooling
    47260, 47271, 47272, 47273, 47274,
    47537, 47538, 47539,
    49358, 49359, 49360, 49361, 49362, 49363, 49364, 49365, 49366,
    # Holiday, smart home room control, silent mode max speed
    48043, 48976, 49282,
    # S-series HW demand
    40056,
})

HIGH_RISK_REGS = frozenset({
    # Min/Max supply temperature limits (underfloor / pipe over-temp risk)
    40034, 40036,
    47012, 47013, 47014, 47015, 47016, 47017, 47018, 47019,
    48495, 48496, 48497, 48498, 48499, 48500, 48501, 48502,
    # Floor drying program (multi-day high-temp baking)
    *range(47276, 47291),
    # Compressor frequency limits, regulator, manual overrides & inverter init
    *range(47092, 47106),
    48567, 48568, 49227,
    # Electrical safety: fuse size & max internal additive power
    47212, 47214, 48914, 49225,
    # Periodic HW / Legionella disinfection
    40065, 40066, 47046, 47050, 47051,
    # Operational modes, pump modes, manual pump speeds & brine freeze protection
    40021, 40068, 40069, 42097, 44323,
    47137, 47138, 47139,
    47380, 47381, 47382, 47383, 48944,
    47413, 47414, 47415, 47416, 47417, 47418,
    48107, 48130, 48131, 48208,
    48275, 48452, 48453, 48454, 48455, 48456, 48458, 48459, 48487, 48977,
    49190, 49191, 49192, 49193,
    *range(49243, 49253),
    49289, 49290, 49291, 49292, 49293,
    *range(49301, 49309),
    # Defrost parameters (icing / freeze risk)
    47294, 47295, 47296, 47299, 47313, 47473,
    # Compressor & additive DM start/step thresholds
    47206, 47208, 47209, 47210, 48072, 49228, 49229, 49294,
    # Bus / accessory & alarm behavior config (can break MODBUS40 or disable alarm protection)
    40196, 40197, 41020, 41031,
    47365, 47366, 47367, 47368,
    47388, 47389,
    48852, 48889,
})


def register_tier(addr, mode):
    """Classify a register into a fail-safe 2-bit tier (defaulting unknown R/W to Advanced)."""
    if mode != "R/W":
        return TIER_RO
    a = int(addr)
    if a in HIGH_RISK_REGS:
        return TIER_HIGH_RISK
    if a in STANDARD_CONTROL_REGS:
        return TIER_STANDARD
    return TIER_ADVANCED

def _num(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return 0


def canon_unit(u):
    # ponytail: single normalization for catalog units (mojibake + ºC typo),
    # shared by the title table and the HA string-pool mapping.
    return ((u or "").replace("\ufffd", "°").replace("º", "°").strip())


# ponytail: unit -> HA device_class; only unambiguous exact matches, else ""
# (unit-only, no wrong HA unit conversion). Bare "%" stays classless.
DEVICE_CLASS_FOR_UNIT = {
    "°C": "temperature", "K": "temperature",
    "%RH": "humidity",
    "V": "voltage", "A": "current",
    "W": "power", "kW": "power",
    "Wh": "energy", "kWh": "energy",
    "Hz": "frequency",
    "bar": "pressure", "kPa": "pressure", "Pa": "pressure",
    "s": "duration", "min": "duration", "h": "duration",
}


def device_class_for_unit(u):
    return DEVICE_CLASS_FOR_UNIT.get(canon_unit(u), "")


def state_class_for_unit(u):
    # ponytail: ESPHome enum ints (1=measurement, 2=total_increasing); 0 = none.
    u = canon_unit(u)
    if u in ("Wh", "kWh"):
        return 2
    return 1 if u in DEVICE_CLASS_FOR_UNIT else 0


# Conservative decode reference for HW_FALLBACK_META: F1145 ships every
# DEFAULT_SENSORS address and its factor/size/fc/wo match the majority of the
# vendored NIBE maps; unknown models decode read-only with these fields.
FALLBACK_REFERENCE_MODEL = "F1145"

_FC_ALLOWED = (1, 2, 3, 4)
_WO_CODES = {"ABCD": 0, "CDAB": 1}
_PARITY_CODES = {"NONE": 0, "EVEN": 1, "ODD": 2}
_HINT_KINDS = {"sensor": 0, "number": 1, "switch": 2, "select": 3}


def _fc_of(r):
    try:
        fc = int(r.get("mb_fc", 3))
    except (TypeError, ValueError):
        return 3
    return fc if fc in _FC_ALLOWED else 3


def _wo_of(r):
    return _WO_CODES.get(str(r.get("word_order", "ABCD")).upper(), 0)

def normalize_model(name):
    return "".join(c for c in (name or "").upper() if c.isalnum())

def _esc(s):
    return (s or "").replace("\\", "\\\\").replace('"', '\\"')


def _meta_fields(r, hints, str_idx):
    # One HwMeta row as an emitted-field tuple; doubles as the conflict identity
    # for duplicate addresses within a model (raw "info" text is not emitted).
    a = int(r["register"])
    unit = canon_unit(r.get("unit"))
    title = r.get("titel") or f"Register {r['register']}"
    h = hints.get(str(a))
    kind = _HINT_KINDS[h["type"]] if h else -1
    opts = ";".join(f"{v}:{l}" for v, l in h.get("options", [])) if h else ""
    dc = uom = sc = 0
    if str_idx and unit:
        uom = str_idx.get("uom", {}).get(unit, 0)
        dc = str_idx.get("dc", {}).get(device_class_for_unit(unit), 0)
        sc = state_class_for_unit(unit)
    return (a, _num(r.get("factor", 1)),
            SIZE_CODES.get(r.get("size") or "s16", SIZE_CODES["s16"]),
            register_tier(a, r.get("mode")),
            _num(r.get("min", 0)), _num(r.get("max", 0)),
            _fc_of(r), _wo_of(r), title, unit, dc, uom, sc, kind, opts)


def _fmt_meta(f, pool_idx):
    return (f"{{{f[0]},{f[1]},{f[2]},{f[3]},{f[4]},{f[5]},{f[6]},{f[7]},"
            f"{pool_idx[f[8]]},{pool_idx[f[9]]},{f[10]},{f[11]},{f[12]},{f[13]},"
            f"{pool_idx[f[14]]}}}")


def _model_rows(model, regs, hints, str_idx):
    # P0: metadata is model-scoped; a global merge let one model's R/W/bounds
    # leak into another (F750 40018 hot-gas vs VVMS320 40018 degree-minutes).
    rows = {}
    for r in regs:
        f = _meta_fields(r, hints, str_idx)
        prev = rows.get(f[0])
        if prev is not None and prev != f:
            raise ValueError(f"model {model}: conflicting metadata for register {f[0]}")
        rows[f[0]] = f
    return [rows[a] for a in sorted(rows)]


def generate_catalog_header(models, hints, transports=None, str_idx=None):
    # str_idx: codegen-time entity string indices {"uom": {unit: idx}, "dc": {dc: idx}}
    # (1-based, 0 = unset); None keeps every row zero = today's behavior.
    lines = ["#pragma once", '#include <stdint.h>',
             "struct HwMeta { uint16_t addr; int16_t factor; uint8_t size; uint8_t rw; int32_t min; int32_t max; uint8_t fc; uint8_t wo; uint16_t title_idx; uint16_t unit_idx; uint8_t dc; uint8_t uom; uint8_t sc; int8_t hint_kind; uint16_t opts_idx; };",
             "struct HwModel { const char *name; const uint16_t *meta_idx; uint16_t meta_n; uint8_t stable; };",
             "struct HwTransport { uint8_t model_idx; uint32_t baud; uint8_t parity; uint8_t addr; uint8_t write_fc; };"]
    model_rows = []
    all_rows = []
    for m, regs in sorted(models.items()):
        rows = _model_rows(m, regs, hints, str_idx)
        model_rows.append((m, rows))
        all_rows.extend(rows)
    # Fallback for unknown models: default sensors forced read-only, decoded
    # per the F1145 reference map; missing reference rows get conservative
    # s16/factor-1 defaults. No control hints: fallback creates sensors only.
    ref = {int(r["register"]): r for r in models.get(FALLBACK_REFERENCE_MODEL, [])}
    frows = []
    for a in sorted(DEFAULT_SENSORS):
        r = ref.get(a) or {"register": str(a), "factor": 1, "size": "s16", "mode": "R",
                           "titel": f"Register {a}", "unit": ""}
        f = list(_meta_fields(r, hints, str_idx))
        f[3] = TIER_RO
        f[13], f[14] = -1, ""
        frows.append(tuple(f))
    strings = [""] + sorted({s for f in (all_rows + frows) for s in (f[8], f[9], f[14]) if s})
    pool_idx = {s: i for i, s in enumerate(strings)}
    lines.append("static const char * const HW_STRINGS[] = {" +
                 ",".join(f'"{_esc(s)}"' for s in strings) + "};")
    lines.append(f"static const uint16_t HW_STRINGS_N = {len(strings)};")
    # Deduplicate identical HwMeta rows across models into HW_META_POOL[] so
    # experimental 28-model builds fit flash without merging model scopes.
    meta_pool = []
    meta_pool_idx = {}
    for _, rows in model_rows:
        for f in rows:
            if f not in meta_pool_idx:
                meta_pool_idx[f] = len(meta_pool)
                meta_pool.append(f)
    lines.append("static const HwMeta HW_META_POOL[] = {" +
                 ",".join(_fmt_meta(f, pool_idx) for f in meta_pool) + "};")
    lines.append(f"static const uint16_t HW_META_POOL_N = {len(meta_pool)};")
    mrows = []
    stable_set = set(NIBE_STABLE_MODELS)
    for m, rows in model_rows:
        want = normalize_model(m)
        idxs = ",".join(str(meta_pool_idx[f]) for f in rows)
        stable = 1 if m in stable_set else 0
        lines.append(f"static const uint16_t HW_MODEL_{want}[] = {{{idxs}}};")
        mrows.append(f'{{"{m}",HW_MODEL_{want},{len(rows)},{stable}}}')
    lines.append(f"static const HwModel HW_MODELS[] = {{{','.join(mrows)}}};")
    lines.append(f"static const uint8_t HW_MODELS_N = {len(models)};")
    lines.append(f"static const HwMeta HW_FALLBACK_META[] = {{{','.join(_fmt_meta(f, pool_idx) for f in frows)}}};")
    lines.append(f"static const uint8_t HW_FALLBACK_META_N = {len(frows)};")
    lines.append(f"static const uint16_t HW_DEFAULTS[] = {{{','.join(map(str, DEFAULT_ENABLED))}}};")
    lines.append(f"static const uint8_t HW_DEFAULTS_N = {len(DEFAULT_ENABLED)};")
    lines.append(f"static const uint8_t HW_MAX_SELECTION = {MAX_SELECTION};")
    names = [m for m, _ in model_rows]  # same order as HW_MODELS rows
    trows = []
    for i, m in enumerate(names):
        t = (transports or {}).get(m)
        if t is None:
            continue  # ponytail: no sidecar entry = no Modbus row, C++ treats as unsupported
        trows.append(f"{{{i},{int(t.get('baud', 9600))},"
                      f"{_PARITY_CODES.get(str(t.get('parity', 'NONE')).upper(), 0)},"
                      f"{int(t.get('address', 1))},{int(t.get('write_fc', 16))}}}")
    lines.append(f"static const HwTransport HW_TRANSPORTS[] = {{{','.join(trows)}}};")
    lines.append(f"static const uint8_t HW_TRANSPORTS_N = {len(trows)};")
    return "\n".join(lines) + "\n"
