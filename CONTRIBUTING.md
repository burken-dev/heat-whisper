# Contributing to HeatWhisper

Thank you for helping improve HeatWhisper! All changes must preserve P0 security/correctness boundaries and follow honest evidence reporting.

## Development Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install pytest -r requirements.txt
```

## Required Local Checks

Run every check before opening a pull request:

```bash
python3 scripts/validate_register_maps.py
python -m pytest tests/ -v
esphome config heatwhisper_esp32.yaml
esphome config heatwhisper_esp32_s3_rs485.yaml
esphome config heatwhisper_pico_w.yaml
rm -rf .esphome/build/heat-whisper && esphome compile heatwhisper_esp32.yaml
rm -rf .esphome/build/heat-whisper && esphome compile heatwhisper_esp32_s3_rs485.yaml
rm -rf .esphome/build/heat-whisper && esphome compile heatwhisper_pico_w.yaml
```

*(Note: all three board configs share `name: heat-whisper`, so `.esphome/build/heat-whisper` must be cleared between compiles.)*

## Register Map & Hardware Evidence Rules

- **Provenance:** Any change to `components/heatwhisper/models/*.json` must pass `scripts/validate_register_maps.py` and update `components/heatwhisper/models/PROVENANCE.md` with source, revision, and transformations.
- **Scope:** Keep stable scope limited to verified **NIBE F/VVM** models (`NIBE_STABLE_MODELS`). New non-NIBE models or unverified protocols belong behind `experimental_models: true`.
- **Evidence hygiene:**
  - Synthetic wire tests must live in fixtures labeled `"origin": "synthetic"` with `"synthetic": true`.
  - Compatibility table rows in `docs/nibe-compatibility.md` and `docs/integrations/*.md` remain `pending` until a tester completes `docs/testing/hardware-in-loop.md` on real hardware and submits a dated record.

## Release Trust Checklist (Maintainers)

Before tagging or publishing a release:

1. Require hardware 2FA / security keys on all GitHub maintainer accounts with tag or workflow permissions.
2. Enforce protected release tags (`v*`) and review every change to `.github/workflows/*.yml`, `scripts/stamp_manifest.py`, or `packages/ota_update.yaml` by a second maintainer where applicable.
3. Verify CI passes cleanly on all checks (`validate_register_maps.py`, `pytest`, `esphome config`, and all three `esphome compile` targets).
4. Use beta tags (`scripts/release.sh beta auto`) for soak testing before promoting stable (`scripts/release.sh stable patch|minor|major`).
5. Never publish manually built or untrusted local binaries to GitHub Releases or GitHub Pages — only release artifacts built cleanly by the protected CI workflow from tagged commits.
6. Update `CHANGELOG.md` (including any security or entity migration notes) and run `docs/testing/hardware-in-loop.md` before signing off stable hardware releases.
