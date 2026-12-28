#!/usr/bin/env python3
"""Check the opt-in background spare release without launching Chromium."""
from pathlib import Path
import subprocess
import tempfile


def main():
    fork = Path(__file__).resolve().parents[1]
    patch = (fork / 'diagnostics/background-spare.patch').read_text()
    # The phone UI source lives in the HAP overlay. Extract its additions and
    # exercise them against a fake window collection and a manually fired timer.
    ui, content = patch.split('--- a/content/public/browser/', 1)
    assert '+            ObservePhoneSpareVisibility(item, param.url == "background");' in ui
    additions = '\n'.join(line[1:] for line in ui.splitlines()
                          if line.startswith('+') and not line.startswith('+++'))
    policy = additions[additions.index('BASE_FEATURE('):additions.index(
        '\n            ObservePhoneSpareVisibility(item')]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        impl = 'content/browser/renderer_host/spare_render_process_host_manager_impl.cc'
        header = 'content/public/browser/spare_render_process_host_manager.h'
        for name in (impl, header):
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((fork.parents[1] / 'src' / name).read_bytes())
        overlay = (fork / 'renderer.patch').read_text()
        for diff in (overlay[overlay.index('--- a/' + impl):].split('\n--- a/', 1)[0] + '\n',
                     '--- a/content/public/browser/' + content):
            subprocess.run(['patch', '--silent', '--batch', '--fuzz=0', '-p1'],
                           cwd=root, text=True, input=diff, check=True)
        source = (root / impl).read_text()
        start = source.index('void SpareRenderProcessHostManager::ReleasePhone')
        release = source[start:source.index('\n}', start) + 2]
        program = STUBS + release + '\n}\n' + policy + CASES
        binary = root / 'background_spare'
        subprocess.run(['c++', '-std=c++20', '-Wall', '-Wextra', '-Werror', '-x',
                        'c++', '-', '-o', binary], input=program, cwd=root,
                       text=True, check=True)
        subprocess.run([binary], check=True)


STUBS = r"""
#include <cassert>
#include <functional>
#include <map>
#include <memory>
#include <utility>
#include <vector>
#define FROM_HERE 0
#define BASE_FEATURE(name, value) bool name = value
namespace ohos::phone_fork {
bool enabled = true;
bool connected = true;
bool IsPhoneForkBrowser() { return enabled; }
bool IsPhoneForkServerConnected() { return enabled && connected; }
}
namespace base {
constexpr bool FEATURE_DISABLED_BY_DEFAULT = false;
struct FeatureList { static bool IsEnabled(bool feature) { return feature; } };
template<class T> struct NoDestructor { T obj; T* operator->() { return &obj; } };
template<class T> struct WeakPtr {
  T* ptr;
  std::weak_ptr<int> owner;
  T* get() const { return owner.expired() ? nullptr : ptr; }
  explicit operator bool() const { return get(); }
};
auto* Unretained(auto* value) { return value; }
auto BindOnce(auto... args) { return std::bind_front(args...); }
int Milliseconds(int ms) { return ms; }
struct OneShotTimer {
  static inline std::function<void()> pending;
  void Stop() { pending = {}; }
  void Start(int, int delay, auto closure) { assert(delay > 0); pending = closure; }
  static void Fire() { if (pending) std::exchange(pending, {})(); }
};
}
namespace content {
enum class Visibility { VISIBLE, HIDDEN, OCCLUDED };
struct BrowserMainRunner {
  static inline bool exited = false;
  static bool ExitedMainMessageLoop() { return exited; }
};
}
struct Tab {
  content::Visibility visibility = content::Visibility::HIDDEN;
  bool pip = false, destroyed = false, document_pip = false;
  bool IsBeingDestroyed() { return destroyed; }
  auto GetVisibility() { return visibility; }
  bool HasPictureInPictureVideo() { return pip; }
  bool HasPictureInPictureDocument() { return document_pip; }
};
struct BrowserWindowInterface {
  enum Type { TYPE_NORMAL, TYPE_POPUP };
  int widget;
  std::shared_ptr<int> owner = std::make_shared<int>();
  bool minimized = true, visible = false, active = false, closing = false;
  bool incognito = false, shutdown = false;
  Type type = TYPE_NORMAL;
  std::vector<Tab> tabs{2};
  base::WeakPtr<BrowserWindowInterface> GetWeakPtr() { return {this, owner}; }
  auto GetType() { return type; }
  bool IsDeleteScheduled() { return closing; }
  auto* GetWindow() { return this; }
  bool IsActive() { return active; }
  bool IsVisible() { return visible; }
  bool IsMinimized() { return minimized; }
  auto* GetProfile() { return this; }
  bool ShutdownStarted() { return shutdown; }
  bool IsOffTheRecord() { return incognito; }
  auto* GetTabStripModel() { return this; }
  int count() { return tabs.size(); }
  Tab* GetWebContentsAt(int i) { return &tabs.at(i); }
};
int PhoneWidget(BrowserWindowInterface* w) { return w->widget; }
struct GlobalBrowserCollection {
  std::vector<BrowserWindowInterface*> windows;
  static GlobalBrowserCollection* GetInstance();
  size_t GetSize() { return windows.size(); }
  void ForEach(auto visit) { for (auto* w : windows) if (!visit(w)) break; }
} collection;
GlobalBrowserCollection* GlobalBrowserCollection::GetInstance() { return &collection; }
struct Process {
  bool stopped = false;
  bool IsShuttingDown() { return stopped; }
  auto* GetFeatures() { return this; }
} process;
Process* g_browser_process = &process;
namespace content {
using ChildProcessId = int;
struct RenderProcessHost {
  static inline bool visible = false;
  int i = 0;
  static RenderProcessHost AllHostsIterator() { return {}; }
  bool IsAtEnd() { return i == 2; }
  void Advance() { ++i; }
  auto* GetCurrentValue() { return this; }
  int VisibleClientCount() { return i && visible; }
};
enum class SpareRendererDispatchResult { kKillAfterBackgrounded };
struct SpareRenderProcessHostManager {
  static SpareRenderProcessHostManager& Get();
  static void ReleasePhoneBackgroundSpares(const std::vector<ChildProcessId>&);
  std::vector<ChildProcessId> ids{101};
  auto GetSpareIds() { return ids; }
};
struct SpareRenderProcessHostManagerImpl : SpareRenderProcessHostManager {
  static SpareRenderProcessHostManagerImpl& Get();
  void CleanupSpares(SpareRendererDispatchResult reason) {
    assert(reason == SpareRendererDispatchResult::kKillAfterBackgrounded);
    assert(!ids.empty());
    ids.clear();
  }
} manager;
SpareRenderProcessHostManager& SpareRenderProcessHostManager::Get() { return manager; }
SpareRenderProcessHostManagerImpl& SpareRenderProcessHostManagerImpl::Get() {
  return manager;
}
"""


CASES = r"""
int main() {
  using Timer = base::OneShotTimer;
  using content::manager;
  BrowserWindowInterface a{11}, b{12};
  auto hide = [](auto& w) { ObservePhoneSpareVisibility(&w, true); };
  auto show = [](auto& w) { ObservePhoneSpareVisibility(&w, false); };
  auto blocked = [&] { Timer::Fire(); assert(!manager.ids.empty()); };
  auto released = [&] { Timer::Fire(); assert(manager.ids.empty()); manager.ids = {102}; };
  collection.windows = {&a};
  hide(a); assert(!Timer::pending);  // default off
  kPhoneForkReleaseSpareOnBackground = true;
  ohos::phone_fork::enabled = false;
  hide(a); assert(!Timer::pending);
  ohos::phone_fork::enabled = true;
  a.widget = 0; hide(a); assert(!Timer::pending); a.widget = 11;
  process.stopped = true; hide(a); assert(!Timer::pending); process.stopped = false;
  hide(a); show(a); blocked();
  hide(a); collection.windows.push_back(&b); blocked();  // no signal from b
  hide(b); released();
  hide(a); show(b); blocked();
  hide(a); blocked();  // b has not sent another background signal
  hide(b); b.owner = std::make_shared<int>(); blocked();  // same widget/address
  hide(a); blocked();
  hide(b); released();
  for (bool* flag : {&a.visible, &a.active, &b.closing, &b.incognito, &b.shutdown,
                     &b.tabs[1].pip, &b.tabs[1].document_pip, &b.tabs[1].destroyed,
                     &content::RenderProcessHost::visible,
                     &content::BrowserMainRunner::exited, &process.stopped}) {
    hide(a); *flag = true; blocked(); *flag = false;
  }
  hide(a); b.minimized = false; blocked(); b.minimized = true;
  hide(a); b.tabs.clear(); blocked(); b.tabs.resize(2);
  hide(a); b.type = BrowserWindowInterface::TYPE_POPUP; blocked();
  b.type = BrowserWindowInterface::TYPE_NORMAL;
  for (auto state : {content::Visibility::VISIBLE, content::Visibility::OCCLUDED}) {
    hide(a); b.tabs[1].visibility = state; blocked();
  }
  b.tabs[1].visibility = content::Visibility::HIDDEN;
  hide(a); collection.windows = {&b}; blocked();  // stale sender
  collection.windows = {&a, &b};
  hide(a); manager.ids = {103}; blocked();  // adopted and replaced
  hide(a); ohos::phone_fork::connected = false; blocked();
  ohos::phone_fork::connected = true;
  manager.ids.clear(); hide(a); manager.ids = {104}; blocked();
  hide(a); g_browser_process = nullptr; blocked();
  g_browser_process = &process;
  hide(a); b.widget = 0; blocked(); b.widget = 12;
  a.minimized = false; hide(a); a.minimized = true; released();
}
"""


if __name__ == '__main__':
    main()
