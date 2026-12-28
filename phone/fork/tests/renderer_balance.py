#!/usr/bin/env python3
"""Check candidate filtering and random ties in the optional phone trial."""
from pathlib import Path
import subprocess
import tempfile


FORK = Path(__file__).resolve().parents[1]
FILE = Path('content/browser/renderer_host/render_process_host_impl.cc')


def main():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        path = root / FILE
        path.parent.mkdir(parents=True)
        path.write_bytes((FORK.parents[1] / 'src' / FILE).read_bytes())
        for patch in ('renderer.patch', 'diagnostics/renderer-balance.patch'):
            text = (FORK / patch).read_text()
            marker = f'--- a/{FILE}\n'
            assert text.count(marker) == 1
            piece = marker + text.split(marker)[1].split('\n--- a/')[0].rstrip('\n') + '\n'
            subprocess.run(['patch', '-s', '-p1', '--batch', '--fuzz=0'], input=piece,
                           cwd=root, check=True, text=True)
        src = path.read_text()
        assert 'kPhoneForkBalanceRendererFrames, base::FEATURE_DISABLED_BY_DEFAULT' in src
        assert src.count('PickSuitableExistingHost(') == 3
        start = src.index('RenderProcessHost* PickSuitableExistingHost(')
        helper = src[start:src.index('\n}  // namespace', start)]
        scope = src[src.index('    const bool ordinary_page ='):]
        scope = scope[:scope.index('    render_process_host = PickSuitableExistingHost')]
        test = r"""
#include <algorithm>
#include <cassert>
#include <iostream>
#include <optional>
#include <vector>
#define TRACE_EVENT(...) do {} while (0)
#define MAYBEVLOG(...) if (false) std::cerr
bool kPhoneForkBalanceRendererFrames = false;
namespace base {
struct FeatureList { static bool IsEnabled(bool v) { return v; } };
int candidates = 0;
template<class T> T RandomChoice(const std::vector<T>& pool) {
  assert(!pool.empty());
  candidates = pool.size();
  return pool.back();
}
void UmaHistogramCounts100(const char*, int count) { assert(count > 1); }
void UmaHistogramExactLinear(const char*, int value, int cap) {
  assert(value >= 0 && value < cap);
}
}
struct SiteInstanceImpl {
  bool worker = false;
  bool is_for_service_worker() const { return worker; }
};
struct RenderProcessHost {
  int frames;
  bool spare = false, allowed = true, alive = true;
  static inline std::vector<RenderProcessHost*> pool;
  bool IsSpare() const { return spare; }
  bool IsInitializedAndNotDead() const { return alive; }
  int GetRenderFrameHostCount() const {
    assert(!spare && allowed);
    return frames;
  }
  struct Iterator {
    size_t i = 0;
    bool IsAtEnd() { return i == pool.size(); }
    void Advance() { ++i; }
    RenderProcessHost* GetCurrentValue() { return pool[i]; }
  };
  static Iterator AllHostsIterator() { return {}; }
};
struct RenderProcessHostImpl : public RenderProcessHost {
  static int GetCount() { return pool.size(); }
  static bool MayReuseAndIsSuitable(RenderProcessHost* h, SiteInstanceImpl*) {
    assert(!h->spare);
    return h->allowed;
  }
};
namespace ohos::phone_fork {
bool running = true;
bool IsPhoneForkBrowser() { return running; }
}
struct Context {
  bool otr = false;
  bool IsOffTheRecord() const { return otr; }
};
struct Info {
  bool guest = false, pdf = false, empty = false, http = true;
  bool IsGuest() const { return guest; }
  bool is_pdf() const { return pdf; }
  bool is_empty() const { return empty; }
  Info site_url() const { return *this; }
  bool SchemeIsHTTPOrHTTPS() const { return http; }
};
enum class ProcessAllocationSource { kNavigationRequest, kRFHInitRoot, kSharedWorker };
struct Nav { bool is_outermost_main_frame = true, requires_new_process_for_coop = false; };
struct Allocation {
  ProcessAllocationSource source = ProcessAllocationSource::kNavigationRequest;
  std::optional<Nav> navigation_context = Nav{};
};
bool Measure(SiteInstanceImpl* site_instance, Context* browser_context,
             Info site_info, Allocation allocation_context) {
""" + scope + r"""
  return ordinary_page;
}
""" + helper + r"""
int main() {
  SiteInstanceImpl site;
  Context context;
  Info info;
  Allocation allocation;
  auto eligible = [&] { return Measure(&site, &context, info, allocation); };
  assert(eligible());
  for (bool* flag : {&site.worker, &context.otr, &info.guest, &info.pdf,
                     &allocation.navigation_context->requires_new_process_for_coop}) {
    *flag = true;
    assert(!eligible());
    *flag = false;
  }
  for (bool* flag : {&ohos::phone_fork::running, &info.http,
                     &allocation.navigation_context->is_outermost_main_frame}) {
    *flag = false;
    assert(!eligible());
    *flag = true;
  }
  allocation.navigation_context.reset();
  assert(!eligible());
  allocation.source = ProcessAllocationSource::kSharedWorker;
  assert(!eligible());
  allocation.source = ProcessAllocationSource::kRFHInitRoot;
  assert(eligible());
  RenderProcessHost spare{0,true}, wrong{0,false,false}, one{1}, tie{1}, busy{51};
  auto& pool = RenderProcessHost::pool;
  auto pick = [&] { return PickSuitableExistingHost(&site, true); };
  pool = {&spare,&wrong};
  assert(!pick());
  pool.push_back(&one);
  assert(pick() == &one);
  pool.insert(pool.end(), {&tie,&busy});
  assert(pick() == &busy && base::candidates == 3);
  kPhoneForkBalanceRendererFrames = true;
  assert(pick() == &tie && base::candidates == 2);
  assert(PickSuitableExistingHost(&site, false) == &busy && base::candidates == 3);
  tie.alive = false;
  assert(pick() == &busy && base::candidates == 3);
}
"""
        subprocess.run(['c++', '-std=c++20', '-Wall', '-Werror', '-x', 'c++', '-',
                        '-o', 'check'], input=test, text=True, cwd=root, check=True)
        subprocess.run(['./check'], cwd=root, check=True)


if __name__ == '__main__':
    main()
