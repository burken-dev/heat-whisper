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


def test_release_docs_document_register_safeguards():
    readme = _read("README.md")
    start = readme.index("### Register safeguards")
    end = readme.find("\n---", start)
    assert end != -1, "README safeguards section is not delimited"
    section = readme[start:end]
    lower = section.lower()
    for phrase in (
        "continuous actual-value timing",
        "timeout is required",
        "1..43200",
        "no timeout is prefilled",
        "six inactive templates",
        "guaranteed-safe",
        "persistent manual latch",
        "fail-closed",
        "elapsed time is unknown",
        "blocked",
        "restore pending",
        "manual retry",
        "never grants write permission",
        "does not replace the heat pump's built-in protections",
        "not a certified safety controller",
    ):
        assert phrase in lower, f"README safeguards section missing phrase {phrase!r}"
    for addr, fallback in (
        ("47011", "0"),
        ("47041", "1"),
        ("47370", "1"),
        ("47371", "1"),
        ("47387", "1"),
        ("48132", "0"),
    ):
        assert f"| `{addr}` | `{fallback}` |" in section, f"README missing template {addr}:{fallback}"
    assert "`43005`" in section and "excluded" in lower


def test_hil_checklist_documents_register_safeguards():
    text = _read("docs/testing/hardware-in-loop.md")
    lower = text.lower()
    for needle in (
        "47370",
        "fallback on",
        "short test timeout",
        "non-critical test window",
        "early on readback",
        "repeated off",
        "60-second per-register cooldown",
        "restoration never bypasses it",
        "latched: restore queued",
        "up to ~60s delay",
        "reboot retains the latch",
        "restart/reflash",
        "reset requires confirmed on",
        "rs485 loss",
        "inside the timeout window",
        "after step 8's confirmed on readback",
        "restart while off latches",
        "fresh latch cycle",
        "step 9's boot-latch",
        "template activation cannot alter read-only permission",
        "eeprom/write-count",
        "restore normal user settings",
    ):
        assert needle in lower, f"HIL checklist missing {needle!r}"


def test_changelog_documents_register_safeguards_without_claiming_hil():
    text = _read("CHANGELOG.md")
    assert "## [Unreleased]" in text
    unreleased = text.split("## [Unreleased]", 1)[1].split("\n## [", 1)[0]
    lower = unreleased.lower()
    assert "register safeguard" in lower
    assert "hardware-in-loop verification remains pending" in lower
    assert "hil passed" not in lower and "hardware-in-loop passed" not in lower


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
