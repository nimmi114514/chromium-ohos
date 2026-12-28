#!/usr/bin/env python3
"""Exercise Chromium 158's external-request and Blink idle paths without a device."""
from pathlib import Path
import shutil
import subprocess
import tempfile


FORK = Path(__file__).resolve().parents[1]
SRC = FORK.parents[1] / 'src'
VERSION = Path('content/browser/service_worker/service_worker_version.cc')
BLINK = SRC / 'third_party/blink/renderer/modules/service_worker'


def method(text, signature):
    start = text.index(signature)
    return text[start:text.index('\n}', start) + 2] + '\n'


def extract(text, diagnostics):
    queue = (BLINK / 'service_worker_event_queue.cc').read_text()
    scope = (BLINK / 'service_worker_global_scope.cc').read_text()
    bodies = ''
    for source, cls, names in [
        (queue, 'ServiceWorkerEventQueue', [
            'void EndEvent', 'void ResetIdleTimeout', 'void CheckEventQueue',
            'bool HasInflightEvent']),
        (scope, 'ServiceWorkerGlobalScope', ['void AddKeepAlive', 'void ClearKeepAlive']),
        (text, 'ServiceWorkerVersion', [
            'bool HasWorkInBrowser', 'bool HasNoWork', 'bool OnRequestTermination',
            'ServiceWorkerExternalRequestResult StartExternalRequest',
            'ServiceWorkerExternalRequestResult FinishExternalRequest',
            'void CleanUpExternalRequest']),
    ]:
        for signature in names:
            result, name = signature.split()
            bodies += method(source, f'{result} {cls}::{name}(').replace(cls + '::', '', 1)
    # Keep the actual success, timeout and start sampling decisions. The small
    # harness supplies the request map, transport and a manually fired clock.
    finish = method(text, 'bool ServiceWorkerVersion::FinishRequestWithFetchCount(')
    assert 'ClearKeepAlive' not in method(text, 'void ServiceWorkerVersion::OnNoWorkInBrowser(')
    timeout = text[text.index('  // For the timeouts below,'):text.index('  // Check ping status.')]
    started = method(text, 'void ServiceWorkerVersion::OnStarted(')
    start = started.index('  if (IsPhoneForkExtensionWorker') if diagnostics else None
    sample = started[start:started.index('  // TODO(falken)')] if diagnostics else ''
    feature = next(line for line in text.splitlines()
                   if line.startswith('BASE_FEATURE(kPhoneForkRecheckWorkerIdle,'))
    return (STUBS.replace('/*scope*/', method(text, 'bool IsPhoneForkExtensionWorker('))
            .replace('/*feature*/', feature)
            .replace('/*diagnostics*/', str(diagnostics).lower())
            .replace('/*bodies*/', bodies)
            .replace('/*finish*/', finish[finish.index('  inflight_requests_.Remove'):])
            .replace('/*timeout*/', timeout)
            .replace('/*sample*/', sample))


STUBS = r"""
#include <cassert>
#include <cstdint>
#include <functional>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <vector>
#define DCHECK(x) assert(x)
#define DCHECK_EQ(x,y) assert((x)==(y))
#define DCHECK_LE(x,y) assert((x)<=(y))
#define FROM_HERE 0
namespace blink {
enum class EmbeddedWorkerStatus { kStarting, kRunning, kStopping, kStopped };
enum class ServiceWorkerStatusCode { kOk, kErrorTimeout };
using ServiceWorkerToken = int;
namespace mojom { constexpr int kServiceWorkerDefaultIdleDelayInSeconds = 30; }
}
namespace ohos::phone_fork {
bool enabled = true;
bool IsPhoneForkBrowser() { return enabled; }
}
struct GURL {
  bool extension = true;
  bool SchemeIs(std::string scheme) const { return extension && scheme=="chrome-extension"; }
};
/*scope*/
constexpr bool kDiagnostics = /*diagnostics*/;
#define BASE_FEATURE(name, initial) bool name = initial
namespace base { constexpr bool FEATURE_ENABLED_BY_DEFAULT = true; }
/*feature*/
namespace base {
using Uuid = int;
using TimeTicks = int;
struct TimeDelta { static TimeDelta Max() { return {}; } };
int Seconds(int value) { return value; }
struct FeatureList { static bool IsEnabled(bool value) { return value; } };
std::map<std::string,std::vector<int>> samples;
void UmaHistogramBoolean(std::string key, bool value) { samples[key].push_back(value); }
void UmaHistogramExactLinear(std::string key, int value, int max) {
  assert(value >= 0 && value < max); samples[key].push_back(value);
}
template<class T> using WeakPtr = T*;
auto BindOnce(auto fn, auto... args) { return std::bind_front(fn,args...); }
struct SingleThreadTaskRunner {
  static SingleThreadTaskRunner* GetCurrentDefault() {
    static SingleThreadTaskRunner runner; return &runner;
  }
  std::function<void()> pending;
  void PostDelayedTask(int, auto fn, int delay) { assert(delay==45); pending=fn; }
};
}
enum class ServiceWorkerExternalRequestResult { kOk, kBadRequestId, kWorkerNotRunning };
enum class ServiceWorkerExternalRequestTimeoutType { kDefault, kDoesNotTimeout };
struct ServiceWorkerMetrics { enum class EventType { INSTALL, ACTIVATE, EXTERNAL_REQUEST, SYNC }; };
using Event = ServiceWorkerMetrics::EventType;
using State = blink::EmbeddedWorkerStatus;
using Result = ServiceWorkerExternalRequestResult;
using Timeout = ServiceWorkerExternalRequestTimeoutType;
struct ServiceWorkerVersion {
  // The test substitutes direct calls for Mojo. EndEvent and browser ACK
  // delivery are deliberately separate operations.
  ServiceWorkerVersion* event_queue_ = this;
  ServiceWorkerVersion* embedded_worker_ = this;
  struct Factory {
    ServiceWorkerVersion* self;
    auto* GetWeakPtr() { return self; }
  } weak_factory_{this};
  std::optional<int> start_worker_token_{1};
  ServiceWorkerVersion* endpoint() { return this; }
  State state = State::kRunning;
  State running_status() const { return state; }
  bool attached = false, needs_to_be_terminated_asap_ = false;
  bool devtools_attached() const { return attached; }
  void Stop() { state=State::kStopping; }
  void SetIdleDelay(int value) { assert(value==30); }
  GURL url;
  GURL script_url() const { return url; }
  bool IsContextThread() { return true; }
  bool processing_events_ = false, did_idle_timeout_ = false;
  int last_no_inflight_event_time_ = 0;
  size_t num_of_stay_awake_tokens_ = 0;
  std::set<int> all_events_, queued_online_events_;
  bool HasEvent(int id) { return all_events_.contains(id); }
  struct Timer {
    int resets=0; bool active=false;
    void Cancel() { ++resets; active=false; }
  } idle_callback_handle_;
  void OnNoInflightEvent() { idle_callback_handle_.active=true; }
  bool scheduled() { return idle_callback_handle_.active; }
  bool worker_is_idle_on_renderer_=false;
  uint64_t latest_external_keepalive_sequence_number_=0, observed_keepalive_sequence_number_=0;
  std::map<int,int> external_request_uuid_to_request_id_;
  std::map<int,Timeout> pending_external_requests_;
  std::vector<int> start_callbacks_, warm_up_callbacks_;
  struct Ids : std::set<int> {
    bool IsEmpty() const { return empty(); }
    void Remove(int id) { erase(id); }
  } inflight_requests_;
  struct Info { int id; Event event_type; };
  std::vector<Info> request_timeouts_;
  base::TimeDelta kRequestTimeout;
  int next_id = 0;
  static constexpr int CONTINUE_ON_TIMEOUT=1;
  int begin(Event type) {
    worker_is_idle_on_renderer_=false;
    const int id = ++next_id;
    inflight_requests_.insert(id);
    request_timeouts_.push_back({id,type});
    return id;
  }
  int StartRequestWithCustomTimeout(Event type, auto, base::TimeDelta, int behavior) {
    assert(behavior==CONTINUE_ON_TIMEOUT); return begin(type);
  }
  void OnNoWorkInBrowser() { assert(!HasWorkInBrowser()); }
  bool FinishRequest(int request_id, bool) {
    if (!inflight_requests_.contains(request_id)) return false;
    std::erase_if(request_timeouts_,[&](auto info){return info.id==request_id;});
    /*finish*/
  void expire(int uuid) {
    const int id=external_request_uuid_to_request_id_.at(uuid);
    inflight_requests_.Remove(id);
    std::erase_if(request_timeouts_,[&](auto info){return info.id==id;});
    CleanUpExternalRequest(uuid,blink::ServiceWorkerStatusCode::kErrorTimeout);
    bool has_continue_on_timeout=true;
    /*timeout*/
  }
  void sample() { /*sample*/ }
  /*bodies*/
  void add(int id=1, Timeout timeout=Timeout::kDefault) {
    assert(StartExternalRequest(id,timeout)==Result::kOk);
  }
  void finish(int id=1) { assert(FinishExternalRequest(id)==Result::kOk); }
};
"""

CHECKS = r"""
using Worker = ServiceWorkerVersion;
bool observed(std::string key, int expected) {
  if (!kDiagnostics) return base::samples.empty();
  return base::samples.at("Memory.OhosTrial.Worker."+key).back()==expected;
}
void tick() {
  auto& task=base::SingleThreadTaskRunner::GetCurrentDefault()->pending;
  assert(bool(task)==kDiagnostics);
  if (task) { task(); task={}; }
}
void overlap(Event event, bool enabled, bool external_first) {
  base::samples.clear();
  kPhoneForkRecheckWorkerIdle=enabled;
  Worker w;
  w.sample();
  const int id=w.begin(event);
  w.all_events_.insert(id);
  w.EndEvent(id);  // Blink ended the event before the browser got its ACK.
  assert(w.scheduled());
  w.add();
  assert(!w.scheduled());
  if (external_first) {
    w.finish();
    assert(w.scheduled()==enabled && w.HasWorkInBrowser());
    assert(observed("Recheck",enabled));
    assert(observed("LastExternal",(event==Event::INSTALL ? 2 : 3)));
    assert(w.FinishRequest(id,true));
  } else {
    assert(w.FinishRequest(id,true));
    assert(!w.scheduled());
    w.finish();
    assert(observed("LastExternal",1));
    assert(!base::samples.contains("Memory.OhosTrial.Worker.Recheck"));
  }
  // In the control arm only one ordering leaves the empty worker unscheduled.
  assert(!w.HasWorkInBrowser() && w.scheduled()==(enabled || !external_first));
  if (w.scheduled()) {
    assert(w.OnRequestTermination(1) && observed("StopCheck",5));
    assert(w.state==State::kStopping);
  }
  tick();
  assert(observed("Started",1) && observed("At45s",(w.scheduled() ? 0 : 6)));
}
int main() {
  assert(kPhoneForkRecheckWorkerIdle);
  for (bool enabled : {false,true}) {
    for (Event event : {Event::INSTALL, Event::ACTIVATE}) {
      overlap(event,enabled,false);
      overlap(event,enabled,true);
    }
  }
  for (bool stay_awake : {false,true}) {
    Worker w;
    int id=w.begin(Event::ACTIVATE);
    if (stay_awake) w.num_of_stay_awake_tokens_=1;
    else w.all_events_.insert(id);
    w.add(); w.add(2,Timeout::kDoesNotTimeout); w.finish();
    assert(w.idle_callback_handle_.resets==2 && !w.scheduled());
    assert(!w.OnRequestTermination(2) && observed("StopCheck",3));
    w.finish(2);
    assert(!w.scheduled() && w.idle_callback_handle_.resets==3);
    if (stay_awake) { w.num_of_stay_awake_tokens_=0; w.CheckEventQueue(); }
    else w.EndEvent(id);
    assert(w.scheduled() && w.FinishRequest(id,true));
    w.add(3);
    assert(!w.scheduled() && !w.OnRequestTermination(2) && observed("StopCheck",1));
    w.finish(3);
    assert(!w.OnRequestTermination(2));
    assert(w.scheduled() && w.OnRequestTermination(3));
  }
  for (int condition=0; condition<10; ++condition) {
    base::samples.clear();
    Worker w;
    w.begin(condition==0 ? Event::SYNC : Event::INSTALL);
    switch (condition) {
      case 1: w.needs_to_be_terminated_asap_=true; break;
      case 2: w.attached=true; break;
      case 3: w.start_callbacks_.push_back(1); break;
      case 4: w.warm_up_callbacks_.push_back(1); break;
      case 5: w.pending_external_requests_[88]=Timeout::kDefault; break;
      case 6: w.begin(Event::SYNC); break;
      case 7: w.url.extension=false; break;
      case 8: ohos::phone_fork::enabled=false; break;
      case 9: break;
    }
    w.add();
    if (condition==9) w.state=State::kStopping;
    w.finish();
    assert(!w.scheduled() && w.idle_callback_handle_.resets==1);
    if (condition>=7) assert(base::samples.empty());
    else assert(observed("LastExternal",4));
    ohos::phone_fork::enabled=true;
  }
  for (bool fork_browser : {false,true}) {
    Worker normal;
    ohos::phone_fork::enabled=fork_browser;
    normal.url.extension=!fork_browser;
    base::samples.clear();
    normal.sample(); normal.add(); normal.finish();
    assert(normal.scheduled() && normal.OnRequestTermination(1));
    assert(!base::SingleThreadTaskRunner::GetCurrentDefault()->pending);
    assert(base::samples.empty());
  }
  Worker timeout;
  timeout.add(); timeout.add(2); timeout.expire(1);
  assert(!timeout.scheduled());
  timeout.expire(2);
  assert(timeout.scheduled() && timeout.idle_callback_handle_.resets==3);
  timeout.finish(2);  // a late ACK must not clear twice
  assert(timeout.idle_callback_handle_.resets==3);
  Worker stopping;
  stopping.add(); stopping.state=State::kStopping; stopping.expire(1);
  assert(!stopping.scheduled());
  stopping.state=State::kStopped;
  assert(stopping.FinishExternalRequest(1)==Result::kWorkerNotRunning);
  Worker pending;
  pending.state=State::kStarting; pending.add(); pending.finish();
  assert(!pending.scheduled() && pending.pending_external_requests_.empty());
  Worker bad;
  bad.add(); bad.inflight_requests_.clear();
  assert(bad.FinishExternalRequest(1)==Result::kBadRequestId && !bad.scheduled());
  Worker restart;
  restart.sample(); restart.start_worker_token_=2;
  tick();
  assert(observed("At45s",0));
  restart.attached=true;
  assert(!restart.OnRequestTermination(0) && observed("StopCheck",2));
  Worker delayed;
  delayed.begin(Event::ACTIVATE); delayed.add(); delayed.finish();
  // A browser ACK delayed even beyond the idle timeout still vetoes stop.
  assert(delayed.scheduled() && !delayed.OnRequestTermination(1));
  assert(observed("StopCheck",4) && delayed.state==State::kRunning);
  for (int reason=1; reason<=6; ++reason) {
    Worker w;
    w.sample();
    switch (reason) {
      case 1: w.attached=true; break;
      case 2: w.add(); break;
      case 3: w.pending_external_requests_[3]=Timeout::kDefault; break;
      case 4: w.begin(Event::INSTALL); break;
      case 5: w.worker_is_idle_on_renderer_=true; break;
      case 6: break;
    }
    tick();
    assert(observed("At45s",reason));
  }
}
"""


def main():
    overlay = (FORK / 'renderer.patch').read_text()
    section = overlay[overlay.index('--- a/' + str(VERSION)):]
    normal = section.split('\n--- a/', 1)[0].rstrip('\n') + '\n'
    diagnostic = (FORK / 'diagnostics/worker-idle.patch').read_text()
    assert 'Memory.OhosTrial' not in normal and 'PostDelayedTask' not in normal
    assert not any(line.startswith('-') for line in diagnostic.splitlines()[2:])
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        target = tmp / VERSION
        target.parent.mkdir(parents=True)
        shutil.copyfile(SRC / VERSION, target)
        for diagnostics, patch in [(False, normal), (True, diagnostic)]:
            subprocess.run(['patch', '--quiet', '--batch', '--fuzz=0', '-p1'],
                           cwd=tmp, input=patch, text=True, check=True)
            binary = tmp / 'worker_idle'
            program = extract(target.read_text(), diagnostics) + CHECKS
            subprocess.run(['c++', '-std=c++20', '-Wall', '-Wextra', '-Werror', '-x',
                            'c++', '-', '-o', binary], input=program, text=True, check=True)
            subprocess.run([binary], timeout=5, check=True, cwd=tmp)


if __name__ == '__main__':
    main()
