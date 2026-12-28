#!/usr/bin/env python3
"""Run Chromium's spare pool pressure, adoption and warm-up gates on the host."""
from pathlib import Path
import subprocess
import tempfile


def function(source, signature):
    start = source.index(signature)
    return source[start:source.index('\n}', start) + 2] + '\n'


def main():
    fork = Path(__file__).resolve().parents[1]
    path = 'content/browser/renderer_host/spare_render_process_host_manager_impl.cc'
    overlay = (fork / 'renderer.patch').read_text()
    section = overlay[overlay.index('--- a/' + path + '\n'):].split('\n--- a/', 1)[0]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        target = root / path
        target.parent.mkdir(parents=True)
        target.write_bytes((fork.parents[1] / 'src' / path).read_bytes())
        subprocess.run(['patch', '-s', '--batch', '--fuzz=0', '-p1'], cwd=root,
                       input=section + '\n', text=True, check=True)
        source = target.read_text()
        cls = 'SpareRenderProcessHostManagerImpl::'
        start = source.index('// Don\'t create a spare renderer when the system is under load.')
        gate = source[start:source.index('#if BUILDFLAG(IS_ANDROID)', start)]
        bodies = function(source, 'base::MemoryLimit GetMemoryLimitThreshold()')
        for name in ('WarmupSpare', 'MaybeTakeSpare'):
            entry = source.index(f'RenderProcessHost* {cls}{name}(')
            if name == 'WarmupSpare':
                entry = source.index(f'RenderProcessHost* {cls}{name}(', entry + 1)
            assert source[source.index('{', entry) + 1:].lstrip().startswith(
                'CancelPhoneSpareRelease();')
        ids = function(source, f'std::vector<ChildProcessId> {cls}GetSpareIds(')
        bodies += ids.replace(cls, '', 1)
        for method in ('DeferredWarmupSpare', 'CleanupSpares', 'CleanupExtraSpares',
                       'TrimSpares', 'ReleaseSpare',
                       'OnUpdateMemoryLimit', 'OnPhoneCriticalMemory', 'OnReleaseMemory',
                       'CanHandlePhonePressure', 'ArePhoneSparesUnused',
                       'ArePhoneSparesReady', 'CancelPhoneSpareRelease',
                       'MaybePostPhoneSpareRelease', 'ReleasePhoneSpares',
                       'RenderProcessReady', 'ShouldCreateExtraSpare'):
            result = 'bool' if method.startswith(('CanHandle', 'Are', 'Should')) else 'void'
            body = function(source, f'{result} {cls}{method}(').replace(cls, '', 1)
            # std::ranges::contains is C++23. The host harness uses C++20.
            bodies += body.replace('std::ranges::contains(', 'HasHost(')
        program = STUBS.replace('// WARMUP_GATE', gate) + bodies + CASES
        binary = root / 'spare_pressure'
        subprocess.run(['c++', '-std=c++20', '-Wall', '-Wextra', '-Werror', '-x',
                        'c++', '-', '-o', binary], input=program, cwd=root,
                       text=True, check=True)
        subprocess.run([binary], cwd=root, check=True)


STUBS = r"""
#include <algorithm>
#include <cassert>
#include <deque>
#include <functional>
#include <memory>
#include <optional>
#include <string_view>
#include <utility>
#include <vector>
#define FROM_HERE 0
#define UMA_HISTOGRAM_TIMES(...) ((void)0)
using ChildProcessId = int;
bool HasHost(const auto& hosts, auto* host) {
  return std::ranges::find(hosts, host) != hosts.end();
}
#define CHECK(x) assert(x)
#define CHECK_EQ(a, b) assert((a) == (b))
template<class T> using raw_ptr = T*;
namespace ohos::phone_fork {
bool browser = true, connected = true;
bool IsPhoneForkBrowser() { return browser; }
bool IsPhoneForkServerConnected() { return browser && connected; }
}
namespace base {
struct ElapsedTimer {};
using TimeDelta = int;
template<class T> struct WeakPtr {
  T* ptr;
  std::shared_ptr<bool> valid{};
  T* get() const { return !valid || *valid ? ptr : nullptr; }
  T* operator->() const { return get(); }
  explicit operator bool() const { return get(); }
};
template<class T> struct WeakPtrFactory {
  T* ptr;
  std::shared_ptr<bool> valid = std::make_shared<bool>(true);
  ~WeakPtrFactory() { *valid = false; }
  bool HasWeakPtrs() const { return valid.use_count() > 1; }
  WeakPtr<T> GetWeakPtr() { return {ptr, valid}; }
  void InvalidateWeakPtrs() {
    *valid = false;
    valid = std::make_shared<bool>(true);
  }
};
template<class T> auto BindOnce(auto method, WeakPtr<T> weak, auto... args) {
  return [=] { if (weak) std::invoke(method, weak.get(), args...); };
}
struct OnceClosure {
  std::function<void()> action;
  OnceClosure() = default;
  OnceClosure(OnceClosure&& old) : action(std::exchange(old.action, {})) {}
  void operator=(auto fn) { action = std::move(fn); }
  explicit operator bool() const { return bool(action); }
  void Reset() { action = {}; }
};
struct SingleThreadTaskRunner {
  std::deque<OnceClosure> posted;
  bool reject = false;
  static auto* GetCurrentDefault() { static SingleThreadTaskRunner ui; return &ui; }
  bool PostNonNestableTask(int, OnceClosure task) {
    if (reject) return false;
    posted.push_back(std::move(task));
    return true;
  }
  void RunOne() {
    assert(!posted.empty());
    auto task = std::move(posted.front());
    posted.pop_front();
    task.action();
  }
  void Drain() { while (!posted.empty()) RunOne(); }
};
auto Unretained(auto* ptr) { return ptr; }
auto BindOnce(auto... args) { return std::bind_front(args...); }
struct MemoryLimit {
  int value;
  auto operator<=>(const MemoryLimit&) const = default;
  static MemoryLimit CriticalPressureThreshold() { return {0}; }
  static MemoryLimit ModeratePressureThreshold() { return {50}; }
  static MemoryLimit NoPressureThreshold() { return {100}; }
};
struct Feature {
  const char* name;
  bool enabled = false;
} kStatefulMemoryPressure{"stateful"};
struct FeatureList {
  static inline bool overridden = false;
  static inline bool installed = true;
  static FeatureList* GetInstance() { static FeatureList list; return installed ? &list : nullptr; }
  static bool IsEnabled(Feature f) { return f.enabled; }
  bool IsFeatureOverridden(std::string_view name) const {
    assert(name == "kill");
    return overridden;
  }
};
void UmaHistogramEnumeration(auto, auto) {}
}
base::Feature kKillSpareRenderOnMemoryPressure{"kill"},
              kSpareRPHKeepOneAliveOnMemoryPressure{"keep"},
              kSpareRPHUseCriticalMemoryPressure{"critical"};
struct BrowserMainRunner {
  static inline bool exited = false;
  static bool ExitedMainMessageLoop() { return exited; }
};
struct BrowserContext {
  base::WeakPtr<BrowserContext> GetWeakPtr() { return {this}; }
  bool ShutdownStarted() { return false; }
};
struct RenderProcessHost {
  bool ready = true, idle = true, visible = false, shutdown = false;
  static inline int sequence = 0;
  const ChildProcessId id = ++sequence;
  ChildProcessId GetID() { return id; }
  bool initialized = true, deleting = false;
  bool IsInitializedAndNotDead() { return initialized; }
  bool IsDeletingSoon() { return deleting; }
  int destroyed = 0;
  bool IsReady() { return ready; }
  bool HostHasNotBeenUsed() { return idle; }
  int VisibleClientCount() { return visible; }
  auto* GetBrowserContext() { return this; }
  bool ShutdownStarted() { return shutdown; }
  static bool IsProcessLimitReached() { return false; }
  void RemoveObserver(auto*) {}
};
enum class SpareRendererDispatchResult { kUsed, kTimeout, kMemoryPressure };
using NoSpareRendererReason = SpareRendererDispatchResult;
auto MapToNoSpareRendererReason(auto result) { return result; }
struct Pool {
  using SpareRenderProcessHostManagerImpl = Pool;
  std::vector<RenderProcessHost*> spare_rphs_;
  std::optional<int> spare_renderer_maybe_take_timer_{1};
  std::unique_ptr<base::ElapsedTimer> delay_timer_;
  struct Timer {
    int stops = 0;
    std::function<void()> task;
    void Start(int, int, auto callback) { task = std::move(callback); }
    bool IsRunning() const { return bool(task); }
    void Stop() { ++stops; task = {}; }
    void Fire() { if (task) std::exchange(task, {})(); }
  } deferred_destroy_timer_, deferred_warmup_timer_;
  int warmups = 0;
  bool admitted = false;
  void WarmupSpare(BrowserContext*, std::optional<base::TimeDelta>) {
    CancelPhoneSpareRelease();
    ++warmups;
    // Count callback entry separately from passing Chromium's creation gate.
    RenderProcessHost candidate;
    admitted = CheckWarmup(&candidate) != nullptr;
  }
  base::OnceClosure phone_spare_release_;
  base::WeakPtrFactory<Pool> phone_pressure_weak_factory_{this};
  std::optional<int> process_startup_timer_{1};
  NoSpareRendererReason no_spare_renderer_reason_ = NoSpareRendererReason::kTimeout;
  static constexpr int kSpareRendererDispatchResultUmaName = 1;
  struct Observer {
    std::function<void(RenderProcessHost*)> ready;
    void OnSpareRenderProcessHostReady(RenderProcessHost* h) { ready(h); }
    void OnSpareRenderProcessHostRemoved(RenderProcessHost*) {}
  };
  std::vector<Observer> observer_list_;
  bool is_browser_idle_ = true;
  int extra = 0;
  base::MemoryLimit limit{0};
  base::MemoryLimit memory_limit() const { return limit; }
  size_t target = 1;
  size_t GetTargetSpareRPHCount() const { return target; }
  void MaybeCreateExtraSpare() { if (ShouldCreateExtraSpare()) ++extra; }
  void DestroySpare(RenderProcessHost* host, std::optional<SpareRendererDispatchResult> result) {
    assert(result == SpareRendererDispatchResult::kMemoryPressure ||
           result == SpareRendererDispatchResult::kTimeout);
    ++host->destroyed;
  }
  Pool(std::initializer_list<RenderProcessHost*> hosts) : spare_rphs_(hosts) {}
  RenderProcessHost* CheckWarmup(RenderProcessHost* candidate) {
    // WARMUP_GATE
    return candidate;
  }
"""

CASES = r"""
};
int main() {
  using namespace ohos::phone_fork;
  using Result = SpareRendererDispatchResult;
  BrowserContext context;
  auto* ui = base::SingleThreadTaskRunner::GetCurrentDefault();
  // A warning can precede the timer or race another warm-up that already
  // consumed the delay metric. Exercise the actual deferred callback.
  for (bool global : {false, true}) {
    Pool queued{};
    queued.DeferredWarmupSpare(&context, 2, std::nullopt);
    queued.limit = {global ? 50 : 100};
    queued.OnReleaseMemory();
    assert(queued.deferred_warmup_timer_.IsRunning() && queued.delay_timer_);
    if (global) {
      queued.limit = {0};
      queued.OnReleaseMemory();
    } else {
      queued.OnPhoneCriticalMemory();
    }
    queued.OnPhoneCriticalMemory();
    assert(!queued.deferred_warmup_timer_.IsRunning() && !queued.delay_timer_);
    assert(queued.deferred_warmup_timer_.stops == 1 && !queued.deferred_destroy_timer_.stops);
    assert(queued.no_spare_renderer_reason_ == NoSpareRendererReason::kMemoryPressure);
    queued.limit = {100};
    queued.OnUpdateMemoryLimit();
    queued.deferred_warmup_timer_.Fire();
    assert(!queued.warmups);
    queued.DeferredWarmupSpare(&context, 2, std::nullopt);
    queued.deferred_warmup_timer_.Fire();
    assert(queued.warmups == 1);
  }
  for (bool* flag : {&browser, &connected, &BrowserMainRunner::exited,
                     &base::FeatureList::overridden, &base::kStatefulMemoryPressure.enabled,
                     &kSpareRPHKeepOneAliveOnMemoryPressure.enabled}) {
    Pool preserved{};
    preserved.DeferredWarmupSpare(&context, 2, std::nullopt);
    *flag = !*flag;
    preserved.OnPhoneCriticalMemory();
    *flag = !*flag;
    assert(preserved.deferred_warmup_timer_.IsRunning() && preserved.delay_timer_);
    preserved.deferred_warmup_timer_.Fire();
    assert(preserved.warmups == 1);
  }
  RenderProcessHost spare, taken;
  Pool pool{&taken, &spare};
  pool.ReleaseSpare(&taken, Result::kUsed);
  taken.idle = false;  // Already assigned. Never visit it on pressure.
  for (int limit : {100, 50, 1}) {
    pool.limit = {limit};
    pool.OnReleaseMemory();
    assert(pool.spare_rphs_.size() == 1 && !spare.destroyed);
  }
  pool.limit = {0};
  pool.OnReleaseMemory();
  assert(!spare.destroyed);
  ui->Drain();
  assert(pool.spare_rphs_.empty() && spare.destroyed == 1 && !taken.destroyed);
  assert(pool.no_spare_renderer_reason_ == NoSpareRendererReason::kMemoryPressure);
  assert(!pool.spare_renderer_maybe_take_timer_);
  // An explicit app warning can arrive while the global sample is healthy.
  // A second source may repeat it, but must not destroy a host twice or
  // change the coordinator's limit.
  RenderProcessHost spare_at_notice;
  Pool notice{&spare_at_notice};
  notice.limit = {100};
  notice.DeferredWarmupSpare(&context, 2, std::nullopt);
  notice.delay_timer_.reset();
  notice.OnPhoneCriticalMemory();
  notice.deferred_warmup_timer_.Fire();
  assert(!notice.warmups);
  assert(!spare_at_notice.destroyed);
  ui->Drain();
  assert(notice.limit.value == 100 && notice.spare_rphs_.empty());
  notice.OnPhoneCriticalMemory();
  // An isolated UIAbility warning must not veto a new, healthy navigation.
  notice.DeferredWarmupSpare(&context, 2, std::nullopt);
  notice.deferred_warmup_timer_.Fire();
  assert(notice.warmups == 1 && notice.admitted);
  notice.limit = {0};
  notice.OnReleaseMemory();
  assert(spare_at_notice.destroyed == 1 && notice.extra == 0);
  // A launched process is distinct from a pending timer. Leave it eligible
  // for adoption, and never reclaim it after it leaves the spare pool.
  RenderProcessHost starting;
  starting.ready = false;
  Pool launching{&starting};
  launching.DeferredWarmupSpare(&context, 2, std::nullopt);
  launching.OnPhoneCriticalMemory();
  assert(!launching.deferred_warmup_timer_.IsRunning());
  assert(!launching.deferred_destroy_timer_.stops && !starting.destroyed);
  launching.ReleaseSpare(&starting, Result::kUsed);
  starting.ready = true;
  launching.OnReleaseMemory();
  ui->Drain();
  assert(!starting.destroyed);
  RenderProcessHost next;
  for (int limit : {0, 0, 50, 100}) {
    pool.limit = {limit};
    pool.OnUpdateMemoryLimit();
    pool.OnReleaseMemory();
    assert(pool.extra == 0 && pool.deferred_destroy_timer_.stops == 1);
    assert(bool(pool.CheckWarmup(&next)) == (limit == 100));
    // A later navigation can queue a new timer even under sustained pressure.
    // The timer must run and hit the same gate as an immediate warm-up.
    const int before = pool.warmups;
    pool.DeferredWarmupSpare(&context, 2, std::nullopt);
    pool.deferred_warmup_timer_.Fire();
    assert(pool.warmups == before + 1 && pool.admitted == (limit == 100));
  }

  // Evaluate the limit at dispatch, including changes while already queued.
  for (bool recovering : {false, true}) {
    Pool delayed{};
    delayed.limit = {recovering ? 50 : 100};
    delayed.DeferredWarmupSpare(&context, 2, std::nullopt);
    delayed.limit = {recovering ? 100 : 50};
    delayed.OnUpdateMemoryLimit();
    delayed.deferred_warmup_timer_.Fire();
    assert(delayed.warmups == 1 && delayed.admitted == recovering);
  }

  RenderProcessHost a, b;
  Pool mixed{&a, &b};
  // One dead, visible, attached or shutdown host vetoes the entire pool.
  // A detached server, explicit disable and stateful experiment also opt out.
  for (bool* flag : {&browser, &connected, &a.initialized, &a.deleting,
                     &b.idle, &b.visible, &a.shutdown, &base::FeatureList::installed,
                     &BrowserMainRunner::exited, &base::FeatureList::overridden,
                     &base::kStatefulMemoryPressure.enabled}) {
    *flag = !*flag;
    mixed.OnReleaseMemory();
    mixed.OnPhoneCriticalMemory();
    ui->Drain();
    assert(mixed.spare_rphs_.size() == 2 && !a.destroyed && !b.destroyed);
    *flag = !*flag;
  }
  kSpareRPHKeepOneAliveOnMemoryPressure.enabled = true;
  mixed.OnReleaseMemory();
  ui->Drain();
  assert(mixed.spare_rphs_.size() == 1 && !a.destroyed && b.destroyed == 1);

  // A single warning before the IPC channel is up must survive, including
  // when the target would normally grow the pool on readiness.
  for (bool keep : {false, true}) {
    kSpareRPHKeepOneAliveOnMemoryPressure.enabled = keep;
    for (bool global : {false, true}) {
      RenderProcessHost first, tail;
      tail.ready = false;
      Pool pending{&first, &tail};
      pending.target = 3;
      pending.limit = {global ? 0 : 100};
      if (global) {
        pending.OnReleaseMemory();
      } else {
        pending.OnPhoneCriticalMemory();
      }
      assert(ui->posted.empty() && !first.destroyed && !tail.destroyed);
      tail.ready = true;
      pending.RenderProcessReady(&tail);
      assert(!first.destroyed && !tail.destroyed && !pending.extra);
      assert(ui->posted.size() == 1);
      pending.OnPhoneCriticalMemory();
      assert(ui->posted.size() == 1);
      ui->Drain();
      assert(first.destroyed == !keep && tail.destroyed == 1);
      assert(pending.spare_rphs_.size() == size_t(keep) && !pending.extra);
      assert(!pending.phone_pressure_weak_factory_.HasWeakPtrs());
    }
  }
  RenderProcessHost primary;
  Pool singleton{&primary};
  singleton.OnPhoneCriticalMemory();
  ui->Drain();
  assert(!primary.destroyed && singleton.spare_rphs_.size() == 1);
  kSpareRPHKeepOneAliveOnMemoryPressure.enabled = false;

  // No second warning is needed. A new navigation can still adopt the
  // ready host in the gap between observer notification and UI dispatch.
  for (bool take : {false, true}) {
    RenderProcessHost handoff;
    handoff.ready = false;
    Pool one{&handoff};
    one.OnPhoneCriticalMemory();
    handoff.ready = true;
    one.RenderProcessReady(&handoff);
    assert(ui->posted.size() == 1 && !handoff.destroyed);
    if (take) one.ReleaseSpare(&handoff, Result::kUsed);
    ui->Drain();
    assert(handoff.destroyed == !take);
  }

  // A critical warning first delivered *inside* another observer must not
  // destroy the renderer while its observer list is being traversed.
  RenderProcessHost observed;
  Pool reentrant{&observed};
  reentrant.observer_list_.push_back({[&](auto* host) {
    reentrant.OnPhoneCriticalMemory();
    reentrant.OnPhoneCriticalMemory();
    assert(!host->destroyed);
  }});
  reentrant.RenderProcessReady(&observed);
  assert(!observed.destroyed && ui->posted.size() == 1);
  ui->Drain();
  assert(observed.destroyed == 1);

  // Both before readiness and during the non-nestable task boundary,
  // navigation or a new warm-up takes precedence, even for the same host.
  for (bool queued : {false, true}) {
    for (int change = 0; change < 4; ++change) {
      RenderProcessHost old, fresh;
      old.ready = queued;
      Pool race{&old};
      race.OnPhoneCriticalMemory();
      assert(ui->posted.size() == size_t(queued));
      if (change == 0) {
        race.ReleaseSpare(&old, Result::kUsed);
        race.spare_rphs_.push_back(&fresh);
      } else if (change == 1) {
        race.DeferredWarmupSpare(&context, 2, std::nullopt);
      } else if (change == 2) {
        race.WarmupSpare(&context, std::nullopt);
      } else {
        // Independent identity guard even for an unforeseen pool mutation.
        race.spare_rphs_[0] = &fresh;
      }
      if (!queued && change != 0) {
        old.ready = true;
        race.RenderProcessReady(race.spare_rphs_.front());
      }
      ui->Drain();
      race.deferred_warmup_timer_.Fire();
      assert(!old.destroyed && !fresh.destroyed);
      assert(race.warmups == (change == 1 || change == 2));
      assert(!race.phone_pressure_weak_factory_.HasWeakPtrs());
    }
  }
  // Recheck all guard conditions after an in-flight launch completes.
  RenderProcessHost late;
  for (bool* flag : {&browser, &connected, &BrowserMainRunner::exited, &late.idle,
                     &late.visible, &late.shutdown, &late.deleting, &late.ready,
                     &late.initialized, &base::FeatureList::installed,
                     &base::FeatureList::overridden, &base::kStatefulMemoryPressure.enabled,
                     &kSpareRPHKeepOneAliveOnMemoryPressure.enabled}) {
    late.ready = false;
    Pool veto{&late};
    veto.OnPhoneCriticalMemory();
    late.ready = true;
    veto.RenderProcessReady(&late);
    assert(ui->posted.size() == 1);
    *flag = !*flag;
    ui->Drain();
    *flag = !*flag;
    assert(!late.destroyed && veto.spare_rphs_.size() == 1);
    assert(!veto.phone_pressure_weak_factory_.HasWeakPtrs());
  }
  // Cleanup / trim and replacement must revoke callbacks, without letting
  // the stale task consume or cancel a newer warning.
  RenderProcessHost previous, replacement, extra;
  Pool epochs{&previous};
  epochs.OnPhoneCriticalMemory();
  epochs.CleanupSpares(Result::kTimeout);
  epochs.spare_rphs_ = {&replacement, &extra};
  epochs.OnPhoneCriticalMemory();
  epochs.TrimSpares(1, Result::kTimeout);
  epochs.OnPhoneCriticalMemory();
  assert(previous.destroyed == 1 && extra.destroyed == 1 && ui->posted.size() == 3);
  ui->RunOne();
  ui->RunOne();
  assert(!replacement.destroyed);
  ui->RunOne();
  assert(replacement.destroyed == 1);

  // Destroying a manager or declining a UI task leaves no live work.
  RenderProcessHost last;
  {
    Pool gone{&last};
    gone.OnPhoneCriticalMemory();
  }
  ui->Drain();
  Pool rejected{&last};
  ui->reject = true;
  rejected.OnPhoneCriticalMemory();
  ui->reject = false;
  assert(!last.destroyed && !rejected.phone_pressure_weak_factory_.HasWeakPtrs());
  rejected.OnPhoneCriticalMemory();
  ui->Drain();
  assert(last.destroyed == 1);

  // Explicit upstream enable keeps its own moderate threshold and overrides.
  kSpareRPHKeepOneAliveOnMemoryPressure.enabled = false;
  kKillSpareRenderOnMemoryPressure.enabled = true;
  base::FeatureList::overridden = true;
  mixed.limit = {50};
  kSpareRPHUseCriticalMemoryPressure.enabled = true;
  mixed.OnReleaseMemory();
  assert(!a.destroyed);
  kSpareRPHUseCriticalMemoryPressure.enabled = false;
  mixed.OnReleaseMemory();
  assert(mixed.spare_rphs_.empty() && a.destroyed == 1);
  assert(ui->posted.empty());

  // Stateful upstream behavior stays synchronous, with its own target.
  base::kStatefulMemoryPressure.enabled = true;
  RenderProcessHost kept, excess;
  Pool stateful{&kept, &excess};
  stateful.OnPhoneCriticalMemory();
  stateful.OnReleaseMemory();
  assert(ui->posted.empty() && !kept.destroyed && excess.destroyed == 1);
}
"""


if __name__ == '__main__':
    main()
