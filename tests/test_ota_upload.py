# tests/test_ota_upload.py — host C++ tests for HA-gated web .ota.bin upload & isolation.
import json
import os
import subprocess
from tests.test_runtime_catalog import COMPONENT_CPP_PATHS, STUBS

REPO = os.path.join(os.path.dirname(__file__), "..")
COMP = os.path.join(REPO, "components", "heatwhisper")

OTA_FACTORY_STUB = """\
#pragma once
#include <cstddef>
#include <cstdint>
#include <memory>
#include <vector>
namespace esphome::ota {
enum OTAResponseTypes {
  OTA_RESPONSE_OK = 0x00,
  OTA_RESPONSE_ERROR_MAGIC = 0x80,
  OTA_RESPONSE_ERROR_WRITING_FLASH = 0x83,
  OTA_RESPONSE_ERROR_UPDATE_END = 0x84,
};
enum OTAType { OTA_TYPE_UPDATE_APP = 0 };
struct FakeOtaState {
  int begin_calls = 0;
  size_t begin_size = 0;
  std::vector<uint8_t> data;
  int end_calls = 0;
  int abort_calls = 0;
  OTAResponseTypes begin_result = OTA_RESPONSE_OK;
  OTAResponseTypes write_result = OTA_RESPONSE_OK;
  OTAResponseTypes end_result = OTA_RESPONSE_OK;
  int fail_write_on_call = -1;
  int write_calls = 0;
  void reset() { *this = FakeOtaState{}; }
};
inline FakeOtaState g_fake_ota;
class FakeOTABackend {
 public:
  OTAResponseTypes begin(size_t image_size, OTAType = OTA_TYPE_UPDATE_APP) {
    g_fake_ota.begin_calls++;
    g_fake_ota.begin_size = image_size;
    return g_fake_ota.begin_result;
  }
  OTAResponseTypes write(uint8_t *data, size_t len) {
    g_fake_ota.write_calls++;
    if (g_fake_ota.fail_write_on_call == g_fake_ota.write_calls) {
      return g_fake_ota.write_result;
    }
    if (g_fake_ota.write_result != OTA_RESPONSE_OK && g_fake_ota.fail_write_on_call < 0) {
      return g_fake_ota.write_result;
    }
    g_fake_ota.data.insert(g_fake_ota.data.end(), data, data + len);
    return OTA_RESPONSE_OK;
  }
  OTAResponseTypes end() {
    g_fake_ota.end_calls++;
    return g_fake_ota.end_result;
  }
  void abort() { g_fake_ota.abort_calls++; }
};
using OTABackendPtr = std::unique_ptr<FakeOTABackend>;
inline OTABackendPtr make_ota_backend() { return std::make_unique<FakeOTABackend>(); }
}  // namespace esphome::ota
"""

HARNESS = r"""
#include "heatwhisper.h"
#include "picker.h"
#include "picker_ui.h"
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <vector>

using namespace esphome;
using namespace esphome::heatwhisper;

static bool has_switch(const char *name) {
  return std::find(App.switches.begin(), App.switches.end(), name) != App.switches.end();
}

class TestHW : public HeatWhisperComponent {
 public:
  using HeatWhisperComponent::ota_unlock_switch_;
  using HeatWhisperComponent::picker_unlock_switch_;
};

static void set_ota_switch(TestHW &hw, bool on) {
  esphome::switch_::Switch *sw = hw.ota_unlock_switch_;
  sw->write_state(on);
}

static std::string fetch_json(HeatWhisperPickerHandler &h) {
  AsyncWebServerRequest r;
  r.method_ = HTTP_GET;
  r.url_ = "/heatwhisper/registers";
  r.args_["format"] = "json";
  h.handleRequest(&r);
  assert(r.last_code_ == 200);
  return r.last_body_;
}

static AsyncWebServerRequest post_form(HeatWhisperPickerHandler &h, const std::string &url,
                                       const std::map<std::string, std::string> &args = {}) {
  AsyncWebServerRequest r;
  r.method_ = HTTP_POST;
  r.url_ = url;
  r.args_ = args;
  r.headers_["X-HeatWhisper-Request"] = "1";
  assert(h.canHandle(&r));
  h.handleRequest(&r);
  return r;
}

static AsyncWebServerRequest post_ota(HeatWhisperPickerHandler &h, const std::vector<uint8_t> &payload,
                                      size_t chunk_size = 64,
                                      const std::map<std::string, std::string> &headers = {{"X-HeatWhisper-Request", "1"}}) {
  AsyncWebServerRequest r;
  r.method_ = HTTP_POST;
  r.url_ = "/heatwhisper/ota/upload";
  r.headers_ = headers;
  assert(h.canHandle(&r));
  for (size_t off = 0; off < payload.size(); off += chunk_size) {
    size_t n = std::min(chunk_size, payload.size() - off);
    h.handleBody(&r, const_cast<uint8_t *>(payload.data() + off), n, off, payload.size());
  }
  h.handleRequest(&r);
  return r;
}

int main() {
  stub_millis = 1000;

  // 1. Universal registers both Unlock switches; hardened omits Unlock Firmware Upload.
  {
    App.switches.clear();
    TestHW hardened;
    hardened.set_security_profile(SecurityProfile::HARDENED);
    hardened.set_api_provisioned_for_test(true);
    hardened.setup();
    assert(!hardened.ota_upload_supported());
    assert(hardened.ota_unlock_switch_ == nullptr);
    assert(has_switch("Unlock Register Picker"));
    assert(!has_switch("Unlock Firmware Upload"));

    web_server_base::WebServerBase wb;
    HeatWhisperPickerHandler hh(&wb, &hardened);
    auto r = post_ota(hh, {1, 2, 3, 4});
    assert(r.last_code_ == 404);
    assert(ota::g_fake_ota.begin_calls == 0);
    auto js = fetch_json(hh);
    assert(js.find("\"ota_upload_supported\":0") != std::string::npos);
    assert(js.find("\"ota_upload_unlocked\":0") != std::string::npos);
  }

  // 2. Universal setup + UNCLAIMED denial + switch isolation.
  App.switches.clear();
  App.reboot_count = 0;
  ota::g_fake_ota.reset();

  TestHW hw;
  hw.set_security_profile(SecurityProfile::UNIVERSAL);
  hw.set_api_provisioned_for_test(false);
  hw.setup();
  assert(hw.ota_upload_supported());
  assert(hw.ota_unlock_switch_ != nullptr);
  assert(has_switch("Unlock Register Picker"));
  assert(has_switch("Unlock Firmware Upload"));

  web_server_base::WebServerBase wb;
  HeatWhisperPickerHandler handler(&wb, &hw);
  assert(!handler.isRequestHandlerTrivial());

  // HTML exposes gzipped firmware upload UI.
  {
    AsyncWebServerRequest r;
    r.method_ = HTTP_GET;
    r.url_ = "/heatwhisper/registers";
    assert(handler.canHandle(&r));
    handler.handleRequest(&r);
    assert(r.last_code_ == 200);
    assert(r.last_content_type_ == "text/html; charset=utf-8");
    assert(r.last_headers_["Content-Encoding"] == "gzip");
    assert(r.last_body_.size() == HW_PICKER_HTML_GZ_LEN);
    assert(r.last_body_.size() >= 2 &&
           (uint8_t) r.last_body_[0] == 0x1F &&
           (uint8_t) r.last_body_[1] == 0x8B);
  }

  // UNCLAIMED rejects both unlock switch and OTA upload with 403.
  set_ota_switch(hw, true);
  assert(!hw.ota_upload_unlocked());
  {
    auto r = post_ota(handler, {0xE9, 0x01, 0x02, 0x03});
    assert(r.last_code_ == 403);
    assert(ota::g_fake_ota.begin_calls == 0);
  }

  // Claim device; test switch isolation (picker switch does NOT unlock OTA, OTA does NOT unlock picker).
  hw.set_api_provisioned_for_test(true);
  assert(fetch_json(handler).find("\"ota_upload_supported\":1,\"ota_upload_unlocked\":0") != std::string::npos);

  hw.set_picker_unlocked(true);
  assert(hw.picker_unlocked());
  assert(!hw.ota_upload_unlocked());
  assert(post_ota(handler, {0xE9, 0x01, 0x02, 0x03}).last_code_ == 403);
  assert(ota::g_fake_ota.begin_calls == 0);

  hw.set_picker_unlocked(false);
  set_ota_switch(hw, true);
  assert(hw.ota_upload_unlocked());
  assert(!hw.picker_unlocked());
  assert(fetch_json(handler).find("\"ota_upload_supported\":1,\"ota_upload_unlocked\":1") != std::string::npos);
  assert(post_form(handler, "/heatwhisper/registers/save", {{"addrs", "40004"}}).last_code_ == 403);
  assert(post_form(handler, "/heatwhisper/control/enable", {{"model", "F750"}}).last_code_ == 403);

  // Empty upload rejected 400 when unlocked without touching backend.
  {
    AsyncWebServerRequest r;
    r.method_ = HTTP_POST;
    r.url_ = "/heatwhisper/ota/upload";
    r.headers_["X-HeatWhisper-Request"] = "1";
    handler.handleRequest(&r);
    assert(r.last_code_ == 400);
    assert(ota::g_fake_ota.begin_calls == 0);
    assert(hw.ota_upload_unlocked());
  }

  // 3. Successful chunked upload -> 200, immediate one-shot relock on loop(), reboot after 500ms.
  {
    ota::g_fake_ota.reset();
    std::vector<uint8_t> payload(200);
    for (size_t i = 0; i < payload.size(); i++) payload[i] = (uint8_t) (i ^ 0xA5);
    auto r = post_ota(handler, payload, 70);
    assert(r.last_code_ == 200);
    assert(ota::g_fake_ota.begin_calls == 1);
    assert(ota::g_fake_ota.begin_size == 200);
    assert(ota::g_fake_ota.data == payload);
    assert(ota::g_fake_ota.end_calls == 1);
    assert(ota::g_fake_ota.abort_calls == 0);

    hw.loop();
    assert(!hw.ota_upload_unlocked());  // one-shot auto-relock
    assert(App.reboot_count == 0);
    stub_millis += 499;
    hw.loop();
    assert(App.reboot_count == 0);
    stub_millis += 1;
    hw.loop();
    assert(App.reboot_count == 1);
  }

  // 4. Write failure mid-stream aborts backend, returns 400, relocks, does NOT reboot.
  {
    ota::g_fake_ota.reset();
    ota::g_fake_ota.write_result = ota::OTA_RESPONSE_ERROR_MAGIC;
    ota::g_fake_ota.fail_write_on_call = 2;
    App.reboot_count = 0;

    set_ota_switch(hw, true);
    assert(hw.ota_upload_unlocked());
    std::vector<uint8_t> bad(180, 0x55);
    auto r = post_ota(handler, bad, 64);
    assert(r.last_code_ == 400);
    assert(ota::g_fake_ota.begin_calls == 1);
    assert(ota::g_fake_ota.write_calls == 2);
    assert(ota::g_fake_ota.abort_calls == 1);
    assert(ota::g_fake_ota.end_calls == 0);
    hw.loop();
    assert(!hw.ota_upload_unlocked());
    stub_millis += 1000;
    hw.loop();
    assert(App.reboot_count == 0);
  }

  // 5. Rollover-safe 5-minute (300000ms) auto-lock timeout.
  {
    stub_millis = 0xFFFFFF00U;
    set_ota_switch(hw, true);
    assert(hw.ota_upload_unlocked());
    stub_millis = 0xFFFFFF00U + kOtaUploadUnlockTimeoutMs - 1U;
    hw.loop();
    assert(hw.ota_upload_unlocked());
    stub_millis += 1U;
    hw.loop();
    assert(!hw.ota_upload_unlocked());
  }

  // 6. Concurrent second upload request while in flight gets 409 without breaking req1.
  {
    ota::g_fake_ota.reset();
    stub_millis = 10000;
    set_ota_switch(hw, true);
    AsyncWebServerRequest req1, req2;
    req1.method_ = HTTP_POST; req1.url_ = "/heatwhisper/ota/upload";
    req1.headers_["X-HeatWhisper-Request"] = "1";
    req2.method_ = HTTP_POST; req2.url_ = "/heatwhisper/ota/upload";
    req2.headers_["X-HeatWhisper-Request"] = "1";
    std::vector<uint8_t> part1(64, 0xE9), part2(64, 0x11), other(32, 0xFF);
    handler.handleBody(&req1, part1.data(), part1.size(), 0, 128);
    handler.handleBody(&req2, other.data(), other.size(), 0, 32);
    handler.handleRequest(&req2);
    assert(req2.last_code_ == 409);
    assert(ota::g_fake_ota.abort_calls == 0);

    handler.handleBody(&req1, part2.data(), part2.size(), 64, 128);
    handler.handleRequest(&req1);
    assert(req1.last_code_ == 200);
    assert(ota::g_fake_ota.end_calls == 1);
    hw.loop();
    stub_millis += 600;
    hw.loop();
  }

  // 7. Mid-upload stall timeout (15s) + switch-off abort clean up backend so next upload works.
  {
    ota::g_fake_ota.reset();
    set_ota_switch(hw, true);
    AsyncWebServerRequest stalled;
    stalled.method_ = HTTP_POST; stalled.url_ = "/heatwhisper/ota/upload";
    stalled.headers_["X-HeatWhisper-Request"] = "1";
    std::vector<uint8_t> part(32, 0xAA);
    handler.handleBody(&stalled, part.data(), part.size(), 0, 64);
    assert(ota::g_fake_ota.begin_calls == 1);
    stub_millis += kOtaUploadStallTimeoutMs;
    handler.loop();
    assert(ota::g_fake_ota.abort_calls == 1);
    hw.loop();
    assert(!hw.ota_upload_unlocked());

    // Re-unlock and run a fresh upload because stalled session was cleared and relocked.
    set_ota_switch(hw, true);
    std::vector<uint8_t> ok(64, 0xBB);
    auto r = post_ota(handler, ok, 64);
    assert(r.last_code_ == 200);
    hw.loop();
    stub_millis += 600;
    hw.loop();
  }

  // 8. Turning Unlock Firmware Upload OFF mid-transfer aborts and returns 403.
  {
    ota::g_fake_ota.reset();
    set_ota_switch(hw, true);
    AsyncWebServerRequest r;
    r.method_ = HTTP_POST; r.url_ = "/heatwhisper/ota/upload";
    r.headers_["X-HeatWhisper-Request"] = "1";
    std::vector<uint8_t> part(32, 0xAA);
    handler.handleBody(&r, part.data(), part.size(), 0, 64);
    set_ota_switch(hw, false);
    handler.handleBody(&r, part.data(), part.size(), 32, 64);
    handler.handleRequest(&r);
    assert(r.last_code_ == 403);
    assert(ota::g_fake_ota.abort_calls == 1);
    assert(ota::g_fake_ota.end_calls == 0);
  }

  // 9. CSRF rejection on /heatwhisper/ota/upload (missing header, cross-origin, in-flight isolation).
  {
    ota::g_fake_ota.reset();
    set_ota_switch(hw, true);
    assert(hw.ota_upload_unlocked());

    auto no_hdr = post_ota(handler, {0xE9, 0x01, 0x02, 0x03}, 64, {});
    assert(no_hdr.last_code_ == 403);
    assert(ota::g_fake_ota.begin_calls == 0);
    assert(hw.ota_upload_unlocked());

    auto cross_origin = post_ota(
        handler, {0xE9, 0x01, 0x02, 0x03}, 64,
        {{"X-HeatWhisper-Request", "1"}, {"Origin", "http://evil.example"}, {"Host", "heat-whisper.local"}});
    assert(cross_origin.last_code_ == 403);
    assert(ota::g_fake_ota.begin_calls == 0);

    auto cross_site = post_ota(
        handler, {0xE9, 0x01, 0x02, 0x03}, 64,
        {{"X-HeatWhisper-Request", "1"}, {"Sec-Fetch-Site", "cross-site"}});
    assert(cross_site.last_code_ == 403);
    assert(ota::g_fake_ota.begin_calls == 0);

    // Cross-origin / headerless POST while valid upload is in flight returns 403 without disturbing req1.
    AsyncWebServerRequest req1, csrf_req;
    req1.method_ = HTTP_POST; req1.url_ = "/heatwhisper/ota/upload";
    req1.headers_["X-HeatWhisper-Request"] = "1";
    csrf_req.method_ = HTTP_POST; csrf_req.url_ = "/heatwhisper/ota/upload";
    std::vector<uint8_t> part1(64, 0xE9), part2(64, 0x22), bad_chunk(32, 0xFF);
    handler.handleBody(&req1, part1.data(), part1.size(), 0, 128);
    handler.handleBody(&csrf_req, bad_chunk.data(), bad_chunk.size(), 0, 32);
    handler.handleRequest(&csrf_req);
    assert(csrf_req.last_code_ == 403);
    assert(ota::g_fake_ota.abort_calls == 0);

    handler.handleBody(&req1, part2.data(), part2.size(), 64, 128);
    handler.handleRequest(&req1);
    assert(req1.last_code_ == 200);
    assert(ota::g_fake_ota.end_calls == 1);
    hw.loop();
    stub_millis += 600;
    hw.loop();
  }

  return 0;
}
"""


def test_ota_upload_security_and_streaming(tmp_path):
    for rel, content in STUBS.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    ota_h = tmp_path / "esphome" / "components" / "ota" / "ota_backend_factory.h"
    ota_h.parent.mkdir(parents=True, exist_ok=True)
    ota_h.write_text(OTA_FACTORY_STUB)
    (tmp_path / "harness.cpp").write_text(HARNESS)
    exe = tmp_path / "ota_upload_test"
    subprocess.run(
        ["g++", "-std=c++20", "-Wall", "-Wextra", "-Wno-unused-parameter",
         "-DUSE_NETWORK", "-DHW_TEST_OTA_BACKEND=1", "-I", str(tmp_path), "-I", COMP,
         str(tmp_path / "harness.cpp"), *COMPONENT_CPP_PATHS, "-o", str(exe)],
        check=True,
    )
    subprocess.run([str(exe)], check=True)
