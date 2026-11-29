# tests/test_web_flasher.py — Milestone 1 onboarding docs, web flasher UI, and GitHub Pages assets.
import os
import re

REPO = os.path.join(os.path.dirname(__file__), "..")


def _read(rel):
    return open(os.path.join(REPO, rel), encoding="utf-8").read()


def test_index_html_pins_esp_web_tools_and_removes_stale_placeholders():
    html = _read("index.html")
    assert re.search(
        r"https://unpkg\.com/esp-web-tools@10\.\d+\.\d+/dist/web/install-button\.js\?module",
        html,
    )
    assert "esp-web-tools@10/" not in html
    assert "<user>" not in html
    assert "&lt;user&gt;" not in html
    assert "reference-only in P0" not in html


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
    for img in ("waveshare_esp32_s3.jpg", "wiring_esp32_s3_f750.png"):
        assert f"./pics/{img}" in html
        assert os.path.exists(os.path.join(REPO, "docs", "pics", img))
        assert img in yml
    assert '"$DEST/pics/"' in yml
    assert '"$OTHER/pics/"' in yml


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
        "FC01",
        "FC02",
        "FC16",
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
    assert ".hero-img, .wiring-img" not in html
    assert re.search(
        r'<a\b[^>]*href="\./pics/waveshare_esp32_s3\.jpg"[^>]*>\s*'
        r'<img\b[^>]*class="hero-img"[^>]*src="\./pics/waveshare_esp32_s3\.jpg"[^>]*>\s*</a>',
        html,
    )
    hero_css_match = re.search(r"^\s*\.hero-img\s*\{([^}]*)\}", html, re.DOTALL | re.MULTILINE)
    assert hero_css_match is not None
    hero_css = hero_css_match.group(1)
    assert re.search(r"width:\s*auto\s*;", hero_css)
    max_h_match = re.search(r"max-height:\s*(\d+)px\s*;", hero_css)
    assert max_h_match is not None
    assert int(max_h_match.group(1)) <= 260
