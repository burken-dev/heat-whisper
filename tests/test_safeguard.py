# tests/test_safeguard.py — host C++ unit tests for safeguard.h: templates,
# strict CSV parsing, persisted layout sizes, and the single-register timer
# state machine. No ESPHome deps (host-compilable seam).
import os
import subprocess
import tempfile

REPO = os.path.join(os.path.dirname(__file__), "..")
SAFEGUARD_H = os.path.join(REPO, "components", "heatwhisper", "safeguard.h")

HARNESS = r"""
#include "safeguard.h"
#include <cassert>
#include <cstdio>
#include <cstdint>
#include <string>
using namespace esphome::heatwhisper;

static bool known(uint16_t a) {
  return a == 47011 || a == 47041 || a == 47370 || a == 47371 ||
         a == 47387 || a == 48132 || (a >= 40000 && a <= 40100);
}

int main() {
  // ---- Step 1: templates, parser, persisted layouts ----

  // Persisted record layout invariants.
  static_assert(sizeof(SafeguardStoredEntry{}) == 12, "SafeguardStoredEntry size");
  static_assert(sizeof(HeatWhisperSafeguards{}) == 632, "HeatWhisperSafeguards size");

  // HwSafeguardTemplate has addr + fallback_raw only (no timeout field).
  static_assert(sizeof(HwSafeguardTemplate{}) == 8, "HwSafeguardTemplate size");

  // Six exact template pairs, no 43005.
  static_assert(HW_SAFEGUARD_TEMPLATES_N == 6, "template count");
  static_assert(HW_SAFEGUARD_TEMPLATES[0].addr == 47011 &&
                HW_SAFEGUARD_TEMPLATES[0].fallback_raw == 0, "t0");
  static_assert(HW_SAFEGUARD_TEMPLATES[1].addr == 47041 &&
                HW_SAFEGUARD_TEMPLATES[1].fallback_raw == 1, "t1");
  static_assert(HW_SAFEGUARD_TEMPLATES[2].addr == 47370 &&
                HW_SAFEGUARD_TEMPLATES[2].fallback_raw == 1, "t2");
  static_assert(HW_SAFEGUARD_TEMPLATES[3].addr == 47371 &&
                HW_SAFEGUARD_TEMPLATES[3].fallback_raw == 1, "t3");
  static_assert(HW_SAFEGUARD_TEMPLATES[4].addr == 47387 &&
                HW_SAFEGUARD_TEMPLATES[4].fallback_raw == 1, "t4");
  static_assert(HW_SAFEGUARD_TEMPLATES[5].addr == 48132 &&
                HW_SAFEGUARD_TEMPLATES[5].fallback_raw == 0, "t5");
  assert(safeguard_template_for(43005) == nullptr);
  assert(safeguard_template_for(47011) != nullptr &&
         safeguard_template_for(47011)->fallback_raw == 0);
  assert(safeguard_template_for(40004) == nullptr);
  static_assert(kMinSafeguardTimeoutMinutes == 1, "kMin");
  static_assert(kMaxSafeguardTimeoutMinutes == 43200, "kMax");

  {
    SafeguardConfig out[50]{};
    uint16_t cnt = 99;
    std::string bad;

    // Empty CSV -> count 0, valid zero-count configuration (not malformed).
    assert(parse_safeguards_csv("", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::OK);
    assert(cnt == 0);

    // 47370:1:60 -> addr 47370, fallback 1, timeout 3600.
    assert(parse_safeguards_csv("47370:1:60", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::OK);
    assert(cnt == 1 && out[0].addr == 47370 && out[0].fallback_raw == 1 &&
           out[0].timeout_sec == 3600);

    // Negative fallback preserved, minimum timeout 1 minute -> 60 seconds.
    assert(parse_safeguards_csv("47011:-10:1", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::OK);
    assert(cnt == 1 && out[0].addr == 47011 && out[0].fallback_raw == -10 &&
           out[0].timeout_sec == 60);

    // Maximum 43200 minutes -> 2592000 seconds.
    assert(parse_safeguards_csv("47370:1:43200", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::OK);
    assert(cnt == 1 && out[0].timeout_sec == 2592000);

    // Empty timeout (trailing colon) rejected.
    assert(parse_safeguards_csv("47370:1:", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::BAD_TOKEN);
    // Zero timeout rejected.
    assert(parse_safeguards_csv("47370:1:0", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::BAD_TOKEN);
    // Over-max timeout rejected.
    assert(parse_safeguards_csv("47370:1:43201", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::BAD_TOKEN);
    // Non-numeric tokens rejected.
    assert(parse_safeguards_csv("47370:abc:60", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::BAD_TOKEN);
    assert(parse_safeguards_csv("abc:1:60", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::BAD_TOKEN);
    assert(parse_safeguards_csv("47370:1:xyz", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::BAD_TOKEN);
    assert(parse_safeguards_csv("+47011:1:60", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::BAD_TOKEN);
    // Raw fallback overflow rejected (int32 range).
    assert(parse_safeguards_csv("47370:2147483648:60", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::BAD_TOKEN);
    assert(parse_safeguards_csv("47370:-2147483649:60", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::BAD_TOKEN);
    // int32 boundary fallback accepted.
    assert(parse_safeguards_csv("47370:-2147483648:60", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::OK);
    assert(out[0].fallback_raw == -2147483647 - 1);
    assert(parse_safeguards_csv("47370:2147483647:60", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::OK);
    assert(out[0].fallback_raw == 2147483647);
    // Duplicate addresses rejected.
    assert(parse_safeguards_csv("47011:1:60,47011:2:60", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::DUPLICATE_ADDR);
    // Unknown address rejected.
    assert(parse_safeguards_csv("49999:1:60", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::UNKNOWN_ADDR);
    assert(bad == "49999");
    // Missing fields rejected (only two fields).
    assert(parse_safeguards_csv("47370:1", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::BAD_TOKEN);
    // Extra field rejected.
    assert(parse_safeguards_csv("47370:1:60:9", known, out, &cnt, 50, &bad) ==
           SafeguardParseError::BAD_TOKEN);
    // More than 50 entries rejected.
    std::string csv51;
    for (uint16_t a = 40000; a < 40051; a++) {
      if (!csv51.empty()) csv51 += ',';
      csv51 += std::to_string(a) + ":1:1";
    }
    assert(parse_safeguards_csv(csv51, known, out, &cnt, 50, &bad) ==
           SafeguardParseError::TOO_MANY);
    // Exactly 50 entries accepted.
    std::string csv50;
    for (uint16_t a = 40000; a < 40050; a++) {
      if (!csv50.empty()) csv50 += ',';
      csv50 += std::to_string(a) + ":1:1";
    }
    assert(parse_safeguards_csv(csv50, known, out, &cnt, 50, &bad) ==
           SafeguardParseError::OK);
    assert(cnt == 50 && out[49].addr == 40049 && out[49].timeout_sec == 60);
  }

  // ---- Step 2: timer state machine ----

  {
    // SAFE -> OVERRIDE -> SAFE: fallback readback clears timestamp, later
    // ticks stay safe.
    SafeguardTimer t;
    t.configure(0, 3600, false);
    assert(t.phase() == SafeguardPhase::UNINITIALIZED);
    assert(!t.has_observation());
    assert(!t.external_write_allowed());
    assert(!t.observe(0, 1000));  // first == fallback -> SAFE
    assert(t.phase() == SafeguardPhase::SAFE);
    assert(t.external_write_allowed());
    assert(!t.observe(5, 2000));  // != fallback -> OVERRIDE
    assert(t.phase() == SafeguardPhase::OVERRIDE);
    assert(!t.observe(0, 3000));  // == fallback -> SAFE
    assert(t.phase() == SafeguardPhase::SAFE);
    assert(!t.tick(4000));
    assert(!t.tick(999999999u));
    assert(t.phase() == SafeguardPhase::SAFE);
  }

  {
    // Repeated fallback readbacks keep the timer stopped.
    SafeguardTimer t;
    t.configure(0, 60, false);
    t.observe(0, 0);
    for (uint32_t m = 1; m < 100; m++) {
      t.observe(0, m);
      assert(t.phase() == SafeguardPhase::SAFE);
    }
    assert(!t.tick(100000));
    assert(t.phase() == SafeguardPhase::SAFE);
  }

  {
    // Same and different non-fallback readbacks never move the original deadline.
    SafeguardTimer t;
    t.configure(0, 100, false);
    t.observe(0, 0);
    t.observe(1, 1000);  // OVERRIDE, since 1000, deadline 101000
    t.observe(2, 50000); // different non-fallback, since unchanged
    assert(t.phase() == SafeguardPhase::OVERRIDE);
    assert(t.remaining_seconds(51000) == 50);  // original deadline still holds
    assert(!t.tick(100999));  // 1 ms before -> no latch
    assert(t.phase() == SafeguardPhase::OVERRIDE);
    assert(t.tick(101000));   // exact deadline -> latch once
    assert(t.latched());
    assert(!t.tick(101000));
    assert(!t.tick(200000));
    assert(t.latched());
  }

  {
    // New non-fallback after a fallback readback receives a new full timeout.
    SafeguardTimer t;
    t.configure(0, 100, false);
    t.observe(0, 0);
    t.observe(1, 1000);   // OVERRIDE since 1000
    t.observe(0, 5000);   // SAFE
    t.observe(3, 10000);  // OVERRIDE since 10000, deadline 110000
    assert(!t.tick(109999));
    assert(t.phase() == SafeguardPhase::OVERRIDE);
    assert(t.tick(110000));
    assert(t.latched());
  }

  {
    // One millisecond before deadline does not latch; exact deadline latches once.
    SafeguardTimer t;
    t.configure(1, 60, false);
    t.observe(1, 1000);  // SAFE
    t.observe(0, 2000);  // OVERRIDE since 2000, deadline 62000
    assert(!t.tick(61999));
    assert(t.phase() == SafeguardPhase::OVERRIDE);
    assert(t.tick(62000));
    assert(t.latched());
    assert(!t.tick(62000));
  }

  {
    // Rollover: start near UINT32_MAX expires at the correct wrapped time.
    SafeguardTimer t;
    t.configure(0, 100, false);
    t.observe(0, 0);
    uint32_t near_max = 0xFFFFFFF0u;  // UINT32_MAX - 15
    t.observe(1, near_max);           // OVERRIDE since near_max
    assert(!t.tick(near_max + 99999));
    assert(t.phase() == SafeguardPhase::OVERRIDE);
    assert(t.tick(near_max + 100000));  // wraps
    assert(t.latched());
  }

  {
    // First-ever non-fallback from UNINITIALIZED latches immediately.
    SafeguardTimer t;
    t.configure(0, 100, false);
    assert(t.phase() == SafeguardPhase::UNINITIALIZED);
    assert(!t.external_write_allowed());
    assert(t.observe(5, 1000));  // newly latched transition
    assert(t.phase() == SafeguardPhase::LATCHED);
    assert(t.latched());
    assert(!t.external_write_allowed());

    // First-ever fallback from UNINITIALIZED enters SAFE.
    SafeguardTimer u;
    u.configure(0, 100, false);
    assert(!u.observe(0, 1000));
    assert(u.phase() == SafeguardPhase::SAFE);
  }

  {
    // Latched stays latched through fallback and non-fallback observations.
    SafeguardTimer t;
    t.configure(0, 100, false);
    t.observe(5, 0);  // UNINITIALIZED -> LATCHED
    assert(t.latched());
    t.observe(0, 1000);  // fallback while latched -> stays latched
    assert(t.latched());
    assert(!t.observe(5, 2000));  // non-fallback -> no new transition
    assert(t.latched());
    assert(!t.external_write_allowed());

    // clear_latch only after fallback observation.
    assert(!t.clear_latch());  // last observation was non-fallback
    assert(t.latched());
    t.observe(0, 3000);  // fallback observation
    assert(t.latched());  // still latched, but reset now available
    assert(t.clear_latch());
    assert(t.phase() == SafeguardPhase::SAFE);
    assert(t.external_write_allowed());
    // Fresh override cycle after reset.
    t.observe(1, 4000);
    assert(t.phase() == SafeguardPhase::OVERRIDE);
    assert(t.external_write_allowed());
  }

  {
    // clear_latch on a non-latched timer fails.
    SafeguardTimer t;
    t.configure(0, 100, false);
    t.observe(0, 0);  // SAFE
    assert(!t.clear_latch());
    assert(t.phase() == SafeguardPhase::SAFE);
  }

  {
    // Persisted latch (configure latched=true) enters LATCHED before any
    // observation, and clear_latch requires a fallback observation first.
    SafeguardTimer t;
    t.configure(0, 100, true);
    assert(t.phase() == SafeguardPhase::LATCHED);
    assert(t.latched());
    assert(!t.has_observation());
    assert(!t.clear_latch());  // no observation yet
    t.observe(0, 0);  // fallback, stays latched
    assert(t.latched());
    assert(t.clear_latch());
    assert(t.phase() == SafeguardPhase::SAFE);
  }

  {
    // observed_raw / has_observation accessors.
    SafeguardTimer t;
    t.configure(0, 100, false);
    assert(!t.has_observation());
    assert(t.observed_raw() == 0);
    t.observe(7, 0);
    assert(t.has_observation());
    assert(t.observed_raw() == 7);
  }

  {
    // remaining_seconds: 0 outside OVERRIDE, ceil within it.
    SafeguardTimer t;
    t.configure(0, 60, false);
    assert(t.remaining_seconds(9999) == 0);  // UNINITIALIZED
    t.observe(0, 0);
    assert(t.remaining_seconds(5000) == 0);  // SAFE
    t.observe(1, 1000);  // OVERRIDE, deadline 61000
    assert(t.remaining_seconds(1000) == 60);
    assert(t.remaining_seconds(1001) == 60);  // ceil
    assert(t.remaining_seconds(11000) == 50);
    assert(t.remaining_seconds(61000) == 0);  // past deadline
    assert(t.remaining_seconds(61001) == 0);
  }

  {
    // external_write_allowed: true only in SAFE and OVERRIDE.
    SafeguardTimer t;
    t.configure(0, 100, false);
    assert(!t.external_write_allowed());  // UNINITIALIZED
    t.observe(0, 0);
    assert(t.external_write_allowed());   // SAFE
    t.observe(1, 1000);
    assert(t.external_write_allowed());   // OVERRIDE
    assert(t.tick(101000));
    assert(!t.external_write_allowed());  // LATCHED
  }

  printf("safeguard harness ok\n");
  return 0;
}
"""


def test_safeguard_header_compiles_and_passes_vectors():
    assert os.path.exists(SAFEGUARD_H), "components/heatwhisper/safeguard.h missing"
    d = os.path.join(REPO, "components", "heatwhisper")
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "harness.cpp")
        exe = os.path.join(td, "harness")
        with open(src, "w") as fh:
            fh.write(HARNESS)
        p = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", src, "-o", exe, f"-I{d}"],
            capture_output=True, text=True)
        assert p.returncode == 0, f"compile failed:\n{p.stderr}"
        p = subprocess.run([exe], capture_output=True, text=True)
        assert p.returncode == 0, f"harness failed:\n{p.stdout}\n{p.stderr}"
        assert "safeguard harness ok" in p.stdout


def test_safeguard_header_has_no_esphome_deps():
    src = open(SAFEGUARD_H).read()
    for bad in ("UARTDevice", "ESP_LOG", "App.", "Component.h", "esphome/"):
        assert bad not in src, f"safeguard.h must stay host-compilable, found {bad}"
