#!/usr/bin/env python3
"""Exercise renderer-exit handling from the fork overlay without a device."""
from pathlib import Path
import subprocess
import tempfile


def main():
    patch = (Path(__file__).resolve().parents[1] / 'recovery.patch').read_text()
    # Compile the edited portions with their unchanged context, omitting deletions.
    source = '\n'.join(line[1:] for line in patch.splitlines() if line.startswith((' ', '+')))

    def portion(start, stop):
        pos = source.index(start)
        return source[pos:source.index(stop, pos)]

    bind = portion('    service_->CaptureTab(', ',\n        Service::CapturePurpose')
    bind = bind[bind.index('base::BindOnce('):]
    harness = """
#include <cassert>
#include <functional>
#include <map>
#include <string>
namespace base {
using TerminationStatus = int;
template <class T> struct WeakPtr {
  T* ptr;
  T* get() const { return ptr; }
  T* operator->() const { return ptr; }
  explicit operator bool() const { return ptr != nullptr; }
};
template <class F, class T, class... Args>
auto BindOnce(F method, WeakPtr<T> owner, Args... args) {
  return std::bind(method, owner.get(), args..., std::placeholders::_1);
}
}
namespace gfx { struct Size {}; }
struct Service { enum Status { kOk, kFailed }; };
struct PhoneLinkClick { static constexpr int kKey = 0; };
struct Profile {
  void* owner = nullptr;
  void* GetUserData(const int*) { return owner; }
};
namespace content {
enum class Visibility { VISIBLE, HIDDEN };
struct Page {
  base::WeakPtr<Page> GetWeakPtr() { return {this}; }
  void RemoveUserData(const int*) {}
};
struct WebContents {
  Profile* profile;
  bool failed = false;
  bool live = false;
  bool active = true;
  Visibility visibility = Visibility::VISIBLE;
  Visibility GetVisibility() { return visibility; }
  bool IsActivated() { return active; }
  std::string key = "restore";
  Page first, second;
  bool replaced = false, detached = false, destroying = false, error = false;
  bool post = false, initial = false, missing = false;
  int code = 200, visible_url = 1;
  base::WeakPtr<WebContents> GetWeakPtr() { return {this}; }
  WebContents* GetContents() { return detached ? nullptr : this; }
  WebContents& GetController() { return *this; }
  WebContents* GetLastCommittedEntry() { return missing ? nullptr : this; }
  bool IsInitialEntry() const { return initial; }
  bool GetHasPostData() const { return post; }
  int GetHttpStatusCode() const { return code; }
  bool IsBeingDestroyed() { return destroying; }
  bool IsErrorDocument() { return error; }
  int GetLastCommittedURL() { return 1; }
  int GetVisibleURL() { return visible_url; }
  bool IsCrashed() { return failed; }
  bool IsRenderFrameLive() { return live; }
  Profile* GetBrowserContext() { return profile; }
  WebContents* GetPrimaryMainFrame() { return this; }
  Page& GetPrimaryPage() { return replaced ? second : first; }
};
}
using content::WebContents;
namespace tabs {
struct TabInterface {
  static WebContents* MaybeGetFromContents(WebContents* page) { return page; }
};
}
std::string PhonePreviewKey(WebContents* page) { return page->key; }
std::string PhoneRestorePreviewKey(WebContents* page, bool finished) {
  if (finished) page->key.clear();
  return page->key;
}
bool PhonePreviewPending(WebContents*) { return true; }
struct PhonePaint {
  static constexpr int kOwner = 0;
  struct Page { WebContents* ptr; WebContents* get() { return ptr; } } page_;
  int releases = 0;
  void Forget() { ++releases; page_.ptr = nullptr; }
""" + portion('  static void CancelFor(', '  void Shown(') + """
  int tickets = 0;
  base::WeakPtr<PhonePaint> GetWeakPtr() { return {this}; }
  std::function<void(Service::Status)> Capture(WebContents* page) {
    auto& weak_ = *this;
    auto key = PhonePreviewKey(page);
    gfx::Size size;
    return """ + bind + """;
  }
""" + portion('  void Captured(', '  bool Current() const') + """
    ++tickets;
  }
};
struct State {
  std::map<std::string, bool> flags;
  std::string key;
  void Set(const char* name, bool value) { flags[name] = value; }
  void Set(const char*, std::string value) { key = value; }
};
struct PhonePageColors {
  WebContents* contents;
  State state;
  bool ready = false;
  bool painted = false;
  WebContents* web_contents() { return contents; }
  int controls_locked = 0;
  void LockControls() { ++controls_locked; }
  void EndPull(bool) {}
  void PrimaryMainFrameRenderProcessGone(base::TerminationStatus);
  bool navigation_deferred_ = false;
  int publications = 0;
""" + portion('  void PublishNavigation() {', '    base::DictValue state;') + """
    ++publications;
    state = {};
""" + portion('  const bool crashed =', '  state.Set("webDocument"') + """
""" + portion('  state.Set("previewReady"', '  state.Set("loading"') + """
  }
};
""" + portion('void PhonePageColors::PrimaryMainFrameRenderProcessGone(', '// FMP may') + """
int main() {
  Profile profile;
  WebContents current{&profile}, other{&profile};
  PhonePaint player{{&current}};
  profile.owner = &player;
  PhonePageColors tab{&current}, hidden{&other};
  // A restored placeholder has no live frame yet. A normal exit isn't a crash.
  tab.PrimaryMainFrameRenderProcessGone(0);
  assert(tab.controls_locked == 1);
  assert(tab.state.key == "restore" && tab.state.flags["paintPending"]);
  assert(!tab.state.flags["previewReady"] && !player.releases);
  // An inactive tab in the same profile must not release the active player.
  other.failed = true;
  other.active = false;
  other.visibility = content::Visibility::HIDDEN;
  hidden.PrimaryMainFrameRenderProcessGone(1);
  assert(hidden.navigation_deferred_ && !hidden.publications);
  assert(other.key.empty() && !current.key.empty() && !player.releases);
  // A crash before commit must immediately uncover the error surface.
  // SadTab hides the selected WebContents before the observer callback.
  // Defer regular progress there, but still publish a terminal update.
  current.visibility = content::Visibility::HIDDEN;
  tab.PublishNavigation();
  assert(tab.navigation_deferred_ && tab.publications == 1);
  current.failed = true;
  tab.PrimaryMainFrameRenderProcessGone(1);
  assert(tab.controls_locked == 2);
  assert(tab.navigation_deferred_ && tab.publications == 2);
  assert(tab.state.key.empty() && !tab.state.flags["paintPending"]);
  assert(!tab.state.flags["startupContentReady"] && player.releases == 1);
  // A late paint signal must not trigger a handoff to a dead renderer.
  tab.ready = tab.painted = true;
  tab.PublishNavigation();
  assert(!tab.state.flags["startupContentReady"] && !tab.state.flags["previewReady"]);
  current.failed = false;
  current.live = true;
  current.visibility = content::Visibility::VISIBLE;
  tab.PublishNavigation();
  assert(!tab.navigation_deferred_);
  assert(tab.state.flags["startupContentReady"] && tab.state.flags["previewReady"]);

  // A successful recorder may finish serialization after the tab changed.
  // Execute both the production binding and the actual ticket acceptance guard.
  current.key = "same-url";
  PhonePaint capture{{nullptr}};
  profile.owner = &capture;
  auto finish = capture.Capture(&current);
  hidden.PrimaryMainFrameRenderProcessGone(1);
  finish(Service::kOk);
  assert(capture.tickets == 1 && !capture.releases);
  for (auto guard : {&WebContents::failed, &WebContents::replaced,
                     &WebContents::detached, &WebContents::destroying,
                     &WebContents::error, &WebContents::missing,
                     &WebContents::initial, &WebContents::post}) {
    auto late = capture.Capture(&current);
    current.*guard = true;
    late(Service::kOk);
    current.*guard = false;
  }
  finish = capture.Capture(&current);
  current.live = false;
  finish(Service::kOk);
  current.live = true;
  current.visibility = content::Visibility::VISIBLE;
  finish = capture.Capture(&current);
  current.code = 404;
  finish(Service::kOk);
  current.code = 200;
  finish = capture.Capture(&current);
  current.visible_url = 2;
  finish(Service::kOk);
  current.visible_url = 1;
  finish = capture.Capture(&current);
  current.key = "changed";
  finish(Service::kOk);
  capture.Capture(&current)(Service::kFailed);
  assert(capture.tickets == 1 && capture.releases == 13);
  capture.Capture(&current)(Service::kOk);
  assert(capture.tickets == 2 && capture.releases == 13);
}
"""
    with tempfile.TemporaryDirectory() as directory:
        binary = Path(directory) / 'preview_recovery'
        subprocess.run(['c++', '-std=c++17', '-x', 'c++', '-', '-o', binary],
                       input=harness, text=True, check=True)
        subprocess.run([binary], check=True)


if __name__ == '__main__':
    main()
