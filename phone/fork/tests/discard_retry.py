#!/usr/bin/env python3
"""Run the fork discard scan, timer and observer callbacks with a fake graph."""
from pathlib import Path
import subprocess
import tempfile


def main():
    headers = Path(__file__).resolve().parents[1] / 'discard'
    policy = (headers / 'phone_tab_discard_policy.h').read_text()
    # Exercise the production observer callbacks, ownership checks and entire
    # scheduling loop. Only feature registration is outside this harness.
    start = policy.index('  void OnPassedToGraph(')
    callbacks = policy[start:policy.index('};\n\n}  // namespace', start)]
    workers = (headers / 'phone_tab_discard_workers.h').read_text()
    shared = workers.split('namespace performance_manager::policies {', 1)[1].split(
        '}  // namespace performance_manager::policies', 1)[0]
    # Exercise the actual switch and timer hooks as well as the policy.
    patch = (headers.parent / 'discard.patch').read_text()
    saver = patch.split('+++ b/chrome/browser/performance_manager/policies/'
                        'memory_saver_mode_policy.cc\n', 1)[1].split('--- a/', 1)[0]
    def additions_after(anchor):
        section = saver.split(anchor + '\n', 1)[1]
        return '\n'.join(line[1:] for line in section.split('\n ', 1)[0].splitlines()
                         if line.startswith('+'))
    change = additions_after('void MemorySaverModePolicy::OnMemorySaverModeChanged(bool enabled) {')
    timer = additions_after('} else {')
    fakes = (FAKES.replace('// WORKER_CHECKS', shared)
             .replace('// MODE_CHANGE', change)
             .replace('// TIMER_CALLBACK', timer))
    code = fakes + callbacks.replace(' override', '') + CASES
    with tempfile.TemporaryDirectory() as directory:
        binary = Path(directory) / 'discard_retry'
        subprocess.run(['c++', '-std=c++20', '-Wall', '-Werror', '-I', headers,
                        '-x', 'c++', '-', '-o', binary], input=code, text=True, check=True)
        subprocess.run([binary], check=True)


FAKES = r"""
#include <algorithm>
#include <cassert>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <set>
#include <utility>
#include <vector>
#include "phone_tab_discard_rank.h"
#define FROM_HERE 0
#define OH_LOG_Print(...) ((void)0)
namespace base {
template<class T> using flat_set = std::set<T>;
struct TimeDelta {
  int seconds;
  static constexpr TimeDelta Max() { return {10000000}; }
  bool is_max() const { return *this == Max(); }
  auto operator<=>(const TimeDelta&) const = default;
  TimeDelta operator+(TimeDelta t) const { return {seconds + t.seconds}; }
  TimeDelta operator-(TimeDelta t) const { return {seconds - t.seconds}; }
};
constexpr TimeDelta Seconds(int n) { return {n}; }
constexpr TimeDelta Minutes(int n) { return {60*n}; }
struct TimeTicks { static TimeDelta Now() { return Seconds(3000); } };
int GetFieldTrialParamByFeatureAsInt(int, const char*, int value) { return value; }
template<class T> struct WeakPtrFactory {
  explicit WeakPtrFactory(T* t) : ptr(t, [](T*) {}) {}
  std::shared_ptr<T> ptr;
  std::weak_ptr<T> GetWeakPtr() { return ptr; }
  void InvalidateWeakPtrs() { ptr.reset(ptr.get(), [](T*) {}); }
};
template<class T> auto BindOnce(void (T::*method)(TimeDelta), std::weak_ptr<T> ptr,
                              TimeDelta delta) {
  return [ptr, method, delta] { if (auto t = ptr.lock()) (t.get()->*method)(delta); };
}
struct OneShotTimer {
  static inline std::function<void()> pending;
  static inline int starts = 0;
  TimeDelta delay;
  bool IsRunning() const { return bool(pending); }
  TimeDelta desired_run_time() const { return TimeTicks::Now() + delay; }
  void Stop() { pending = {}; }
  template<typename T>
  void Start(int, TimeDelta d, T* self, void (T::*method)()) {
    ++starts;
    pending = [self,method] { (self->*method)(); };
    delay = d;
  }
};
template<typename Item, typename Observer>
struct ScopedObservation {
  Observer* observer;
  Item* source = nullptr;
  void Observe(Item* item) {
    assert(!source && !item->observer);
    source = item;
    source->observer = observer;
  }
  void Reset() {
    if (source) source->observer = nullptr;
    source = nullptr;
  }
};
}
namespace ohos::phone_fork {
bool fork_browser = true;
bool IsPhoneForkBrowser() { return fork_browser; }
bool connected = true;
bool IsPhoneForkServerConnected() { return connected; }
}
namespace network {
int snapshots = 0;
std::set<int> writing;
std::map<int, int> seconds_since_finish;
std::function<void()> after_snapshot;
auto GetBusyPhoneWorkerTokens(base::TimeDelta grace) {
  ++snapshots;
  assert(grace == base::Seconds(30));
  auto busy = writing;
  for (auto [id, age] : seconds_since_finish) {
    if (age < grace.seconds) busy.insert(id);
  }
  if (after_snapshot) std::exchange(after_snapshot, {})();
  return busy;
}
}
namespace download {
struct DownloadItem {
  enum State { IN_PROGRESS, COMPLETE };
  State state = IN_PROGRESS;
  State GetState() { return state; }
  struct Observer {
    virtual void OnDownloadUpdated(DownloadItem*) = 0;
    virtual void OnDownloadRemoved(DownloadItem*) = 0;
    virtual void OnDownloadDestroyed(DownloadItem*) = 0;
  };
  Observer* observer = nullptr;
};
}
namespace content {
struct DownloadManager {
  using DownloadVector = std::vector<download::DownloadItem*>;
  DownloadVector items;
  bool unavailable = false;
  bool InProgressCount() {
    return unavailable || std::ranges::any_of(items, [](auto* item) {
      return item->GetState() == download::DownloadItem::IN_PROGRESS;
    });
  }
  void GetAllDownloads(DownloadVector* out) { *out = items; }
};
enum Visibility { HIDDEN, VISIBLE, OCCLUDED };
constexpr int PAGE_TYPE_NORMAL = 0;
struct Url {
  bool http = true;
  bool SchemeIsHTTPOrHTTPS() const { return http; }
  bool operator==(const Url&) const = default;
};
struct WebContents {
  DownloadManager* manager = nullptr;
  bool visible = false, active = false, pinned = false, post = false, protected_tab = false;
  bool saving = false, loading = false, modal = false, capturing = false;
  bool video = false, beforeunload = false, pending = false, needs_reload = false;
  bool crashed = false, destroyed = false;
  std::function<void()> on_saved;
  void FinishSave() {
    saving = false;
    if (on_saved) std::exchange(on_saved, {})();
  }
  bool occluded = false, opener = false, http = true, live = true;
  int related = 1;
  bool IsActivated() const { return active; }
  bool IsVisible() const { return visible; }
  bool IsPinned() const { return pinned; }
  bool CanShowModalUI() const { return !modal; }
  Visibility GetVisibility() const { return visible ? VISIBLE : (occluded ? OCCLUDED : HIDDEN); }
  bool IsLoading() const { return loading; }
  bool IsBeingCaptured() const { return capturing; }
  int GetCurrentlyPlayingVideoCount() const { return video; }
  bool NeedToFireBeforeUnload() const { return beforeunload; }
  bool HasOpener() const { return opener; }
  const WebContents* GetPrimaryMainFrame() const { return this; }
  const WebContents* GetSiteInstance() const { return this; }
  int GetRelatedActiveContentsCount() const { return related; }
  const WebContents& GetController() const { return *this; }
  const WebContents* GetLastCommittedEntry() const { return this; }
  bool GetPendingEntry() const { return pending; }
  bool NeedsReload() const { return needs_reload; }
  bool IsInitialEntry() const { return false; }
  bool GetHasPostData() const { return post; }
  int GetPageType() const { return PAGE_TYPE_NORMAL; }
  Url GetURL() const { return {http}; }
  Url GetVirtualURL() const { return GetURL(); }
  bool IsCrashed() const { return crashed; }
  bool IsBeingDestroyed() const { return destroyed; }
  bool IsRenderFrameLive() const { return live; }
  WebContents* GetBrowserContext() { return this; }
  DownloadManager* GetDownloadManager() { return manager; }
};
}
namespace chrome {
void WatchPendingPhonePageSave(content::WebContents* w, std::function<void()> cb) {
  if (w->saving) w->on_saved = std::move(cb);
}
bool IsProtectedPhoneTab(content::WebContents* w) { return w->protected_tab; }
}
namespace tabs {
struct TabInterface {
  static auto MaybeGetFromContents(content::WebContents* w) { return w; }
};
}
using namespace performance_manager::policies;
constexpr int kPhoneBackgroundTabDiscard = 1;
constexpr auto kTabAudioProtectionTime = base::Minutes(1);
namespace blink::mojom {
enum class PermissionStatus { GRANTED, DENIED, ASK };
}
enum class PageType { kUnknown, kTab };
struct PageNode;
class PhoneTabDiscardPolicy;
struct PageLiveStateDecorator {
  struct Data {
    PhoneTabDiscardPolicy* observer = nullptr;
    static Data* GetOrCreateForPageNode(const PageNode* page);
    static const Data* FromPageNode(const PageNode* page);
    void AddObserver(PhoneTabDiscardPolicy* p) {
      assert(!observer);
      observer = p;
    }
    void RemoveObserver(PhoneTabDiscardPolicy* p) {
      assert(observer == p);
      observer = nullptr;
    }
    bool video = false, audio = false, mirror = false, window = false, display = false;
    bool usb = false, bluetooth = false, automatic = true;
    bool active = false, pinned = false, devtools = false;
    bool IsCapturingVideo() const { return video; }
    bool IsCapturingAudio() const { return audio; }
    bool IsBeingMirrored() const { return mirror; }
    bool IsCapturingWindow() const { return window; }
    bool IsCapturingDisplay() const { return display; }
    bool IsConnectedToUSBDevice() const { return usb; }
    bool IsConnectedToBluetoothDevice() const { return bluetooth; }
    bool IsAutoDiscardable() const { return automatic; }
    bool IsActiveTab() const { return active; }
    bool IsPinnedTab() const { return pinned; }
    bool IsDevToolsOpen() const { return devtools; }
    bool Protected() const {
      return video || audio || mirror || window || display || usb || bluetooth ||
             !automatic || active || pinned || devtools;
    }
  };
};
struct FrameNode;
struct ProcessNode {
  std::vector<FrameNode*> frames;
  std::vector<int> workers;
  const auto& GetFrameNodes() const { return frames; }
  const auto& GetWorkerNodes() const { return workers; }
};
struct FrameNode {
  PageNode* page;
  ProcessNode* process = nullptr;
  bool active = true;
  bool IsActive() const { return active; }
  ProcessNode* GetProcessNode() const { return process; }
  PageNode* GetPageNode() const { return page; }
};
struct WorkerNode {
  enum class WorkerType { kDedicated, kShared, kService };
  WorkerType type;
  int token;
  std::vector<FrameNode*> frames;
  std::vector<WorkerNode*> clients;
  WorkerType GetWorkerType() const { return type; }
  const WorkerNode& GetWorkerToken() const { return *this; }
  int value() const { return token; }
};
struct GraphOperations {
  // Acyclic worker client graphs in the fixtures below.
  static bool VisitAllWorkerClients(const WorkerNode* node, auto frame, auto worker) {
    for (auto* f : node->frames)
      if (!frame(f)) return false;
    for (auto* w : node->clients)
      if (!worker(w) || !VisitAllWorkerClients(w, frame, worker)) return false;
    return true;
  }
};
struct PageNode {
  FrameNode main{this};
  mutable PageLiveStateDecorator::Data state;
  PageType type = PageType::kTab;
  bool off_record = false;
  enum class LoadingState { kLoading, kLoadedBusy, kLoadedIdle };
  LoadingState loading = LoadingState::kLoadedIdle;
  std::optional<blink::mojom::PermissionStatus> notification;
  auto GetNotificationPermissionStatus() const { return notification; }
  std::shared_ptr<content::WebContents> web = std::make_shared<content::WebContents>();
  bool web_lock = false, db_lock = false, rtc = false, eligible = true;
  int age = 2000, navigation_age = 3600;
  auto GetWebContents() const { return web; }
  auto GetType() const { return type; }
  bool IsVisible() const { return web->visible; }
  bool IsOffTheRecord() const { return off_record; }
  bool IsAudible() const { return false; }
  bool HasPictureInPicture() const { return false; }
  bool UsesWebRTC() const { return rtc; }
  bool IsHoldingWebLock() const { return web_lock; }
  bool IsHoldingBlockingIndexedDBLock() const { return db_lock; }
  auto GetLoadingState() const { return loading; }
  auto GetMainFrameUrl() const { return web->GetURL(); }
  const FrameNode* GetPrimaryMainFrameNode() const { return &main; }
  auto GetLastVisibilityChangeTime() const { return base::TimeTicks::Now() - base::Seconds(age); }
  auto GetTimeSinceLastNavigation() const { return base::Seconds(navigation_age); }
  std::optional<base::TimeDelta> GetTimeSinceLastAudibleChange() const { return {}; }
};
auto PageLiveStateDecorator::Data::GetOrCreateForPageNode(const PageNode* page)
    -> Data* { return &page->state; }
auto PageLiveStateDecorator::Data::FromPageNode(const PageNode* page)
    -> const Data* { return &page->state; }
class PhoneDiscardScheduler;
struct Graph {
  PhoneDiscardScheduler* scheduler = nullptr;
  std::vector<PageNode*> pages;
  std::vector<WorkerNode*> workers;
  auto& GetAllPageNodes() { return pages; }
  const auto& GetAllWorkerNodes() const { return workers; }
  void AddPageNodeObserver(void*) {}
  void RemovePageNodeObserver(void*) {}
};
template<class T> struct GraphOwnedAndRegistered {
  static T* GetFromGraph(Graph* graph) { return graph->scheduler; }
};
enum class CannotDiscardReason { kRecentlyVisible };
enum class CanDiscardResult { kEligible, kProtected };
struct DiscardEligibilityPolicy {
  enum class DiscardReason { PROACTIVE };
  static auto* GetFromGraph(Graph*) { static DiscardEligibilityPolicy p; return &p; }
  auto CanDiscard(const PageNode* page, DiscardReason, bool ignore_recent) {
    assert(ignore_recent);
    return CanDiscardWithCustomRecentVisibilityWindow(
        page, DiscardReason::PROACTIVE, base::Seconds(0));
  }
  CanDiscardResult CanDiscardWithCustomRecentVisibilityWindow(const PageNode* page,
      DiscardReason, base::TimeDelta, std::vector<CannotDiscardReason>* = nullptr) {
    return page->eligible && !page->web->saving && !page->state.Protected() &&
           !page->web->post && !page->web->protected_tab &&
           page->notification != blink::mojom::PermissionStatus::GRANTED
        ? CanDiscardResult::kEligible : CanDiscardResult::kProtected;
  }
};
struct MemorySaverModePolicy {
  static auto* GetInstance() { static MemorySaverModePolicy m; return &m; }
  bool enabled = false;
  bool IsMemorySaverDiscardingEnabled() { return enabled; }
};
struct PageDiscardingHelper {
  static auto* GetFromGraph(Graph*) { static PageDiscardingHelper h; return &h; }
  bool result = false;
  std::vector<const PageNode*> calls;
  bool ImmediatelyDiscardMultiplePages(std::vector<const PageNode*> pages,
      DiscardEligibilityPolicy::DiscardReason, bool ignore_recent) {
    assert(pages.size() == 1 && !ignore_recent);
    calls.push_back(pages.front());
    return result;
  }
};
// WORKER_CHECKS
struct SaverFixture {
  Graph* graph;
  const PageNode* page;
  Graph* GetOwningGraph() { return graph; }
  const PageNode* page_node() { return page; }
  int retries = 0, proceeds = 0, deferrals = 0;
  int mode_hours = 4;
  auto GetTimeBeforeDiscardForCurrentMode() const {
    return base::Minutes(60 * mode_hours);
  }
  bool pending = false;
  void Change(bool enabled) {
    bool& memory_saver_mode_enabled_ = MemorySaverModePolicy::GetInstance()->enabled;
    // MODE_CHANGE
    memory_saver_mode_enabled_ = enabled;
    pending = enabled;
  }
  void StartDiscardTimerIfEnabled(SaverFixture* handle, base::TimeDelta delay) {
    assert(!pending && handle == this);
    pending = true;
    if (delay == base::Seconds(30)) {
      ++retries;
    } else {
      assert(delay == GetTimeBeforeDiscardForCurrentMode());
      ++deferrals;
    }
  }
  void Fire() {
    assert(std::exchange(pending, false));
    auto* tab_handle = this;
    // TIMER_CALLBACK
    ++proceeds;
  }
};
class PhoneTabDiscardPolicy : public PhoneDiscardScheduler,
                              public download::DownloadItem::Observer {
 public:
  Graph graph;
  Graph* GetOwningGraph() { return &graph; }
  void Add(PageNode* page) {
    graph.pages.push_back(page);
    OnPageNodeAdded(page);
  }
  void Remove(PageNode* page) {
    OnBeforePageNodeRemoved(page);
    assert(std::erase(graph.pages, page) == 1 && !page->state.observer);
  }
  int Delay() const { return timer_.IsRunning() ? timer_.delay.seconds : -1; }
  void Fire(int expected = 30) {
    assert(Delay() == expected);
    std::exchange(timer_.pending, {})();
  }
"""

CASES = r"""
 public:
  static bool Exclusive(const PageNode& page) { return HasExclusiveMainRenderer(&page); }
};

int main() {
  PhoneTabDiscardPolicy p;
  PageNode a, b, extra[4];
  p.graph.pages = {&a, &b, &extra[0], &extra[1], &extra[2], &extra[3]};
  content::DownloadManager manager;
  ProcessNode shared, sole;
  for (auto* page : p.graph.pages) {
    page->main.process = page == &b ? &sole : &shared;
    page->main.process->frames.push_back(&page->main);
    page->web->manager = &manager;
    page->web->pinned = page != &a;
  }
  auto& helper = *PageDiscardingHelper::GetFromGraph(&p.graph);
  auto& calls = helper.calls;
  p.graph.scheduler = &p;
  p.OnPassedToGraph(&p.graph);
  auto wake = [&]() {
    p.OnLoadingStateChanged(&a, PageNode::LoadingState::kLoadedIdle);
    p.Fire();
  };
  // The presence of a foreign frame (even a subframe), a worker or an
  // inactive main frame removes the preference, not discard eligibility.
  assert(!p.Exclusive(a) && p.Exclusive(b));
  sole.workers.push_back(1);
  assert(!p.Exclusive(b));
  sole.workers.clear();
  FrameNode subframe{&a, &sole};
  sole.frames.push_back(&subframe);
  assert(!p.Exclusive(b));
  sole.frames.pop_back();
  b.main.active = false;
  assert(!p.Exclusive(b));
  b.main.active = true;

  // Six live pages: five share one process; b owns a second. b has been
  // hidden long enough, but its last navigation was two seconds too recent.
  helper.result = true;
  auto& foreground = *extra[3].web;
  foreground.active = foreground.visible = true;
  foreground.pinned = b.web->pinned = false;
  a.age = 1800;
  b.navigation_age = 1798;
  wake();
  assert(calls.empty());
  a.age += 30;
  b.navigation_age += 30;
  p.Fire();
  assert(calls.size() == 1 && calls.back() == &b && p.Delay() == -1);
  a.age = 1858;
  wake();
  assert(calls.size() == 2 && calls.back() == &b);
  ++a.age;
  wake();
  assert(calls.size() == 3 && calls.back() == &a);
  calls.clear();
  a.age = 2000;
  b.navigation_age = 3600;

  // The related-window count and opener guard operate independently of
  // process sharing. A hidden active tab and an occluded tab are protected.
  b.web->opener = true;
  a.web->related = 2;
  wake();
  assert(calls.empty() && p.Delay() == -1);
  a.web->related = 1;
  foreground.visible = false;
  a.web->occluded = true;
  wake();
  assert(calls.empty() && p.Delay() == -1);
  a.web->occluded = false;
  // A diagnostic tab or dormant placeholder is not a sixth live HTTP page.
  foreground.http = false;
  wake();
  assert(calls.empty() && p.Delay() == -1);
  foreground.http = true;
  foreground.live = false;
  wake();
  assert(calls.empty() && p.Delay() == -1);
  foreground.live = true;
  wake();
  assert(calls.size() == 1 && calls.back() == &a);
  calls.clear();
  helper.result = false;
  b.web->opener = false;
  b.web->pinned = true;

  // The Memory Saver callback can bypass the phone scan and its five-page
  // floor. Keep its own mode interval and recheck the current page at expiry.
  auto timer_action = [&] { return CheckPhoneSaverTimer(&p.graph, &a); };
  for (int hours : {2, 4, 6}) {
    SaverFixture held{&p.graph, &a};
    held.mode_hours = hours;
    held.Change(true);
    a.web_lock = true;
    held.Fire();
    assert(held.pending && held.deferrals == 1 && !held.proceeds && !held.retries);
    a.web_lock = false;
    a.db_lock = true;
    held.Fire();
    assert(held.pending && held.deferrals == 2 && !held.proceeds && !held.retries);
    a.db_lock = false;
    held.Fire();
    assert(!held.pending && held.proceeds == 1);
    held.Change(false);
    a.web_lock = true;
    p.Fire();
    assert(calls.empty() && p.Delay() == -1);
    a.web_lock = false;
  }
  for (bool* flag : {&a.rtc, &a.web->occluded, &a.web->opener, &a.web->modal,
                     &a.web->loading, &a.web->video, &a.web->beforeunload,
                     &a.web->pending, &a.web->needs_reload}) {
    *flag = true;
    assert(timer_action() == PhoneSaverAction::kDefer);
    ohos::phone_fork::fork_browser = false;
    assert(timer_action() == PhoneSaverAction::kProceed);
    ohos::phone_fork::fork_browser = true;
    *flag = false;
    assert(timer_action() == PhoneSaverAction::kProceed);
  }
  a.web->related = 2;
  assert(timer_action() == PhoneSaverAction::kDefer);
  a.web->related = 1;
  a.loading = PageNode::LoadingState::kLoadedBusy;
  assert(timer_action() == PhoneSaverAction::kDefer);
  a.loading = PageNode::LoadingState::kLoadedIdle;
  a.web_lock = true;
  for (bool* flag : {&a.web->visible, &a.web->crashed, &a.web->destroyed,
                     &a.web->protected_tab, &a.web->post, &a.off_record,
                     &a.state.active, &a.state.video, &a.state.pinned}) {
    *flag = true;
    assert(timer_action() == PhoneSaverAction::kStop);
    *flag = false;
  }
  a.web->live = false;
  assert(timer_action() == PhoneSaverAction::kStop);
  a.web->live = true;
  a.web_lock = false;

  // A shared writer protects all active client pages, not other tabs in the
  // same renderer. Tab a's second client frame runs in a different process.
  using Type = WorkerNode::WorkerType;
  WorkerNode writer{Type::kShared, 1, {&a.main, &subframe, &b.main}, {}};
  WorkerNode parent{Type::kDedicated, 2, {&subframe}, {}};
  WorkerNode nested{Type::kDedicated, 3, {}, {&parent}};
  WorkerNode service{Type::kService, 4, {&a.main}, {}};
  assert(network::snapshots == 0);
  p.graph.workers = {&writer, &parent, &nested, &service};
  network::writing = {1};
  // A separate Chromium timer handles user-enabled Memory Saver. Its
  // client must survive while a write is outstanding, even after the
  // ordinary scan has been disabled by that preference.
  ohos::phone_fork::fork_browser = false;
  ohos::phone_fork::connected = false;
  assert(timer_action() == PhoneSaverAction::kProceed);
  ohos::phone_fork::fork_browser = true;
  assert(timer_action() == PhoneSaverAction::kStop);
  assert(network::snapshots == 0);
  ohos::phone_fork::connected = true;
  assert(timer_action() == PhoneSaverAction::kRetry);
  a.web_lock = true;
  assert(timer_action() == PhoneSaverAction::kDefer);
  a.web_lock = false;
  extra[0].web->pinned = false;
  assert(CheckPhoneSaverTimer(&p.graph, &extra[0]) == PhoneSaverAction::kProceed);
  extra[0].web->pinned = true;
  SaverFixture saver{&p.graph, &a};
  saver.Change(false);
  assert(p.Delay() == -1);
  saver.Change(true);
  wake();
  assert(p.Delay() == -1 && calls.empty());
  saver.Fire();
  assert(saver.pending && saver.retries == 1 && !saver.proceeds);
  // Switching off drops the only outstanding retry. With no other page
  // events the phone scan must resume, and re-check the worker.
  saver.Change(false);
  assert(!saver.pending && p.Delay() == 30);
  p.Fire();
  assert(calls.empty() && p.Delay() == 30);
  saver.Change(true);
  p.Fire();
  assert(calls.empty() && p.Delay() == -1);
  network::writing.clear();
  network::seconds_since_finish[1] = 29;
  assert(timer_action() == PhoneSaverAction::kRetry);
  saver.Fire();
  assert(saver.pending && saver.retries == 2 && !saver.proceeds);
  network::seconds_since_finish[1] = 30;
  assert(timer_action() == PhoneSaverAction::kProceed);
  saver.Fire();
  assert(!saver.pending && saver.proceeds == 1);
  // No indefinite wake-ups for a tab that is otherwise protected.
  a.eligible = false;
  network::writing = {1};
  assert(timer_action() == PhoneSaverAction::kStop);
  a.eligible = true;
  network::writing.clear();
  p.graph.scheduler = nullptr;
  saver.Change(false);
  assert(p.Delay() == -1);
  p.graph.scheduler = &p;
  network::after_snapshot = [] { ohos::phone_fork::connected = false; };
  assert(timer_action() == PhoneSaverAction::kStop);
  ohos::phone_fork::connected = true;
  network::seconds_since_finish.clear();
  network::snapshots = 0;
  network::writing = {1};
  helper.result = true;
  b.web->pinned = extra[0].web->pinned = false;
  extra[0].age = 1900;
  wake();
  assert(calls.size() == 1 && calls.back() == &extra[0] && p.Delay() == -1);
  calls.clear();
  extra[0].web->pinned = true;
  network::snapshots = 0;
  wake();
  assert(network::snapshots == 1 && calls.empty() && p.Delay() == 30);
  // The old client entered BFCache. Its replacement is not a client.
  FrameNode old_b{&b, &sole, false};
  writer.frames.back() = &old_b;
  p.Fire();
  assert(calls.size() == 1 && calls.back() == &b && p.Delay() == -1);
  calls.clear();
  writer.frames.back() = &b.main;

  // The exclusive page b is about to reach the age threshold, but its
  // worker is busy. It must not delay a through the preference window.
  writer.frames = {&b.main};
  a.age = 1800;
  b.navigation_age = 1798;
  wake();
  assert(calls.size() == 1 && calls.back() == &a && p.Delay() == -1);
  calls.clear();
  a.age = 2000;
  b.navigation_age = 3600;
  writer.frames = {&a.main, &subframe, &b.main};
  b.web->pinned = true;

  // A nested dedicated writer protects its parent's client subframe even
  // after the shared worker finishes. Idle workers stay alive throughout.
  network::writing = {1, 3, 4};
  wake();
  network::writing.erase(1);
  p.Fire();
  assert(calls.empty() && p.Delay() == 30);
  network::writing.erase(3);
  network::seconds_since_finish[3] = 29;
  p.Fire();
  assert(calls.empty() && p.Delay() == 30);
  network::seconds_since_finish[3] = 30;
  p.Fire();
  assert(calls.size() == 1 && calls.back() == &a && p.Delay() == -1);
  calls.clear();

  // No snapshot for a graph below the live threshold or with no eligible tab.
  network::snapshots = 0;
  extra[3].web->live = false;
  wake();
  extra[3].web->live = true;
  a.web_lock = true;
  wake();
  a.web_lock = false;
  assert(!network::snapshots && calls.empty() && p.Delay() == -1);

  // A write begins while ranking. The final check must catch it and re-read
  // current eligibility after the timer, even if a different tab now wins.
  network::after_snapshot = [] { network::writing.insert(1); };
  wake();
  assert(network::snapshots == 2 && calls.empty() && p.Delay() == 30);
  a.web->visible = true;
  network::writing.clear();
  network::seconds_since_finish.clear();
  b.web->pinned = false;
  p.Fire();
  assert(calls.size() == 1 && calls.back() == &b && p.Delay() == -1);
  calls.clear();
  a.web->visible = false;
  b.web->pinned = true;
  p.graph.workers.clear();

  // A dormant scan has no future wake-up if a site's notification
  // permission is the last blocker. The permission may be granted again
  // before the delayed scan. Ignore unrelated settings changes.
  using Status = blink::mojom::PermissionStatus;
  auto permission = [&](Status value) {
    auto previous = std::exchange(a.notification, value);
    p.OnPageNotificationPermissionStatusChange(&a, previous);
  };
  permission(Status::GRANTED);
  assert(p.Delay() == -1);
  wake();
  assert(calls.empty() && p.Delay() == -1);
  permission(Status::DENIED);
  assert(calls.empty() && p.Delay() == 30);
  permission(Status::GRANTED);
  p.Fire();
  assert(calls.empty() && p.Delay() == -1);
  for (bool* flag : {&a.web->visible, &a.state.active, &a.off_record}) {
    *flag = true;
    permission(Status::ASK);
    permission(Status::DENIED);
    permission(Status::GRANTED);
    assert(p.Delay() == -1);
    *flag = false;
  }
  permission(Status::ASK);
  p.Fire();
  assert(calls.size() == 1 && calls.back() == &a && p.Delay() == -1);
  calls.clear();
  permission(Status::DENIED);
  assert(p.Delay() == -1);

  // An old hidden page was the only potential candidate. Releasing its last
  // live-state block must restart a stopped scan without any tab navigation.
  using Data = PageLiveStateDecorator::Data;
  using Policy = PhoneTabDiscardPolicy;
  struct Signal {
    bool Data::*field;
    void (Policy::*notify)(const PageNode*);
    bool blocks_when = true;
  };
  const Signal signals[] = {
      {&Data::video, &Policy::OnIsCapturingVideoChanged},
      {&Data::audio, &Policy::OnIsCapturingAudioChanged},
      {&Data::mirror, &Policy::OnIsBeingMirroredChanged},
      {&Data::window, &Policy::OnIsCapturingWindowChanged},
      {&Data::display, &Policy::OnIsCapturingDisplayChanged},
      {&Data::usb, &Policy::OnIsConnectedToUSBDeviceChanged},
      {&Data::bluetooth, &Policy::OnIsConnectedToBluetoothDeviceChanged},
      {&Data::automatic, &Policy::OnIsAutoDiscardableChanged, false},
      {&Data::active, &Policy::OnIsActiveTabChanged},
      {&Data::pinned, &Policy::OnIsPinnedTabChanged},
      {&Data::devtools, &Policy::OnIsDevToolsOpenChanged},
  };
  for (auto signal : signals) {
    auto set = [&](bool blocked) {
      assert(a.state.observer == &p);
      a.state.*signal.field = blocked == signal.blocks_when;
      (a.state.observer->*signal.notify)(&a);
    };
    set(true);
    assert(p.Delay() == -1);
    wake();
    assert(calls.empty() && p.Delay() == -1);
    set(false);
    assert(calls.empty() && p.Delay() == 30);
    set(true);  // Reacquired during the grace period.
    p.Fire();
    assert(calls.empty() && p.Delay() == -1);
    set(false);
    p.Fire();
    assert(calls.size() == 1 && calls.back() == &a && p.Delay() == -1);
    calls.clear();
  }

  // Release two protections in a burst. A third remains active across the
  // first check, and a Worker starts writing just before the next one.
  a.state.video = a.state.audio = a.state.mirror = true;
  wake();
  const int started = base::OneShotTimer::starts;
  a.state.video = false;
  a.state.observer->OnIsCapturingVideoChanged(&a);
  a.state.audio = false;
  a.state.observer->OnIsCapturingAudioChanged(&a);
  assert(base::OneShotTimer::starts == started + 1);
  p.Fire();
  assert(calls.empty() && p.Delay() == -1);
  a.state.mirror = false;
  a.state.observer->OnIsBeingMirroredChanged(&a);
  p.graph.workers = {&writer};
  network::writing = {1};
  p.Fire();
  assert(calls.empty() && p.Delay() == 30);
  network::writing.clear();
  p.Fire();
  assert(calls.size() == 1 && calls.back() == &a && p.Delay() == -1);
  calls.clear();
  p.graph.workers.clear();

  // Added nodes still have an unknown type. Visible and active pages do not
  // initiate background work, and private pages are never observed.
  PageNode newcomer, private_page;
  private_page.off_record = true;
  p.Add(&private_page);
  assert(!private_page.state.observer);
  newcomer.type = PageType::kUnknown;
  p.Add(&newcomer);
  assert(newcomer.state.observer == &p);
  newcomer.state.observer->OnIsPinnedTabChanged(&newcomer);
  newcomer.type = PageType::kTab;
  newcomer.web->visible = true;
  newcomer.state.observer->OnIsDevToolsOpenChanged(&newcomer);
  newcomer.web->visible = false;
  newcomer.state.active = true;
  newcomer.state.observer->OnIsCapturingAudioChanged(&newcomer);
  assert(p.Delay() == -1);
  newcomer.state.active = false;
  newcomer.state.observer->OnIsActiveTabChanged(&newcomer);
  p.Remove(&newcomer);
  p.Remove(&private_page);
  a.web_lock = true;
  p.Fire();
  assert(calls.empty() && p.Delay() == -1);
  a.web_lock = false;

  // A disconnect may become known after scheduling or during the final
  // snapshot. No new proactive work until a fresh connected test case.
  p.graph.workers = {&writer};
  network::snapshots = 0;
  p.OnLoadingStateChanged(&a, PageNode::LoadingState::kLoadedIdle);
  ohos::phone_fork::connected = false;
  p.Fire();
  assert(!network::snapshots && calls.empty() && p.Delay() == -1);
  p.OnIsVisibleChanged(&a);
  assert(p.Delay() == -1);
  ohos::phone_fork::connected = true;
  network::after_snapshot = [] {
    network::after_snapshot = [] { ohos::phone_fork::connected = false; };
  };
  wake();
  assert(network::snapshots == 2 && !ohos::phone_fork::connected);
  assert(calls.empty() && p.Delay() == -1);
  ohos::phone_fork::connected = true;
  wake();
  assert(calls.size() == 1 && calls.back() == &a && p.Delay() == -1);
  calls.clear();
  p.graph.workers.clear();

  // Seven live pages. Closing a background popup leaves its opener as the
  // only eligible page. The count can still be stale inside the graph event.
  PageNode popup;
  popup.web->pinned = true;
  p.Add(&popup);
  a.web->related = 2;
  helper.result = true;
  wake();
  assert(p.Delay() == -1 && calls.empty());
  p.Remove(&popup);
  a.web->related = 1;
  assert(p.Delay() == 30 && calls.empty());
  p.Fire();
  assert(calls.size() == 1 && calls.back() == &a && p.Delay() == -1);
  calls.clear();

  // An unrelated navigation or a replacement popup cannot grant eligibility.
  // One notification burst triggers one fresh scan and never starts polling.
  a.web->related = 2;
  wake();
  p.Add(&popup);
  p.OnMainFrameDocumentChanged(&b);
  p.Remove(&popup);
  p.Fire();
  assert(calls.empty() && p.Delay() == -1);
  a.web->related = 1;
  a.web->opener = true;
  p.OnMainFrameDocumentChanged(&b);
  p.Fire();
  assert(calls.empty() && p.Delay() == -1);
  p.OnOpenerFrameNodeChanged(&a, nullptr);
  assert(p.Delay() == -1);
  a.web->opener = false;
  p.OnOpenerFrameNodeChanged(&a, &b.main);
  a.web_lock = true;
  p.Fire();
  assert(calls.empty() && p.Delay() == -1);
  a.web_lock = false;
  p.OnPageIsHoldingWebLockChanged(&a);
  p.Fire();
  assert(calls.size() == 1 && calls.back() == &a && p.Delay() == -1);
  calls.clear();

  // No relationship blocker, fewer than six tabs, or a detached graph.
  p.OnMainFrameDocumentChanged(&b);
  assert(p.Delay() == -1);
  a.web->related = 2;
  p.Remove(&extra[3]);
  wake();
  p.Remove(&b);
  assert(p.Delay() == -1);
  p.Add(&b);
  p.Add(&extra[3]);
  wake();
  p.OnTakenFromGraph(&p.graph);
  for (auto* page : p.graph.pages) assert(!page->state.observer);
  p.OnPassedToGraph(&p.graph);
  for (auto* page : p.graph.pages) assert(page->state.observer == &p);
  p.Remove(&b);
  p.Add(&b);
  assert(p.Delay() == -1);
  a.web->related = 1;
  helper.result = false;

  // Only a is otherwise eligible. No DownloadItem exists during reservation.
  a.web->saving = true;
  wake();
  assert(a.web->on_saved && p.Delay() == -1 && calls.empty());
  auto stale = std::move(a.web->on_saved);
  wake();
  stale();
  assert(p.Delay() == -1);
  a.web->FinishSave();
  a.web->saving = true;  // A new save began before the timer fired.
  p.Fire();
  assert(a.web->on_saved && p.Delay() == -1 && calls.empty());
  a.web->FinishSave();
  a.web_lock = true;
  p.Fire();
  assert(p.Delay() == -1 && calls.empty());
  a.web_lock = false;

  // Independent pages each request one check. Completion never discards inline.
  a.web->saving = b.web->saving = true;
  wake();
  assert(a.web->on_saved && b.web->on_saved && p.Delay() == -1);
  b.web->FinishSave();
  assert(p.Delay() == 30);
  a.web->FinishSave();
  assert(p.Delay() == 30 && calls.empty());
  helper.result = true;
  p.Fire();
  assert(calls.size() == 1 && calls.back() == &a && p.Delay() == -1);
  calls.clear();
  helper.result = false;

  // A pending save must not reschedule a detached or reattached graph.
  a.web->saving = true;
  wake();
  assert(a.web->on_saved && p.Delay() == -1);
  p.OnTakenFromGraph(&p.graph);
  p.OnPassedToGraph(&p.graph);
  a.web->FinishSave();
  assert(p.Delay() == -1);

  // Repeated failures get one extra check. An independent event starts
  // another attempt. Never keep the original candidate over a timer.
  wake();
  p.Fire();
  assert(calls.size() == 2 && p.Delay() == -1);
  wake();
  a.web->visible = true;
  b.web->pinned = false;
  helper.result = true;
  p.Fire();
  assert(calls.size() == 4 && calls.back() == &b && p.Delay() == -1);
  a.web->visible = false;
  b.web->pinned = true;

  // An age deadline takes precedence over the fallback.
  helper.result = false;
  b.age = 1680;
  wake();
  assert(p.Delay() == 120);
  b.age = 2000;
  p.Fire(120);
  a.web->post = true;
  p.Fire();
  a.web->post = false;
  assert(calls.size() == 6 && p.Delay() == -1);

  // A retry must check current eligibility, including newly protected
  // pending closes, active tabs, and a drop below the retention threshold.
  for (bool* flag : {&a.web->protected_tab, &a.web->active, &a.rtc,
                     &MemorySaverModePolicy::GetInstance()->enabled}) {
    wake();
    *flag = true;
    const auto before = calls.size();
    p.Fire();
    assert(calls.size() == before && p.Delay() == -1);
    *flag = false;
  }
  wake();
  a.eligible = false;
  p.Fire();
  assert(p.Delay() == -1);
  a.eligible = true;
  wake();
  p.Remove(&extra[3]);
  const auto before = calls.size();
  p.Fire();
  assert(calls.size() == before && p.Delay() == -1);
  p.Add(&extra[3]);

  // One observed download, no polling or rescheduling on progress.
  download::DownloadItem first, second, replacement;
  wake();
  manager.items = {&first, &second};
  p.Fire();
  assert(first.observer && !second.observer && p.Delay() == -1);
  first.observer->OnDownloadUpdated(&first);
  assert(p.Delay() == -1);
  first.state = download::DownloadItem::COMPLETE;
  first.observer->OnDownloadUpdated(&first);
  assert(!first.observer && !second.observer);
  p.Fire();
  assert(second.observer && p.Delay() == -1);
  second.observer->OnDownloadRemoved(&second);
  manager.items = {&replacement};
  p.Fire();
  assert(!second.observer && replacement.observer);
  replacement.state = download::DownloadItem::COMPLETE;
  replacement.observer->OnDownloadUpdated(&replacement);
  a.web_lock = a.db_lock = true;
  p.Fire();
  a.web_lock = false;
  p.OnPageIsHoldingWebLockChanged(&a);
  assert(p.Delay() == -1);
  a.db_lock = false;
  p.OnPageIsHoldingBlockingIndexedDBLockChanged(&a);
  a.web_lock = true;
  p.Fire();
  assert(calls.size() == before + 1 && p.Delay() == -1);
  a.web_lock = false;
  p.OnPageIsHoldingWebLockChanged(&a);
  helper.result = true;
  p.Fire();
  assert(calls.size() == before + 2 && p.Delay() == -1);

  // Unavailable manager or unobservable item never allows a discard.
  a.web->manager = nullptr;
  wake();
  p.Fire();
  assert(p.Delay() == -1);
  a.web->manager = &manager;
  manager.unavailable = true;
  wake();
  p.Fire();
  assert(calls.size() == before + 2 && p.Delay() == -1);
  manager.unavailable = false;
  manager.items = {&second};
  wake();
  second.state = download::DownloadItem::COMPLETE;
  second.observer->OnDownloadUpdated(&second);
  a.web->visible = true;
  p.Fire();
  assert(calls.size() == before + 2 && p.Delay() == -1);
  a.web->visible = false;
  second.state = download::DownloadItem::IN_PROGRESS;
  wake();
  second.observer->OnDownloadDestroyed(&second);
  assert(!second.observer && p.Delay() == -1);
  wake();
  p.OnIsVisibleChanged(&a);
  p.OnTakenFromGraph(&p.graph);
  assert(!second.observer && p.Delay() == -1);
  for (auto* page : p.graph.pages) assert(!page->state.observer);
}
"""


if __name__ == '__main__':
    main()
