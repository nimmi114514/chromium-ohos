#!/usr/bin/env python3
"""Check phone fork renderer exit decisions against Chromium's sad-tab policy."""
from pathlib import Path
import subprocess
import tempfile


def main():
    fork = Path(__file__).resolve().parents[1]
    ui = fork.parents[1] / 'src/chrome/browser/ui'
    policy = (ui / 'sad_tab.cc').read_text()
    start = policy.index('bool SadTab::ShouldShow(')
    should_show = policy[start:policy.index('\n}', start) + 2]
    patch = (fork / 'recovery.patch').read_text()
    overlay = patch.split('--- a/chrome/browser/ui/ohos/')[0]
    content = fork.parents[1] / 'src/content/browser'
    page = (content / 'web_contents/web_contents_impl.cc').read_text()
    start = page.index('void WebContentsImpl::UpdateVisibilityAndNotifyPageAndView(')
    change = page[start:page.index('\n}', start)]
    assert change.index('SetVisibilityAndNotifyObservers(new_visibility);') < change.index(
        'GetController().SetActive(')
    controller = (content / 'renderer_host/navigation_controller_impl.cc').read_text()
    start = controller.index('void NavigationControllerImpl::SetActive(')
    activate = controller[start:controller.index('\n}', start) + 2]
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        helper = work / 'sad_tab_helper.cc'
        (work / 'sad_tab_helper.h').write_bytes((ui / 'sad_tab_helper.h').read_bytes())
        helper.write_bytes((ui / helper.name).read_bytes())
        subprocess.run(['patch', '--silent', '--batch', '--fuzz=0', '-p4'],
                       input=overlay, text=True, cwd=work, check=True)
        source = helper.read_text()
        view = work / 'sad_tab_view.cc'
        view.write_bytes((ui / 'views' / view.name).read_bytes())
        start = patch.index('--- a/chrome/browser/ui/views/sad_tab_view.cc')
        subprocess.run(['patch', '--silent', '--batch', '--fuzz=0', '-p5'],
                       input=patch[start:], text=True, cwd=work, check=True)
        view_source = view.read_text()
        start = view_source.index('  const bool restart_required')
        advice = view_source[start:view_source.index('  // Title.', start)]
        start = view_source.index('  if (restart_required)', view_source.index(
            '  action_button_ ='))
        actions = view_source[start:view_source.index('  // Needed to ensure', start)]
        start = view_source.index('void SadTabView::AddedToWidget() {')
        focus = view_source[start:view_source.index('\n}', start) + 2]
        start = source.index('std::optional<int> PhoneReloadEntryId(')
        defer = source[start:source.index('\n}', start) + 2]
        start = source.index('void SadTabHelper::DidFinishNavigation(')
        finish = source[start:source.index('\n}', start) + 2]
        start = source.index('void SadTabHelper::OnVisibilityChanged(')
        show_and_install = source[start:]
        # Exercise the actual decision after the unchanged shutdown and
        # eviction handlers. Count any attempt to schedule a background load.
        start = source.index('  if (sad_tab_)', source.index(
            'void SadTabHelper::PrimaryMainFrameRenderProcessGone('))
        decision = source[start:source.index('\n}', start)]
        harness = """
#include <cassert>
#include <functional>
#include <initializer_list>
#include <memory>
#include <optional>
#include <vector>
#define BUILDFLAG(name) 0
#define NOTREACHED() __builtin_trap()
#define FROM_HERE 0
namespace browser_shutdown {
bool closing = false;
bool HasShutdownStarted() { return closing; }
}
namespace base {
template<typename T> struct WeakPtr {
  T* ptr;
  std::weak_ptr<int> lifetime;
  explicit operator bool() const { return !lifetime.expired(); }
  T* get() const { return ptr; }
  T* operator->() const { return ptr; }
};
template<class F, class T> auto BindOnce(F func, T arg) {
  return [=] { func(arg); };
}
struct SequencedTaskRunner {
  static SequencedTaskRunner* GetCurrentDefault() {
    static SequencedTaskRunner runner;
    return &runner;
  }
  std::function<void()> task;
  void PostTask(int, std::function<void()> callback) {
    assert(!task);
    task = callback;
  }
  void Run() {
    assert(task);
    auto callback = std::move(task);
    task = nullptr;
    callback();
  }
};
enum TerminationStatus {
  TERMINATION_STATUS_NORMAL_TERMINATION,
  TERMINATION_STATUS_STILL_RUNNING,
  TERMINATION_STATUS_ABNORMAL_TERMINATION,
  TERMINATION_STATUS_PROCESS_WAS_KILLED,
  TERMINATION_STATUS_PROCESS_CRASHED,
  TERMINATION_STATUS_OOM,
  TERMINATION_STATUS_EVICTED_FOR_MEMORY,
  TERMINATION_STATUS_LAUNCH_FAILED,
  TERMINATION_STATUS_MAX_ENUM,
};
}
namespace ohos::phone_fork {
bool browser = false;
bool connected = false;
bool IsPhoneForkBrowser() { return browser; }
bool IsPhoneForkServerConnected() { return connected; }
}
enum { IDS_SAD_TAB_RELOAD_TITLE = 1, IDS_SAD_TAB_RELOAD_RESTART_BROWSER };
enum class FocusBehavior { ALWAYS };
struct Element {
  bool visible = true, focusable = false, focused = false, active = true;
  Element* container = nullptr;
  Element* parent() { return container; }
  Element* GetWidget() { return this; }
  bool IsActive() { return active; }
  void SetVisible(bool v) { visible = v; }
  bool GetVisible() { return visible; }
  void SetFocusBehavior(FocusBehavior) { focusable = true; }
  void RequestFocus() { focused = true; }
};
struct SadTabView {
  Element row, message, button;
  Element* action_button_ = &button;
  Element* message_ = &message;
  int title_id = 0, message_id = 0;
  std::vector<int> sub_message_ids{3, 4};
  SadTabView() {
    auto* actions_container = &row;
    action_button_->container = actions_container;
""" + advice + actions + """
  }
  void AddedToWidget();
};
""" + focus + """
void CheckView(bool restart) {
  SadTabView view;
  view.button.active = false;
  view.AddedToWidget();
  assert(!view.message.focused && !view.button.focused);
  view.button.active = true;
  view.AddedToWidget();
  assert(view.row.visible != restart && view.button.focused != restart);
  assert(view.message.focusable == restart && view.message.focused == restart);
  assert(view.title_id == (restart ? IDS_SAD_TAB_RELOAD_TITLE : 0));
  assert(view.message_id == (restart ? IDS_SAD_TAB_RELOAD_RESTART_BROWSER : 0));
  assert(view.sub_message_ids.size() == (restart ? 0u : 2u));
}
int SadTabKindFromTerminationStatus(base::TerminationStatus) { return 0; }
struct SadTab {
  static bool ShouldShow(base::TerminationStatus);
  static int Create(void*, int) { return 1; }
};
""" + should_show + """
namespace content {
bool ShouldSkipEarlyCommitPendingForCrashedFrame() { return false; }
struct NavigationHandle {
  bool primary, committed;
  bool IsInPrimaryMainFrame() const { return primary; }
  bool HasCommitted() const { return committed; }
};
enum class Visibility { VISIBLE, HIDDEN };
enum PageType { PAGE_TYPE_NORMAL, PAGE_TYPE_ERROR };
struct Url {
  int id = 1;
  bool SchemeIsHTTPOrHTTPS() const { return id > 0; }
  bool operator!=(const Url& other) const { return id != other.id; }
};
struct NavigationControllerImpl {
  int attempts = 0, loads = 0;
  bool needs_reload_ = false;
  bool NeedsReload() const { return needs_reload_; }
  void SetNeedsReload() { needs_reload_ = true; ++attempts; }
  void SetActive(bool is_active);
  void LoadIfNecessary() { needs_reload_ = false; ++loads; }
};
""" + activate + """
struct WebContents : NavigationControllerImpl {
  explicit WebContents(bool hidden) : hidden(hidden) {}
  bool hidden, active = false, destroying = false, off_record = false;
  bool pending = false, initial = false, post = false, error = false;
  bool signin = false, passkey = false;
  Url url, virtual_url;
  int entry_id = 17;
  bool crashed = true;
  std::shared_ptr<int> lifetime = std::make_shared<int>(0);
  base::WeakPtr<WebContents> GetWeakPtr() { return {this, lifetime}; }
  WebContents* GetContents() { return this; }
  int GetUniqueID() const { return entry_id; }
  bool IsCrashed() const { return crashed; }
  auto GetCrashedStatus() const { return base::TERMINATION_STATUS_PROCESS_CRASHED; }
  bool IsBeingDestroyed() const { return destroying; }
  Visibility GetVisibility() const {
    return hidden ? Visibility::HIDDEN : Visibility::VISIBLE;
  }
  WebContents* GetBrowserContext() { return this; }
  bool IsOffTheRecord() const { return off_record; }
  bool IsActivated() const { return active; }
  WebContents& GetController() { return *this; }
  WebContents* GetLastCommittedEntry() { return this; }
  bool GetPendingEntry() const { return pending; }
  bool IsInitialEntry() const { return initial; }
  bool GetHasPostData() const { return post; }
  PageType GetPageType() const { return error ? PAGE_TYPE_ERROR : PAGE_TYPE_NORMAL; }
  Url GetURL() const { return url; }
  Url GetVirtualURL() const { return virtual_url; }
  bool IsChromeSigninPage() const { return signin; }
};
}
namespace tabs {
struct TabInterface {
  static auto* MaybeGetFromContents(content::WebContents* tab) { return tab; }
};
}
struct DiceTabHelper {
  static auto* FromWebContents(content::WebContents* tab) { return tab; }
};
bool IsPhonePasskeyRecoveryTab(content::WebContents* tab) { return tab->passkey; }
""" + defer + """
struct SadTabHelper : content::WebContents {
  using WebContents::WebContents;
  int sad_tab_ = 0;
  std::optional<int> phone_reload_entry_id_;
  static SadTabHelper* From(WebContents* tab) { return static_cast<SadTabHelper*>(tab); }
  WebContents* web_contents() { return this; }
  void InstallSadTab(base::TerminationStatus);
  void DidFinishNavigation(content::NavigationHandle*);
  void OnVisibilityChanged(content::Visibility);
  void Select() {
    hidden = false;
    active = true;
    OnVisibilityChanged(GetVisibility());
    SetActive(true);
  }
  void Gone(base::TerminationStatus status) {
""" + decision + """
  }
};
""" + finish + show_and_install + """
using Tab = SadTabHelper;
int main() {
  using namespace base;
  CheckView(false);
  Tab ordinary{false};
  ordinary.Gone(TERMINATION_STATUS_LAUNCH_FAILED);
  assert(!ordinary.sad_tab_ && !ordinary.attempts);
  Tab single{true};
  single.Gone(TERMINATION_STATUS_PROCESS_CRASHED);
  assert(single.sad_tab_ == 1 && !single.attempts);
  ohos::phone_fork::browser = true;
  ohos::phone_fork::connected = true;
  CheckView(false);
  for (bool hidden : {false, true}) {
    Tab tab{hidden};
    tab.Gone(TERMINATION_STATUS_NORMAL_TERMINATION);
    assert(!tab.sad_tab_ && !tab.attempts);
    tab.Gone(TERMINATION_STATUS_LAUNCH_FAILED);
    tab.Gone(TERMINATION_STATUS_LAUNCH_FAILED);
    assert(tab.sad_tab_ == 1 && !tab.attempts);
  }
  Tab shared{true};
  shared.Gone(TERMINATION_STATUS_PROCESS_CRASHED);
  shared.Gone(TERMINATION_STATUS_ABNORMAL_TERMINATION);
  assert(!shared.sad_tab_ && shared.phone_reload_entry_id_ == shared.entry_id);
  assert(!shared.attempts && !shared.NeedsReload());
  shared.OnVisibilityChanged(content::Visibility::HIDDEN);
  content::NavigationHandle subframe{false, true}, primary{true, true};
  shared.DidFinishNavigation(&subframe);
  shared.Select();
  shared.Select();
  assert(!shared.sad_tab_ && shared.attempts == 1 && shared.loads == 1);
  Tab failed{true};
  failed.Gone(TERMINATION_STATUS_PROCESS_CRASHED);
  failed.Gone(TERMINATION_STATUS_LAUNCH_FAILED);
  failed.Select();
  assert(failed.sad_tab_ && !failed.attempts && !failed.loads);
  // An existing upstream reload is neither queued twice nor cancelled.
  Tab upstream{true};
  upstream.SetNeedsReload();
  upstream.Gone(TERMINATION_STATUS_PROCESS_CRASHED);
  upstream.Select();
  assert(upstream.attempts == 1 && upstream.loads == 1 && !upstream.sad_tab_);
  Tab navigated{true}, pending{true}, live{true}, closing{true};
  navigated.Gone(TERMINATION_STATUS_PROCESS_CRASHED);
  navigated.DidFinishNavigation(&primary);
  navigated.Select();
  assert(!navigated.attempts && !navigated.sad_tab_);
  pending.Gone(TERMINATION_STATUS_PROCESS_CRASHED);
  pending.pending = true;
  pending.Select();
  assert(!pending.attempts && !pending.sad_tab_);
  live.Gone(TERMINATION_STATUS_PROCESS_CRASHED);
  live.crashed = false;
  live.Select();
  assert(!live.attempts && !live.sad_tab_);
  closing.Gone(TERMINATION_STATUS_PROCESS_CRASHED);
  browser_shutdown::closing = true;
  closing.Select();
  browser_shutdown::closing = false;
  assert(!closing.attempts && !closing.sad_tab_);
  using Page = content::WebContents;
  auto* tasks = SequencedTaskRunner::GetCurrentDefault();
  for (auto guard : {&Page::off_record, &Page::post, &Page::initial,
                     &Page::error, &Page::signin, &Page::passkey}) {
    Tab changed{true};
    changed.Gone(TERMINATION_STATUS_PROCESS_CRASHED);
    changed.*guard = true;
    changed.Select();
    assert(!changed.attempts && !changed.loads && !changed.sad_tab_);
    tasks->Run();
    assert(changed.sad_tab_);
  }
  Tab replaced{true};
  replaced.Gone(TERMINATION_STATUS_OOM);
  ++replaced.entry_id;
  replaced.Select();
  tasks->Run();
  assert(!replaced.attempts && !replaced.loads && replaced.sad_tab_);
  for (auto guard : {&Page::active, &Page::destroying, &Page::off_record,
                     &Page::pending, &Page::initial, &Page::post, &Page::error,
                     &Page::signin, &Page::passkey}) {
    Tab protected_tab{true};
    protected_tab.*guard = true;
    protected_tab.Gone(TERMINATION_STATUS_PROCESS_CRASHED);
    assert(protected_tab.sad_tab_ == 1 && !protected_tab.attempts);
  }
  Tab visible{false}, virtual_url{true}, internal{true}, eviction{true};
  virtual_url.virtual_url.id = 2;
  internal.url.id = internal.virtual_url.id = 0;
  for (Tab* tab : {&visible, &virtual_url, &internal}) {
    tab->Gone(TERMINATION_STATUS_ABNORMAL_TERMINATION);
    assert(tab->sad_tab_ == 1 && !tab->attempts);
  }
  eviction.Gone(TERMINATION_STATUS_EVICTED_FOR_MEMORY);
  assert(eviction.sad_tab_ == 1 && !eviction.attempts);

  // A lost service reports existing children as abnormal. Only a new
  // launch reports LAUNCH_FAILED. Neither can recover by switching tabs.
  Tab expired{true}, superseded{true};
  expired.Gone(TERMINATION_STATUS_PROCESS_CRASHED);
  superseded.Gone(TERMINATION_STATUS_PROCESS_CRASHED);
  {
    Tab closed{true};
    closed.Gone(TERMINATION_STATUS_PROCESS_CRASHED);
    ohos::phone_fork::connected = false;
    closed.Select();
    assert(!closed.loads);
  }
  tasks->Run();  // Contents destroyed before the queued task ran.
  expired.Select();
  assert(!expired.sad_tab_ && !expired.attempts && !expired.loads);
  tasks->Run();
  expired.Select();
  assert(expired.sad_tab_ && !expired.loads && !tasks->task);
  superseded.Select();
  superseded.pending = true;
  tasks->Run();
  assert(!superseded.sad_tab_ && !superseded.loads);
  CheckView(true);
  for (auto status : {TERMINATION_STATUS_ABNORMAL_TERMINATION,
                      TERMINATION_STATUS_PROCESS_CRASHED,
                      TERMINATION_STATUS_LAUNCH_FAILED}) {
    Tab lost{true};
    lost.Gone(status);
    lost.Gone(TERMINATION_STATUS_LAUNCH_FAILED);
    assert(lost.sad_tab_ == 1 && !lost.attempts);
  }
}
"""
        binary = work / 'launch_recovery'
        subprocess.run(['c++', '-std=c++17', '-x', 'c++', '-', '-o', binary],
                       input=harness, text=True, cwd=work, check=True)
        subprocess.run([binary], cwd=work, check=True)


if __name__ == '__main__':
    main()
