## Summary

<!-- Describe what changed and why. -->

## Verification & Evidence

- [ ] `python3 scripts/validate_register_maps.py` passes (exit `0`).
- [ ] `python -m pytest tests/ -v` passes completely.
- [ ] `esphome config` passes for ESP32, ESP32-S3 RS485, and Pico W.
- [ ] `esphome compile` passes cleanly for ESP32, ESP32-S3 RS485, and Pico W (clearing `.esphome/build/heat-whisper` between boards).
- [ ] Any compatibility claim in `docs/nibe-compatibility.md` or `docs/integrations/*.md` includes dated hardware-in-loop evidence (`docs/testing/hardware-in-loop.md`); synthetic fixtures remain labeled `"origin": "synthetic"`.

## Security & Migration Notes

- [ ] Preserves P0 `UNCLAIMED` → `CLAIMED` → `CONTROL` boundaries, `Unlock Register Picker` gate, and `FINAL_VALIDATE_SCHEMA`.
- [ ] Updates `CHANGELOG.md` and `docs/nibe-security-migration.md` if security behavior, entities, or upgrade steps changed.
- [ ] Register map edits include `components/heatwhisper/models/PROVENANCE.md` updates.
