# tests/test_web_flasher.py — Milestone 1 onboarding docs, web flasher UI, and GitHub Pages assets.
import hashlib
import os
import re

REPO = os.path.join(os.path.dirname(__file__), "..")


def _read(rel):
    return open(os.path.join(REPO, rel), encoding="utf-8").read()


def test_index_html_pins_esp_web_tools_and_removes_stale_placeholders():
    html = _read("index.html")
    assert "unpkg.com" not in html
    assert '<script type="module" src="./esp-web-tools/install-button.js"></script>' in html
    assert "esp-web-tools@10/" not in html
    assert "<user>" not in html
    assert "&lt;user&gt;" not in html
    assert "reference-only in P0" not in html


def test_self_hosted_esp_web_tools_bundle_is_complete_and_deployed():
    ewt_dir = os.path.join(REPO, "web", "esp-web-tools")
    btn = os.path.join(ewt_dir, "install-button.js")
    assert os.path.exists(btn)
    assert os.path.exists(os.path.join(ewt_dir, "LICENSE"))
    assert _read("web/esp-web-tools/VERSION").strip() == "10.5.2"
    assert hashlib.sha256(open(btn, "rb").read()).hexdigest() == (
        "6838875cf08da30226350e4a09c47613f08dc35173b5347231ab92b0b406f0e3"
    )

    js_files = {f for f in os.listdir(ewt_dir) if f.endswith(".js")}
    assert len(js_files) == 24
    for fname in sorted(js_files):
        txt = open(os.path.join(ewt_dir, fname), encoding="utf-8").read()
        for bad in ("unpkg.com", "jsdelivr", "cdnjs"):
            assert bad not in txt
        for m in re.finditer(r"""(?:from\s*|import\s*\(\s*)["']([^"']+)["']""", txt):
            spec = m.group(1)
            assert spec.startswith("./"), f"external/bare import in {fname}: {spec}"
            assert spec[2:] in js_files, f"missing relative chunk in {fname}: {spec}"

    yml = _read(".github/workflows/build.yml")
    assert 'cp -r web/esp-web-tools "$DEST/"' in yml
    assert 'cp -r web/esp-web-tools "$OTHER/"' in yml
    refresh = _read(".github/workflows/pages-refresh.yml")
    assert 'cp -r web/esp-web-tools "$dest/"' in refresh


def test_index_html_has_channel_switcher_manifest_and_webserial_notice():
    html = _read("index.html")
    assert "./manifest.json" in html
    assert "./beta/" in html
    assert "../" in html
    assert "'serial' in navigator" in html or '"serial" in navigator' in html
    assert "<details" in html


def test_index_html_embeds_pics_and_build_yml_copies_to_both_channels():
    html = _read("index.html")
    yml = _read(".github/workflows/build.yml")
    assert "./pics/wiring_esp32_s3_f750.png" in html
    assert os.path.exists(os.path.join(REPO, "docs", "pics", "wiring_esp32_s3_f750.png"))
    assert os.path.exists(os.path.join(REPO, "docs", "pics", "waveshare_esp32_s3.jpg"))
    assert "waveshare_esp32_s3.jpg" not in html
    assert "waveshare_esp32_s3.jpg" not in yml
    assert 'cp docs/pics/wiring_esp32_s3_f750.png "$DEST/pics/"' in yml
    assert 'cp docs/pics/wiring_esp32_s3_f750.png "$OTHER/pics/"' in yml


def test_build_yml_splits_pages_build_and_deploy_jobs():
    import yaml

    data = yaml.safe_load(_read(".github/workflows/build.yml"))
    jobs = data["jobs"]
    assert "pages-build" in jobs and "pages" in jobs
    assert jobs["pages"]["needs"] == "pages-build"
    build_uses = [step.get("uses", "") for step in jobs["pages-build"]["steps"]]
    deploy_uses = [step.get("uses", "") for step in jobs["pages"]["steps"]]
    assert any(u.startswith("actions/upload-pages-artifact@") for u in build_uses)
    assert any(u.startswith("actions/deploy-pages@") for u in deploy_uses)
    assert not any(u.startswith("actions/upload-pages-artifact@") for u in deploy_uses)


def test_readme_links_advanced_hardware_and_complete_entities():
    adv = _read("docs/advanced-hardware.md")
    for needle in (
        "heatwhisper_esp32.yaml",
        "heatwhisper_pico_w.yaml",
        ".uf2",
        "BOOTSEL",
        "flow_control_pin",
        "packages/security_hardened.yaml",
        "mqtt:",
        "experimental_models: true",
        "SMO40",
    ):
        assert needle in adv, f"docs/advanced-hardware.md missing {needle!r}"

    readme = _read("README.md")
    assert "docs/advanced-hardware.md" in readme
    assert "docs/pics/waveshare_esp32_s3.jpg" in readme
    assert "docs/pics/wiring_esp32_s3_f750.png" in readme
    assert "select.heatwhisper_update_channel" in readme
    assert "switch.heatwhisper_unlock_firmware_upload" in readme
    headings = [line for line in readme.splitlines() if re.match(r"^#{1,6}\s+Troubleshooting\b", line)]
    assert len(headings) == 1


def test_waveshare_image_is_downsized_and_clickable():
    readme = _read("README.md")
    assert not re.search(r"!\[[^\]]*\]\(docs/pics/waveshare_esp32_s3\.jpg\)", readme)
    readme_match = re.search(
        r'<a\b[^>]*href="docs/pics/waveshare_esp32_s3\.jpg"[^>]*>\s*'
        r'<img\b[^>]*src="docs/pics/waveshare_esp32_s3\.jpg"[^>]*width="(\d+)"[^>]*>\s*</a>',
        readme,
    )
    assert readme_match is not None
    assert int(readme_match.group(1)) <= 120

    html = _read("index.html")
    for removed in ("waveshare_esp32_s3.jpg", "hero-img", "hero-figure", "hero-grid"):
        assert removed not in html
    assert re.search(
        r'<a\b[^>]*href="\./pics/wiring_esp32_s3_f750\.png"[^>]*target="_blank"[^>]*>\s*'
        r'<img\b[^>]*class="wiring-img"[^>]*src="\./pics/wiring_esp32_s3_f750\.png"[^>]*>\s*</a>',
        html,
    )
    assert "cursor: zoom-in" in html
    assert "Click to enlarge" in html


def test_pages_refresh_workflow_rebuilds_both_channels_on_flasher_updates():
    import yaml

    raw = _read(".github/workflows/pages-refresh.yml")
    data = yaml.safe_load(raw)
    triggers = data.get(True) or data.get("on")
    assert "workflow_dispatch" in triggers
    assert triggers["push"]["branches"] == ["main"]
    assert "index.html" in triggers["push"]["paths"]
    assert "web/**" in triggers["push"]["paths"]
    assert "docs/pics/**" in triggers["push"]["paths"]

    jobs = data["jobs"]
    assert "pages-build" in jobs and "pages" in jobs
    assert jobs["pages"]["needs"] == "pages-build"
    assert jobs["pages"]["concurrency"]["group"] == "pages"
    build_uses = [step.get("uses", "") for step in jobs["pages-build"]["steps"]]
    deploy_uses = [step.get("uses", "") for step in jobs["pages"]["steps"]]
    assert any(u.startswith("actions/upload-pages-artifact@") for u in build_uses)
    assert any(u.startswith("actions/deploy-pages@") for u in deploy_uses)
    assert not any(u.startswith("actions/upload-pages-artifact@") for u in deploy_uses)

    assert "docs/pics/wiring_esp32_s3_f750.png" in raw
    assert "scripts/stamp_manifest.py" in raw
    assert "https://burken-dev.github.io/heat-whisper" in raw
    assert "https://burken-dev.github.io/heat-whisper/beta" in raw
    assert "waveshare_esp32_s3.jpg" not in raw
