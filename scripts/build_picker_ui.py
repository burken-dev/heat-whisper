#!/usr/bin/env python3
"""Deterministically compress components/heatwhisper/picker.html into picker_ui.h."""
import gzip
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML_PATH = os.path.join(REPO, "components", "heatwhisper", "picker.html")
HDR_PATH = os.path.join(REPO, "components", "heatwhisper", "picker_ui.h")


def format_header(gz: bytes) -> str:
    rows = []
    for i in range(0, len(gz), 16):
        chunk = ", ".join(f"0x{b:02X}" for b in gz[i : i + 16])
        rows.append(f"  {chunk},")
    body = "\n".join(rows)
    return (
        "// AUTO-GENERATED from components/heatwhisper/picker.html by scripts/build_picker_ui.py.\n"
        "// Do not edit directly; run: python3 scripts/build_picker_ui.py\n"
        "#pragma once\n"
        "#include <stddef.h>\n"
        "#include <stdint.h>\n"
        "namespace esphome {\n"
        "namespace heatwhisper {\n"
        "inline constexpr uint8_t HW_PICKER_HTML_GZ[] = {\n"
        f"{body}\n"
        "};\n"
        "inline constexpr size_t HW_PICKER_HTML_GZ_LEN = sizeof(HW_PICKER_HTML_GZ);\n"
        "}  // namespace heatwhisper\n"
        "}  // namespace esphome\n"
    )


def render_header(html_path: str = HTML_PATH) -> str:
    with open(html_path, "rb") as fh:
        raw = fh.read()
    gz = gzip.compress(raw, compresslevel=9, mtime=0)
    return format_header(gz)


def extract_gz_bytes(hdr_text: str) -> bytes | None:
    m = re.search(r"HW_PICKER_HTML_GZ\[\]\s*=\s*\{(.*?)\};", hdr_text, re.S)
    if not m:
        return None
    hex_tokens = re.findall(r"0x([0-9a-fA-F]{2})", m.group(1))
    if not hex_tokens:
        return None
    return bytes(int(h, 16) for h in hex_tokens)


def check_header(
    html_path: str = HTML_PATH,
    hdr_path: str = HDR_PATH,
    max_bytes: int = 10240,
) -> tuple[bool, str]:
    try:
        with open(html_path, "rb") as fh:
            want_raw = fh.read()
    except OSError as exc:
        return False, f"cannot read {html_path}: {exc}"
    try:
        with open(hdr_path, encoding="utf-8") as fh:
            have_text = fh.read()
    except OSError as exc:
        return False, f"cannot read {hdr_path}: {exc}"

    have_bytes = extract_gz_bytes(have_text)
    if not have_bytes or len(have_bytes) >= max_bytes:
        return False, f"{hdr_path} payload invalid or exceeds {max_bytes} bytes"
    if have_text != format_header(have_bytes):
        return False, f"{hdr_path} header formatting is out of date; run: python3 scripts/build_picker_ui.py"
    try:
        have_raw = gzip.decompress(have_bytes)
    except OSError as exc:
        return False, f"{hdr_path} gzip payload corrupt ({exc}); run: python3 scripts/build_picker_ui.py"
    if have_raw != want_raw:
        return False, f"{hdr_path} is out of date; run: python3 scripts/build_picker_ui.py"
    return True, ""


def main(argv=None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if args == ["--check"]:
        ok, err = check_header()
        if not ok:
            print(err, file=sys.stderr)
            return 1
        return 0
    if args:
        print("usage: build_picker_ui.py [--check]", file=sys.stderr)
        return 2
    want = render_header()
    with open(HDR_PATH, "w", encoding="utf-8") as fh:
        fh.write(want)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
