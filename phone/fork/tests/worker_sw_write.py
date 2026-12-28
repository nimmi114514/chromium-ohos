#!/usr/bin/env python3
"""Exercise the phone fork's SW-controlled worker write lifetimes offline."""

from pathlib import Path
import subprocess
import tempfile

from worker_requests import PRELUDE


def main():
    fork = Path(__file__).resolve().parents[1]
    patch = (fork / 'discard.patch').read_text()

    def section(path):
        return patch.split('+++ b/' + path + '\n', 1)[1].split('\n--- ', 1)[0]

    def added(text):
        return '\n'.join(line[1:] for line in text.splitlines() if line.startswith('+'))

    browser = section('content/browser/browser_interface_binders.cc')
    register = 'PhoneWorkerWrites::Register(host, map);'
    assert patch.count(register) == 2
    for host in ('Dedicated', 'Shared'):
        hunk = browser.split('void Populate' + host + 'WorkerBinders(', 1)[1].split('\n@@', 1)[0]
        assert 'if (::ohos::phone_fork::IsPhoneForkBrowser()) {\n    ' + register in added(hunk)
    binder = added(browser)
    binder = binder[binder.index('class PhoneWorkerWrites {'):].split('\n};', 1)[0] + '\n};'
    registry = added(section('services/network/public/cpp/phone_worker_requests.cc'))
    registry = registry[registry.index('namespace network {'):]
    blink = section('third_party/blink/renderer/core/loader/loader_factory_for_worker.cc')
    assert blink.index('if (ShouldTrackPhoneWorkerWrite') < blink.index(
        'return web_context_->GetURLLoaderFactory()->CreateURLLoader(')
    loader = added(blink)
    throttle = loader[loader.index('class PhoneWorkerWriteThrottle final'):].split(
        '\n}  // namespace', 1)[0]
    attach = loader[loader.index('  if (ShouldTrackPhoneWorkerWrite'):].split('\n#endif', 1)[0]
    http = (fork.parents[1] / 'src/net/http/http_util.cc').read_text()
    safe = http[http.index('bool HttpUtil::IsMethodSafe('):].split('\n}', 1)[0] + '\n}'
    test = (FAKES.replace('// SAFE', safe).replace('// BINDER', binder)
            .replace('// THROTTLE', throttle).replace('// ATTACH', attach))
    with tempfile.TemporaryDirectory() as directory:
        binary = Path(directory) / 'worker_sw_write'
        subprocess.run(['c++', '-std=c++20', '-Wall', '-Werror', '-pthread',
                        '-x', 'c++', '-', '-o', binary], input=PRELUDE + registry + test + CASES,
                       cwd=directory, text=True, check=True)
        subprocess.run([binary], cwd=directory, timeout=10, check=True)


# Model the two ways the pipe can close. Dropping the remote destroys its
# context, and dropping the broker also releases any still-live contexts.
FAKES = r"""
#include <optional>
#include <string_view>
namespace net {
struct HttpUtil { static bool IsMethodSafe(std::string_view); };
// SAFE
}
namespace ohos::phone_fork {
bool child = true;
bool IsOhosForkChild() { return child; }
}
namespace network {
struct ResourceRequest {
  struct Url { bool http = true; bool SchemeIsHTTPOrHTTPS() const { return http; } } url;
  bool skip_service_worker = false;
  std::string_view method = "POST";
};
}
namespace base {
auto Unretained(auto* ptr) { return ptr; }
template<class T> auto BindRepeating(auto fn, std::unique_ptr<T> p, auto* host) {
  return [fn, impl = std::shared_ptr<T>(std::move(p)), host](auto receiver) {
    std::invoke(fn, impl.get(), host, std::move(receiver));
  };
}
}
namespace mojo {
struct Channel { std::optional<base::ScopedClosureRunner> activity; };
template<class> using PendingReceiver = std::shared_ptr<Channel>;
template<class F> struct PendingRemote {
  auto InitWithNewPipeAndPassReceiver() { return pipe; }
  PendingReceiver<F> pipe = std::make_shared<Channel>();
};
template<class F, class C> struct ReceiverSet {
  std::vector<std::weak_ptr<Channel>> channels;
  void Add(std::nullptr_t, PendingReceiver<F> pipe, C ctx) {
    channels.emplace_back(pipe);
    pipe->activity.emplace(std::move(ctx));
  }
  ~ReceiverSet() {
    for (auto& ch : channels)
      if (auto held = ch.lock()) held->activity.reset();
  }
};
struct BinderMap {
  std::function<void(std::shared_ptr<Channel>)> fn;
  template<class T> void Add(auto cb) { fn = std::move(cb); }
  bool is_bound() const { return bool(fn); }
  void GetInterface(auto pipe) const { assert(fn); fn(std::move(pipe)); }
};
}
namespace blink {
namespace mojom {
enum class ControllerServiceWorkerMode { kControlled, kNoController, kNoFetchEventHandler };
struct ObservedFeature {};
namespace blink { using ObservedFeature = ::blink::mojom::ObservedFeature; }
}
using BrowserInterfaceBrokerProxy = mojo::BinderMap;
struct WorkerOrWorkletGlobalScope {
  int scope;
  const mojo::BinderMap& broker;
  bool IsDedicatedWorkerGlobalScope() const { return scope == 0; }
  bool IsSharedWorkerGlobalScope() const { return scope == 1; }
  const auto& GetBrowserInterfaceBroker() const { assert(scope < 2); return broker; }
};
using WorkerGlobalScope = WorkerOrWorkletGlobalScope;
template<class T> const T& To(const T& scope) { return scope; }
struct WebWorkerFetchContext {
  mojom::ControllerServiceWorkerMode mode;
  auto GetControllerServiceWorkerMode() const { return mode; }
};
struct URLLoaderThrottle {
  virtual ~URLLoaderThrottle() = default;
  virtual void DetachFromCurrentSequence() = 0;
};
// THROTTLE
auto Load(const WorkerGlobalScope& scope, const WebWorkerFetchContext& context,
          const network::ResourceRequest& network_request) {
  auto* global_scope_ = &scope;
  auto* web_context_ = &context;
  std::vector<std::unique_ptr<URLLoaderThrottle>> throttles;
// ATTACH
  return throttles;
}
}
// BINDER
"""


CASES = r"""
struct Host {
  unsigned id = 0;
  auto network_restrictions_id() const { assert(id); return id; }
};
int main() {
  using namespace network;
  using Mode = blink::mojom::ControllerServiceWorkerMode;
  Host a, b;
  mojo::BinderMap dedicated, shared, unbound;
  PhoneWorkerWrites::Register(&a, &dedicated);
  PhoneWorkerWrites::Register(&b, &shared);
  // Both hosts construct their broker before the factory ID exists.
  a.id = 11;
  b.id = 12;
  RegisterPhoneWorker(11, 101);
  RegisterPhoneWorker(12, 102);
  auto busy = [] { return GetBusyPhoneWorkerTokens(30); };
  for (int scope : {0, 1, 2, 3})
    for (auto mode : {Mode::kControlled, Mode::kNoController, Mode::kNoFetchEventHandler})
      for (bool fork : {false, true})
        for (bool bound : {false, true})
          for (bool skip : {false, true})
            for (bool http : {false, true})
              for (std::string_view method : {"GET", "HEAD", "TRACE", "OPTIONS",
                                              "POST", "PUT", "PATCH", "DELETE"}) {
                ohos::phone_fork::child = fork;
                const auto& broker = !bound ? unbound : (scope == 0 ? dedicated : shared);
                auto load = blink::Load({scope, broker}, {mode}, {{http}, skip, method});
                const bool write = method == "POST" || method == "PUT" ||
                                   method == "PATCH" || method == "DELETE";
                const bool expect = scope < 2 && mode == Mode::kControlled && fork &&
                                    bound && !skip && http && write;
                assert(load.size() == size_t(expect));
                assert(busy().size() == size_t(expect));
                if (expect) assert(busy().contains(scope == 0 ? 101 : 102));
                load.clear();
                base::TimeTicks::now += 30;
                assert(busy().empty());
              }
  // A fallback network loader and a second SW request can complete first.
  auto held = blink::Load({0, dedicated}, {Mode::kControlled}, {});
  held.at(0)->DetachFromCurrentSequence();
  {
    auto second = blink::Load({0, dedicated}, {Mode::kControlled}, {});
    auto fallback = TrackPhoneWorkerWrite(11);
    assert(fallback && second.size() == 1);
  }
  base::TimeTicks::now += 120;
  assert(busy().size() == 1 && busy().contains(101));
  held.clear();
  base::TimeTicks::now += 29;
  assert(busy().contains(101));
  ++base::TimeTicks::now;
  assert(busy().empty());

  auto pending = blink::Load({1, shared}, {Mode::kControlled}, {});
  assert(busy().size() == 1 && busy().contains(102));
  shared.fn = {};
  base::TimeTicks::now += 30;
  assert(busy().empty());
  auto detached = blink::Load({0, dedicated}, {Mode::kControlled}, {});
  UnregisterPhoneWorker(11);
  dedicated.fn = {};
  assert(busy().empty());
  UnregisterPhoneWorker(12);
}
"""


if __name__ == '__main__':
    main()
