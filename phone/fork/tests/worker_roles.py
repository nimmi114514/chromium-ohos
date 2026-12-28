#!/usr/bin/env python3
"""Exercise the actual phone host sampler with synthetic worker lifetimes."""
from pathlib import Path
import re
import subprocess
import tempfile


STUBS = r"""
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <map>
#include <optional>
#include <vector>
#define DCHECK_CURRENTLY_ON(x)
#define BUILDFLAG(x) 1
#define OH_LOG_Print(a, b, c, tag, fmt, ...) std::printf(fmt "\n", __VA_ARGS__)
struct GURL {
  bool is_empty() const { return false; }
  bool SchemeIs(const char*) const { return false; }
  bool SchemeIsHTTPOrHTTPS() const { return false; }
};
struct WorkerId {
  int render_process_id = 37;
  int64_t version_id = 81;
  int thread_id = 93;
  std::optional<int> start_token = 105;
  // Chromium 158 omits start_token from WorkerId equality.
  bool operator==(const WorkerId& other) const {
    return render_process_id == other.render_process_id &&
           version_id == other.version_id && thread_id == other.thread_id;
  }
};
struct Info { int render_process_id, token; };
struct Record { WorkerId worker_id; };
namespace content {
struct RenderFrameHost {
  enum class LifecycleState { kInBackForwardCache };
  bool IsInLifecycleState(LifecycleState) { return true; }
  auto* GetParentOrOuterDocument() { return this; }
  bool IsInPrimaryMainFrame() { return false; }
  GURL GetLastCommittedURL() { return {}; }
};
struct RenderProcessHost {
  bool extension = true, off_record = false, frame = false, service = true;
  std::map<int64_t,Info> running{{81, {37,105}}};
  std::vector<WorkerId> tracked{WorkerId{}};
  std::vector<Record> records{Record{}};
  static auto AllHostsIterator();
  static unsigned GetMaxRendererProcessCount() { return 3; }
  int GetID() { return 37; }
  bool IsInitializedAndNotDead() { return true; }
  auto* GetBrowserContext() { return this; }
  bool ShutdownStarted() { return false; }
  bool IsOffTheRecord() { return off_record; }
  bool IsSpare() { return false; }
  int VisibleClientCount() { return 0; }
  int GetRenderFrameHostCount() { return frame; }
  auto* GetStoragePartition() { return this; }
  auto* GetServiceWorkerContext() { return service ? this : nullptr; }
  const auto& GetRunningServiceWorkerInfos() { return running; }
  auto* GetEnabledExtensionByProcessID(int) { return extension ? this : nullptr; }
  int id() const { return 77; }
  int location() const { return 0; }
  auto GetServiceWorkersForExtension(int) { return tracked; }
  auto GetServiceWorkerKeepaliveDataForRecords(int) { return records; }
  void ForEachRenderFrameHost(auto visit) {
    RenderFrameHost child;
    if (frame) visit(&child);
  }
};
RenderProcessHost host;
auto RenderProcessHost::AllHostsIterator() {
  struct Iterator {
    bool done = false;
    bool IsAtEnd() { return done; }
    void Advance() { done = true; }
    auto* GetCurrentValue() { return &host; }
  };
  return Iterator{};
}
}
namespace extensions {
struct ProcessMap { static auto* Get(auto* context) { return context; } };
using ProcessManager = ProcessMap;
struct Manifest { static bool IsComponentLocation(int) { return false; } };
}
"""


def main():
    patch = (Path(__file__).resolve().parents[1] / 'renderer.patch').read_text()
    source = '\n'.join(s[1:] for s in patch.splitlines() if s.startswith('+'))
    sample = source[source.index('bool g_phone_sample_pending'):source.index(
        'void SchedulePhoneHostSamples()')]
    # Keep the public numeric fields, in order. Even 10 digits per counter
    # must fit comfortably inside a 512-byte message including the NUL.
    fields = ('limit late live spare worker visible empty blank web ui ext child '
              'cached primary component extworker held extworker_no_frame '
              'extworker_with_frame heldinferred').split()
    fmt = ''.join(re.findall(r'"([^"]*)"', sample.split('"CrForkRoles",')[1]))
    assert fmt == ' '.join(f'{f}=%{{public}}' + ('u' if f == 'limit' else 'd')
                           for f in fields)
    assert len(re.sub(r'%\{public\}[du]', '0' * 10, fmt)) + 1 < 512
    default = dict.fromkeys(fields, 0)
    default.update(limit=3, late=1, live=1, worker=1, empty=1, ext=1,
                   extworker=1, extworker_no_frame=1)
    cases = [
        ('', dict(held=1)),
        ('h.frame=true;', dict(held=1, child=1, cached=1, empty=0,
                                extworker_no_frame=0, extworker_with_frame=1)),
        ('h.records.clear();', {}),
        ('id.start_token=104;', {}),  # previous start, same process and version
        ('id.version_id=80;', {}),
        ('id.render_process_id=36;', {}),
        ('h.running[81].render_process_id=36; h.running[82]={37,106};', {}),
        ('id.start_token.reset();', dict(heldinferred=1)),
        ('id.start_token.reset(); id.thread_id=92;', {}),
        ('id.start_token.reset(); h.tracked[0].start_token=104;', {}),
        ('id.start_token.reset(); h.records.resize(3);', dict(held=1)),
        ('h.extension=false;', dict(ext=0, extworker=0, extworker_no_frame=0)),
        ('h.service=false;', dict(worker=0, extworker=0, extworker_no_frame=0)),
        ('h.off_record=true;', dict(live=0, empty=0, worker=0, ext=0,
                                    extworker=0, extworker_no_frame=0)),
    ]
    program = STUBS + sample.replace('%{public}', '%') + r"""
int main() {
  auto& h = content::host;
"""
    for setup, _ in cases:
        program += ('  { h = {}; [[maybe_unused]] auto& id = h.records[0].worker_id; '
                    + setup + ' SamplePhoneHosts(true); }\n')
    with tempfile.TemporaryDirectory() as directory:
        binary = Path(directory) / 'worker_roles'
        subprocess.run(['c++', '-std=c++20', '-Wall', '-Wextra', '-Werror', '-x',
                        'c++', '-', '-o', binary], input=program + '}\n',
                       text=True, check=True)
        lines = subprocess.check_output([binary], text=True).splitlines()
    assert len(lines) == len(cases)
    for line, (setup, changes) in zip(lines, cases):
        want = ' '.join(f'{k}={v}' for k, v in (default | changes).items())
        assert line == want, (setup, line, want)


if __name__ == '__main__':
    main()
