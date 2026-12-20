#!/usr/bin/env python3
"""Deterministically compress components/heatwhisper/picker.html into picker_ui.h."""
import gzip
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML_PATH = os.path.join(REPO, "components", "heatwhisper", "picker.html")
HDR_PATH = os.path.join(REPO, "components", "heatwhisper", "picker_ui.h")


def render_header() -> str:
    with open(HTML_PATH, "rb") as fh:
        raw = fh.read()
    gz = gzip.compress(raw, compresslevel=9, mtime=0)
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


def main(argv=None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    want = render_header()
    if args == ["--check"]:
        try:
            with open(HDR_PATH, encoding="utf-8") as fh:
                have = fh.read()
        except OSError:
            have = ""
        if have != want:
            print(
                f"{HDR_PATH} is out of date; run: python3 scripts/build_picker_ui.py",
                file=sys.stderr,
            )
            return 1
        return 0
    if args:
        print("usage: build_picker_ui.py [--check]", file=sys.stderr)
        return 2
    with open(HDR_PATH, "w", encoding="utf-8") as fh:
        fh.write(want)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
