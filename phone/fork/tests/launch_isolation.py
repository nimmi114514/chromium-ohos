#!/usr/bin/env python3
"""Check the launch paths of the actual phone overlay with inert backends."""
from pathlib import Path
import subprocess
import tempfile


FORK = Path(__file__).resolve().parents[1]
SOURCE = FORK.parents[1] / 'src'
MANAGER = 'ohos/adapter/multiprocess/child_process_manager.cc'
LAUNCHER = 'content/browser/child_process_launcher_helper_ohos.cc'
BASE = 'base/process/launch_posix.cc'
ENTRY = 'ohos/adapter/multiprocess/native_child_process/native_child_process_main.cc'


def patched(directory, path):
    source = directory / path
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes((SOURCE / path).read_bytes())
    patch = (FORK / 'adapter.patch').read_text()
    piece = patch[patch.index('--- a/' + path + '\n'):].split('\n--- a/', 1)[0]
    subprocess.run(['patch', '--silent', '--batch', '--fuzz=0', '-p1'],
                   cwd=directory, input=piece.rstrip('\n') + '\n', text=True, check=True)
    return source.read_text()


def between(source, first, last):
    begin = source.index(first)
    return source[begin:source.index(last, begin)]


STUBS = r"""
#include <cassert>
#include <string>
#include <utility>
#include <vector>
#define TRACE_EVENT_0(x)
#define TRACE_EVENT0(x, y)
#define BUILDFLAG(x) 1
constexpr int kInvalidPid = -1;
constexpr char kDefaultEntryPoint[] = "libadapter.so:ChildMain";
using Args = std::vector<std::string>;
using Fds = std::vector<std::pair<int,int>>;
int runs = 0;
bool use_fork = false;
namespace ohos::phone_fork {
bool IsPhoneForkBrowser() { return use_fork; }
int LaunchBrowserChild(const Args&, const Fds&) { ++runs; return 1; }
}
struct ChildProcessManager {
  int StartChildProcess(const Args&, const Fds&, const std::string&, bool);
  int TryStartNativeChildProcess(const Args&, const Fds&, const std::string&, bool isolated) {
    assert(!isolated); ++runs; return 2;
  }
  int StartLegacyChildProcess(const Args&, const Fds&) { ++runs; return 3; }
};
struct LaunchOptions {
  bool is_isolated_process;
  bool enable_native_spawn;
  bool is_native_message;
  bool is_gpu_process;
  Fds fds_to_remap;
};
struct CommandLine { Args argv() const { return {}; } };
using Process = int;
int LaunchProcessWithNativeSpawn(const CommandLine&, const LaunchOptions&) { ++runs; return 4; }
int LaunchProcessWithNativeMessage(const Args&, const LaunchOptions&) { ++runs; return 5; }
int LaunchProcess(const Args&, const LaunchOptions&);
"""

TEST = r"""
int main() {
  ChildProcessManager manager;
  for (bool fork : {false, true}) {
    use_fork = fork;
    for (auto entry : {"", kDefaultEntryPoint, "other"}) {
      int before = runs;
      assert(manager.StartChildProcess({}, {}, entry, true) == kInvalidPid);
      assert(runs == before);
    }
    int before = runs;
    int result = manager.StartChildProcess({}, {}, "", false);
#if defined(ENABLE_NATIVE_CHILD_PROCESS)
    assert(result == (fork ? 1 : 2));
#else
    assert(result == (fork ? 1 : 3));
#endif
    assert(runs == before + 1);
    if (fork) {
      assert(manager.StartChildProcess({}, {}, "other", false) == kInvalidPid);
      assert(runs == before + 1);
    }
  }
  for (bool native : {false, true}) {
    for (bool message : {false, true}) {
      for (bool gpu : {false, true}) {
        LaunchOptions options{true, native, message, gpu, {}};
        int before = runs;
        assert(LaunchProcess(CommandLine{}, options) == 0);
        assert(LaunchProcess(Args{}, options) == 0);
        assert(runs == before);
        options.is_isolated_process = false;
        assert(LaunchProcess(CommandLine{}, options) == (native ? 4 : message ? 5 : 6));
        assert(LaunchProcess(Args{}, options) == 6);
        assert(runs == before + 2);
      }
    }
  }
}
"""


def main():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        manager = patched(root, MANAGER)
        launcher = patched(root, LAUNCHER)
        base = patched(root, BASE)
        child = patched(root, ENTRY)
        assert 'options->is_isolated_process =' not in launcher
        assert 'GetSandboxFD()' in launcher
        assert 'LogStartChildProcessFixesCommands' not in manager
        assert 'ChildMain %{public}s' not in child
        source = STUBS + between(manager, 'int32_t ChildProcessManager::StartChildProcess(',
                                 'int32_t ChildProcessManager::StartGpuProcess(')
        source += between(base, 'Process LaunchProcess(const CommandLine&',
                          '  InjectiveMultimap fd_shuffle1;')
        source += '  ++runs; return 6;\n}\n' + TEST
        exe = root / 'route'
        for native in [[], ['-DENABLE_NATIVE_CHILD_PROCESS']]:
            subprocess.run(['c++', '-std=c++20', *native, '-x', 'c++', '-', '-o', exe],
                           text=True, input=source, check=True)
            subprocess.run([exe], check=True)
        # A build asking for system isolation cannot fall back to a fork or
        # to --single-process on a device where appspawn is unavailable.
        guard = between((FORK / 'phone_fork_adapter.cc').read_text(),
                        '#if defined(ENABLE_ISOLATED_CHILD_PROCESS)', 'namespace ohos::phone_fork')
        strict = subprocess.run(['c++', '-DENABLE_ISOLATED_CHILD_PROCESS', '-E', '-x', 'c++', '-'],
                                input=guard, text=True, capture_output=True)
        assert strict.returncode and 'system-isolated renderers' in strict.stderr


if __name__ == '__main__':
    main()
