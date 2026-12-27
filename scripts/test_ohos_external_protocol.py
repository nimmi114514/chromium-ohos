#!/usr/bin/env python3
"""Check OHOS scheme routing against the production shell integration methods."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from test_hwc_window_lifecycle import method

ROOT = Path(__file__).resolve().parents[1]
source = (ROOT / "src/chrome/browser/shell_integration_ohos.cc").read_text()
observer = (ROOT / "src/chrome/browser/external_protocol/external_protocol_observer.cc").read_text()
harness = r'''
#include "chrome/browser/external_protocol/ohos_payment_url.h"
#include <cassert>
#include <memory>
#include <string>
#include <vector>
namespace url {
constexpr char kHttpScheme[] = "http";
constexpr char kHttpsScheme[] = "https";
}
namespace base {
std::u16string UTF8ToUTF16(const std::string& s) { return {s.begin(), s.end()}; }
}
struct GURL {
 std::string value;
 std::string GetScheme() const { return value.substr(0, value.find(':')); }
};
enum DefaultWebClientState { NOT_DEFAULT, IS_DEFAULT, UNKNOWN_DEFAULT };
DefaultWebClientState browser_state = NOT_DEFAULT;
int browser_queries = 0;
DefaultWebClientState GetDefaultBrowser() { ++browser_queries; return browser_state; }
'''
harness += method(source, "std::u16string GetApplicationNameForScheme(")
harness += method(source, "DefaultWebClientState IsDefaultClientForScheme(")
# Test the real click lifetime with a deterministic clock and two tabs.
harness += r'''
namespace base {
struct CommandLine {
  static CommandLine* ForCurrentProcess() { static CommandLine line; return &line; }
  bool HasSwitch(const char*) const { return false; }
};
struct SupportsUserData { struct Data { virtual ~Data() = default; }; };
int Seconds(int seconds) { return seconds; }
struct TimeTicks { static inline int now = 0; static int Now() { return now; } int value; };
int operator-(int now, TimeTicks then) { return now - then.value; }
}
namespace content {
enum class Visibility { VISIBLE, HIDDEN };
struct NavigationHandle {
  bool activated = true, history = false;
  bool IsInPrimaryMainFrame() const { return true; }
  bool HasCommitted() const { return true; }
  bool IsSameDocument() const { return false; }
  bool StartedWithTransientActivation() const { return activated; }
  bool IsHistory() const { return history; }
  bool IsErrorPage() const { return false; }
  NavigationHandle& GetURL() { return *this; }
  bool SchemeIsHTTPOrHTTPS() const { return true; }
  base::TimeTicks NavigationStart() const { return {0}; }
};
struct WebContents {
  using Slot = std::unique_ptr<base::SupportsUserData::Data>;
  Slot slot;
  WebContents& GetPrimaryPage() { return *this; }
  Visibility GetVisibility() const { return Visibility::VISIBLE; }
  void SetUserData(const void*, Slot data) { slot = std::move(data); }
  void RemoveUserData(const void*) { slot.reset(); }
  Slot TakeUserData(const void*) { return std::move(slot); }
};
}
using content::WebContents;
struct ExternalProtocolObserver {
  WebContents tab;
  WebContents* web_contents() { return &tab; }
  void DidFinishNavigation(content::NavigationHandle* handle);
  void OnVisibilityChanged(content::Visibility visibility);
  static bool TakePaymentClick(WebContents* contents);
};
'''
harness += method(observer, "struct PaymentClick :") + ";\n"
harness += method(observer, "void ExternalProtocolObserver::DidFinishNavigation(")
harness += method(observer, "void ExternalProtocolObserver::OnVisibilityChanged(")
harness += method(observer, "bool ExternalProtocolObserver::TakePaymentClick(")
harness += r'''
int main() {
 ExternalProtocolObserver observer, other;
 content::NavigationHandle nav;
 auto take = [&]() { return observer.TakePaymentClick(&observer.tab); };
 assert(!take());
 observer.DidFinishNavigation(&nav);
 assert(!other.TakePaymentClick(&other.tab));
 base::TimeTicks::now = 15;
 assert(take() && !take());
 observer.DidFinishNavigation(&nav);
 base::TimeTicks::now = 16;
 assert(!take());
 base::TimeTicks::now = 1;
 observer.DidFinishNavigation(&nav);
 observer.OnVisibilityChanged(content::Visibility::HIDDEN);
 assert(!take());
 observer.DidFinishNavigation(&nav);
 nav.activated = false;
 observer.DidFinishNavigation(&nav);
 assert(!take());
 nav.activated = nav.history = true;
 observer.DidFinishNavigation(&nav);
 assert(!take());

 using ohos_payment::Resolve;
 const std::string query = "?x=%2F%3B%23%3D&a=a+b&empty=&a=2";
 const std::string wx = "weixin://wap/pay" + query;
 const std::string ali = "alipays://platformapi/startapp" + query;
 assert(Resolve(wx) == wx);
 assert(Resolve(ali) == ali);
 assert(Resolve("alipay://platformapi/startapp" + query) == ali);
 assert(Resolve("intent://wap/pay" + query +
                "#Intent;scheme=weixin;package=com.tencent.mm;end") == wx);
 assert(Resolve("intent://platformapi/startapp" + query +
                "#Intent;package=com.eg.android.AlipayGphone;scheme=alipay;"
                "action=android.intent.action.VIEW;"
                "S.browser_fallback_url=https%3A%2F%2Fexample.test;end") == ali);
 for (auto invalid : {"", "weixin://wap/pay?", "weixin://wap/pay", "weixin://wap/pay?q#extra",
                      "weixin://wap/payExtra?q", "alipays://platformapi@other/startapp?q",
                      "android-app://com.tencent.mm", "intent://wap/pay?q#Intent;end",
                      "intent://wap/pay?q#Intent;scheme=weixin;package=com.eg.android.AlipayGphone;end",
                      "intent://wap/pay?q#Intent;scheme=weixin;scheme=weixin;end",
                      "intent://wap/pay?q#Intent;scheme=weixin;component=other;end",
                      "intent://wap/pay?q#Intent;scheme=weixin;action=other;end",
                      "intent://wap/pay?q#Intent;scheme=weixin;end#extra",
                      "intent://wap/pay?q#Intent;scheme=http;end",
                      "intent://wap/pay?q#Intent;scheme=weixin;;end"}) {
   assert(Resolve(invalid).empty());
 }

 for (auto state : {NOT_DEFAULT, IS_DEFAULT, UNKNOWN_DEFAULT}) {
  browser_state = state;
  for (const std::string scheme : {"http", "https"}) {
   assert(IsDefaultClientForScheme(scheme) == state);
  }
  const int queries = browser_queries;
  for (const std::string scheme : {"clash", "clashmeta", "flclash", "clashbox", "mailto", "tel", "unknown-app"}) {
   assert(IsDefaultClientForScheme(scheme) == UNKNOWN_DEFAULT);
   // The native dialog suppresses empty names. No handler lookup on an ArkTS
   // callback is needed from the shell worker thread: the OS resolves on launch.
   auto label = GetApplicationNameForScheme(GURL{scheme + "://install-config?url=private-token"});
   assert(!label.empty());
   assert(label == base::UTF8ToUTF16(scheme));
  }
  assert(browser_queries == queries);
 }
}
'''
with tempfile.TemporaryDirectory(prefix="ohos-external-protocol-") as directory:
    p = Path(directory)
    (p / "test.cc").write_text(harness)
    compiler = os.environ.get("CXX") or shutil.which("g++")
    subprocess.run([compiler, "-I", str(ROOT / "src"), "-std=c++20", "-g", "-O1",
                    "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                    str(p / "test.cc"), "-o", str(p / "test")], check=True)
    subprocess.run([str(p / "test")], check=True)
print("PASS: desktop payment targets, wrappers and custom scheme confirmation")
