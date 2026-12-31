# tests/test_write_queue.py — host C++ unit tests for EEPROM-safe WriteQueue
# (deduplication, coalescing, cancellation, in-flight safety, cap eviction).
import os
import subprocess
import tempfile

REPO = os.path.join(os.path.dirname(__file__), "..")
WQ_H = os.path.join(REPO, "components", "heatwhisper", "write_queue.h")

HARNESS = r"""
#include "write_queue.h"
#include <cassert>
#include <cstdio>
using namespace esphome::heatwhisper;

int main() {
  // 1. Sub-20000 addresses dropped regardless of dedupe flag
  {
    WriteQueue q;
    assert(q.enqueue(19999, 1, true) == QueueResult::DROPPED_UNWRITABLE);
    assert(q.enqueue(10001, 1, false) == QueueResult::DROPPED_UNWRITABLE);
    assert(q.empty());
  }

  // 2. Cold boot (unknown register) always enqueues
  {
    WriteQueue q;
    assert(q.enqueue(47011, 0) == QueueResult::ENQUEUED);
    assert(q.size() == 1);
    assert(q.front().addr == 47011 && q.front().raw == 0);
  }

  // 3. Matching known pump readback is skipped as no-op; changed value enqueues
  {
    WriteQueue q;
    q.record_known(47011, 2);
    assert(q.enqueue(47011, 2) == QueueResult::SKIPPED_NOOP);
    assert(q.empty());
    assert(q.enqueue(47011, 3) == QueueResult::ENQUEUED);
    assert(q.size() == 1 && q.front().raw == 3);
  }

  // 4. Duplicate pending write skipped; rapid slider changes coalesce in place
  {
    WriteQueue q;
    q.record_known(47011, 0);
    assert(q.enqueue(47011, 1) == QueueResult::ENQUEUED);
    assert(q.enqueue(47011, 1) == QueueResult::SKIPPED_DUPE);
    assert(q.enqueue(47011, 2) == QueueResult::COALESCED);
    assert(q.enqueue(47011, 3) == QueueResult::COALESCED);
    assert(q.size() == 1 && q.front().raw == 3);
  }

  // 5. Pending write reverted back to known pump state cancels the queued write
  {
    WriteQueue q;
    q.record_known(47011, 0);
    assert(q.enqueue(47011, 2) == QueueResult::ENQUEUED);
    assert(q.enqueue(47011, 0) == QueueResult::CANCELLED);
    assert(q.empty());
  }

  // 6. pop_sent() does NOT mark value known until pump readback arrives;
  //    retry before readback re-enqueues, and matching readback triggers SKIPPED_NOOP.
  {
    WriteQueue q;
    q.record_known(47011, 0);
    assert(q.enqueue(47011, 2) == QueueResult::ENQUEUED);
    q.pop_sent();
    assert(q.empty());
    // Before readback: pump may have dropped/rejected 0x6B, so same target can retry
    assert(q.enqueue(47011, 2) == QueueResult::ENQUEUED);
    q.pop_sent();
    // Once readback confirms 2, repeating 2 is SKIPPED_NOOP
    q.record_known(47011, 2);
    assert(q.enqueue(47011, 2) == QueueResult::SKIPPED_NOOP);
    // Pump readback reveals pump stayed at 0 -> retry 2 enqueues
    q.record_known(47011, 0);
    assert(q.enqueue(47011, 2) == QueueResult::ENQUEUED);
    assert(q.size() == 1);
  }

  // 7. pop_failed() does NOT update last_raw_, allowing retry
  {
    WriteQueue q;
    q.record_known(47011, 0);
    assert(q.enqueue(47011, 2) == QueueResult::ENQUEUED);
    q.pop_failed();
    assert(q.empty());
    assert(q.enqueue(47011, 2) == QueueResult::ENQUEUED);
    assert(q.size() == 1);
  }

  // 8. In-flight Modbus write is never mutated; matching value skipped, change queues behind & coalesces
  {
    WriteQueue q;
    q.record_known(47011, 0);
    assert(q.enqueue(47011, 2) == QueueResult::ENQUEUED);
    // Now pending_[0] = {47011, 2} is in-flight
    assert(q.enqueue(47011, 2, true, true) == QueueResult::SKIPPED_DUPE);
    assert(q.size() == 1 && q.front().raw == 2);
    // New value queues at index 1 without touching in-flight index 0
    assert(q.enqueue(47011, 3, true, true) == QueueResult::ENQUEUED);
    assert(q.size() == 2 && q.front().raw == 2);
    // Further slider change coalesces index 1
    assert(q.enqueue(47011, 4, true, true) == QueueResult::COALESCED);
    assert(q.size() == 2 && q.front().raw == 2);
    // Reverting to in-flight value cancels index 1
    assert(q.enqueue(47011, 2, true, true) == QueueResult::CANCELLED);
    assert(q.size() == 1 && q.front().raw == 2);
    // Queue another value behind in-flight, finish in-flight, confirm next is sent
    assert(q.enqueue(47011, 5, true, true) == QueueResult::ENQUEUED);
    q.pop_sent();
    assert(q.size() == 1 && q.front().raw == 5);
  }

  // 9. Non-deduped one-shot command (45171 Reset Alarm) always enqueues and does not pollute last_raw_
  {
    WriteQueue q;
    assert(q.enqueue(45171, 1, false) == QueueResult::ENQUEUED);
    assert(q.enqueue(45171, 1, false) == QueueResult::ENQUEUED);
    assert(q.size() == 2);
    q.pop_sent();
    q.pop_sent();
    int32_t out = 0;
    assert(!q.lookup_known(45171, &out));
    assert(q.enqueue(45171, 1, false) == QueueResult::ENQUEUED);
  }

  // 10. Cap kMaxPending == 4: evicts oldest when full, never evicts in-flight index 0
  {
    WriteQueue q;
    static_assert(WriteQueue::kMaxPending == 4, "cap must stay 4");
    assert(q.enqueue(47011, 1) == QueueResult::ENQUEUED);
    assert(q.enqueue(47041, 2) == QueueResult::ENQUEUED);
    assert(q.enqueue(47370, 1) == QueueResult::ENQUEUED);
    assert(q.enqueue(47371, 1) == QueueResult::ENQUEUED);
    // Not in-flight: evicts 47011
    assert(q.enqueue(47387, 1, true, false) == QueueResult::EVICTED_OLDEST);
    assert(q.size() == 4 && q.front().addr == 47041);
    // Now 47041 is in-flight: evicts 47370 (index 1), keeps 47041 at index 0
    assert(q.enqueue(48132, 1, true, true) == QueueResult::EVICTED_OLDEST);
    assert(q.size() == 4 && q.front().addr == 47041);
    q.pop_sent();
    assert(q.front().addr == 47371);
  }

  // 11. Per-register 60s EEPROM write cooldown & independent register scheduling
  {
    WriteQueue q;
    static_assert(WriteQueue::kMinWriteIntervalMs == 60000, "cooldown must be 60s");
    q.record_known(47011, 1);
    assert(q.enqueue(47011, 2) == QueueResult::ENQUEUED);
    WriteRequest w{};
    assert(q.pop_ready(10000, &w) && w.addr == 47011 && w.raw == 2);
    assert(q.empty());
    assert(q.is_cooling_down(47011, 69999));
    assert(!q.is_cooling_down(47011, 70000));

    // Rapid oscillation within 60s cools down and coalesces in RAM without hitting EEPROM.
    assert(q.enqueue(47011, 0) == QueueResult::ENQUEUED);
    assert(q.enqueue(47011, 3) == QueueResult::COALESCED);
    assert(!q.pop_ready(25000, &w));
    assert(!q.pop_ready(69999, &w));
    assert(q.size() == 1 && q.front().raw == 3);

    // Independent register 48132 is NOT blocked by 47011 cooldown.
    assert(q.enqueue(48132, 2) == QueueResult::ENQUEUED);
    assert(q.pop_ready(25000, &w) && w.addr == 48132 && w.raw == 2);
    assert(q.size() == 1 && q.front().addr == 47011);

    // Non-deduped 45171 alarm reset bypasses cooldown immediately.
    assert(q.enqueue(45171, 1, false) == QueueResult::ENQUEUED);
    assert(q.pop_ready(25000, &w) && w.addr == 45171 && !w.dedupe);

    // Once 60s elapses, settled 47011 value pops ready.
    assert(q.pop_ready(70000, &w) && w.addr == 47011 && w.raw == 3);
    assert(q.empty());

    // Reverting to known state during cooldown cancels cleanly.
    q.record_known(47011, 3);
    assert(q.enqueue(47011, 5) == QueueResult::ENQUEUED);
    assert(!q.pop_ready(75000, &w));
    assert(q.enqueue(47011, 3) == QueueResult::CANCELLED);
    assert(q.empty());

    // Explicit clear_cooldown (used on 0x6C reject) unblocks immediate retry,
    // and uint32_t rollover preserves exact 60s interval.
    q.clear_cooldown(47011);
    assert(!q.is_cooling_down(47011, 75000));
    assert(q.enqueue(47011, 4) == QueueResult::ENQUEUED);
    assert(q.pop_ready(0xFFFFFF00u, &w) && w.addr == 47011);
    assert(q.is_cooling_down(47011, 0xFFFFFF00u + 59999u));
    assert(!q.is_cooling_down(47011, 0xFFFFFF00u + 60000u));
  }

  printf("write_queue harness ok\n");
  return 0;
}
"""


def _compile_and_run(source, marker):
    d = os.path.join(REPO, "components", "heatwhisper")
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "harness.cpp")
        exe = os.path.join(td, "harness")
        with open(src, "w") as fh:
            fh.write(source)
        p = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", src, "-o", exe, f"-I{d}"],
            capture_output=True, text=True)
        assert p.returncode == 0, f"compile failed:\n{p.stderr}"
        p = subprocess.run([exe], capture_output=True, text=True)
        assert p.returncode == 0, f"harness failed:\n{p.stdout}\n{p.stderr}"
        assert marker in p.stdout


def _run_restore_body(body):
    source = (
        "#include \"write_queue.h\"\n"
        "#include <cassert>\n"
        "#include <cstdio>\n"
        "using namespace esphome::heatwhisper;\n"
        "int main() {\n" + body + "\n"
        "  printf(\"queue restore harness ok\\n\");\n"
        "  return 0;\n"
        "}\n"
    )
    _compile_and_run(source, "queue restore harness ok")


def test_write_queue_header_compiles_and_passes_vectors():
    assert os.path.exists(WQ_H), "components/heatwhisper/write_queue.h missing"
    _compile_and_run(HARNESS, "write_queue harness ok")


def test_write_queue_header_has_no_esphome_deps():
    src = open(WQ_H).read()
    for bad in ("UARTDevice", "ESP_LOG", "App.", "Component.h", "uart/uart.h"):
        assert bad not in src, f"write_queue.h must stay host-compilable, found {bad}"


def test_heatwhisper_wires_write_queue():
    h = open(os.path.join(REPO, "components", "heatwhisper", "heatwhisper.h")).read()
    cpp = open(os.path.join(REPO, "components", "heatwhisper", "heatwhisper.cpp")).read()
    nibe_cpp = open(os.path.join(REPO, "components", "heatwhisper", "nibe_bus.cpp")).read()
    all_cpp = cpp + nibe_cpp
    assert '#include "write_queue.h"' in h
    assert "WriteQueue writes_;" in h
    assert "bool dedupe = true" in h
    assert "writes_.enqueue(" in h
    # on_value records pump readbacks for no-op dedupe
    on_val = nibe_cpp.split("void HeatWhisperComponent::on_value")[1] \
                     .split("void HeatWhisperComponent::record_bus_success_")[0]
    assert "writes_.record_known(" in on_val
    # TX paths use pop_sent on success and pop_failed on retry exhaustion
    # TX paths use pop_ready on normal TX and pop_failed on retry/revoke drain
    assert "writes_.pop_ready(" in all_cpp
    assert "writes_.pop_failed()" in all_cpp
    assert "writes_.pop()" not in all_cpp
    # The web reset path bypasses dedupe; static factory/adopted YAML has no reset button.
    assert "queue_write(45171, 1, false)" in cpp
    assert "queue_write(45171, 1)" not in all_cpp
    for name in ("base.yaml", "security_universal.yaml", "security_hardened.yaml"):
        profile = open(os.path.join(REPO, "packages", name)).read()
        assert "queue_write(45171, 1, false)" not in profile


def test_restore_cannot_be_overwritten_or_evicted():
    _run_restore_body(r"""
  {
    WriteQueue q;
    // A restoration coalesces an older external request for the same address
    // to the fallback raw and marks it SAFEGUARD_RESTORE.
    q.record_known(47011, 0);
    assert(q.enqueue(47011, 1) == QueueResult::ENQUEUED);
    assert(q.enqueue(47011, 2, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::COALESCED);
    assert(q.size() == 1);
    assert(q.front().raw == 2);
    assert(q.front().source == WriteSource::SAFEGUARD_RESTORE);
    // Subsequent external enqueues cannot change the pending restoration.
    assert(q.enqueue(47011, 3) == QueueResult::SKIPPED_DUPE);
    assert(q.size() == 1);
    assert(q.front().raw == 2);
    assert(q.front().source == WriteSource::SAFEGUARD_RESTORE);
  }
  {
    // A full queue evicts the oldest ordinary request before any restoration.
    WriteQueue q;
    assert(q.enqueue(47011, 2, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
    assert(q.enqueue(47041, 1) == QueueResult::ENQUEUED);
    assert(q.enqueue(47370, 1) == QueueResult::ENQUEUED);
    assert(q.enqueue(47371, 1) == QueueResult::ENQUEUED);
    assert(q.enqueue(47387, 1) == QueueResult::EVICTED_OLDEST);
    assert(q.size() == 4);
    assert(q.front().addr == 47011);
    assert(q.front().source == WriteSource::SAFEGUARD_RESTORE);
  }""")


def test_restore_has_ready_priority_and_normal_cooldown():
    _run_restore_body(r"""
  {
    WriteQueue q;
    q.record_known(47011, 0);
    q.record_known(48132, 0);
    // Ordinary request queued first, restoration queued second.
    assert(q.enqueue(48132, 2) == QueueResult::ENQUEUED);
    assert(q.enqueue(47011, 1, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
    WriteRequest w{};
    // Eligible restoration is selected before the older ordinary request.
    assert(q.pop_ready(10000, &w));
    assert(w.addr == 47011 && w.raw == 1);
    assert(w.source == WriteSource::SAFEGUARD_RESTORE);
    assert(q.size() == 1 && q.front().addr == 48132);
    assert(q.pop_ready(10000, &w));
    assert(w.addr == 48132 && w.source == WriteSource::EXTERNAL_WRITE);
    assert(q.empty());
    // Same-register restoration still waits out the 60s cooldown.
    assert(q.enqueue(47011, 1, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
    assert(!q.pop_ready(10000, &w));
    assert(q.size() == 1);
    assert(q.pop_ready(70000, &w));
    assert(w.addr == 47011 && w.source == WriteSource::SAFEGUARD_RESTORE);
    assert(q.empty());
  }""")


def test_restore_duplicate_marks_existing_request():
    _run_restore_body(r"""
  {
    WriteQueue q;
    assert(q.enqueue(47011, 2) == QueueResult::ENQUEUED);
    assert(q.front().source == WriteSource::EXTERNAL_WRITE);
    // A duplicate restoration with the same value upgrades the pending origin
    // so transmission hooks see SAFEGUARD_RESTORE.
    assert(q.enqueue(47011, 2, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::SKIPPED_DUPE);
    assert(q.size() == 1 && q.front().raw == 2);
    assert(q.front().source == WriteSource::SAFEGUARD_RESTORE);
  }""")


def test_full_restore_queue_reports_full():
    _run_restore_body(r"""
  {
    // Every entry is a restoration: no evictable ordinary entry exists.
    WriteQueue q;
    assert(q.enqueue(47011, 2, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
    assert(q.enqueue(47041, 2, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
    assert(q.enqueue(47370, 2, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
    assert(q.enqueue(47371, 2, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
    assert(q.enqueue(47387, 1) == QueueResult::DROPPED_FULL);
    assert(q.size() == 4);
    assert(q.front().source == WriteSource::SAFEGUARD_RESTORE);
  }
  {
    // In-flight external at index 0 plus three restorations: nothing evictable.
    WriteQueue q;
    assert(q.enqueue(47011, 1) == QueueResult::ENQUEUED);
    assert(q.enqueue(47041, 2, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
    assert(q.enqueue(47370, 2, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
    assert(q.enqueue(47371, 2, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
    assert(q.enqueue(47387, 1, true, true) == QueueResult::DROPPED_FULL);
    assert(q.size() == 4 && q.front().addr == 47011);
  }""")


def test_cancel_safeguard_restore():
    _run_restore_body(r"""
  {
    WriteQueue q;
    q.record_known(47011, 0);
    q.record_known(47041, 0);
    assert(q.enqueue(47011, 1) == QueueResult::ENQUEUED);
    assert(q.enqueue(47041, 2, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
    assert(q.enqueue(47370, 1, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
    assert(q.size() == 3);
    // Cancellation removes only the matching restoration; external and other
    // restorations are untouched.
    assert(q.cancel_safeguard_restore(47041) == true);
    assert(q.size() == 2);
    assert(q.front().addr == 47011);
    assert(q.front().source == WriteSource::EXTERNAL_WRITE);
    // No matching restoration: returns false and removes nothing.
    assert(q.cancel_safeguard_restore(47011) == false);
    assert(q.cancel_safeguard_restore(48132) == false);
    assert(q.size() == 2);
    assert(q.cancel_safeguard_restore(47370) == true);
    assert(q.size() == 1 && q.front().addr == 47011);
  }""")
