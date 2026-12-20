# tests/test_release_docs.py — validates Task 6 governance, release, and security documentation contracts.
import os
import yaml

REPO = os.path.join(os.path.dirname(__file__), "..")


def _read(rel):
    return open(os.path.join(REPO, rel), encoding="utf-8").read()


def test_changelog_has_unreleased_p0_migration_notes():
    text = _read("CHANGELOG.md")
    assert "## [Unreleased]" in text
    assert "UNCLAIMED" in text and "CLAIMED" in text and "CONTROL" in text
    assert "Unlock Register Picker" in text
    assert "nibe-security-migration.md" in text


def test_security_md_covers_threat_model_pairing_and_trust_boundary():
    text = _read("SECURITY.md")
    assert "Not for internet exposure" in text or "not for internet exposure" in text.lower()
    assert "Supported Versions" in text
    assert "Improv over USB" in text
    assert "security_universal.yaml" in text and "security_hardened.yaml" in text
    assert "HTTPS" in text
    assert "Security Advisories" in text


def test_contributing_md_covers_checks_and_release_trust():
    text = _read("CONTRIBUTING.md")
    for cmd in ("pytest", "validate_register_maps.py", "esphome config", "esphome compile"):
        assert cmd in text
    assert "docs/testing/hardware-in-loop.md" in text
    assert "2FA" in text and "protected" in text.lower()


def test_issue_and_pr_templates_exist_and_parse():
    for name in ("bug_report.yml", "model_compatibility.yml", "security_report.yml"):
        path = os.path.join(REPO, ".github", "ISSUE_TEMPLATE", name)
        assert os.path.exists(path), name
        data = yaml.safe_load(open(path, encoding="utf-8"))
        assert isinstance(data, dict) and data.get("body")
        ids = {item.get("id") for item in data["body"] if isinstance(item, dict) and item.get("id")}
        for field in ("model", "pump_firmware", "board", "fw_version", "security_mode", "diagnostics"):
            assert field in ids, f"{name} missing field {field}"

    pr = _read(".github/PULL_REQUEST_TEMPLATE.md")
    assert "validate_register_maps.py" in pr
    assert "CHANGELOG.md" in pr and "nibe-security-migration.md" in pr
    assert "docs/nibe-compatibility.md" in pr


def test_readme_links_support_and_security_docs():
    readme = _read("README.md")
    for needle in (
        "NIBE F/VVM stable",
        "experimental_models: true",
        "UNCLAIMED",
        "CLAIMED",
        "CONTROL",
        "Unlock Register Picker",
        "docs/nibe-security-migration.md",
        "docs/nibe-compatibility.md",
        "docs/protocol-references.md",
        "docs/testing/hardware-in-loop.md",
        "5.2.4",
        "> 3000",
        "230/400 V",
        "GPIO0",
        "SECURITY.md",
        "CONTRIBUTING.md",
        "CHANGELOG.md",
        "Not for internet exposure",
        "HTTPS",
    ):
        assert needle in readme, f"README missing {needle!r}"
