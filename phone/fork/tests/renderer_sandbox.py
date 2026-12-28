#!/usr/bin/env python3
"""Exercise the phone renderer's real sandbox admission block with fake results."""
from pathlib import Path
import subprocess
import tempfile


FORK = Path(__file__).resolve().parents[1]
SOURCE = FORK.parents[1] / 'src'
PATH = 'content/renderer/renderer_main.cc'


HARNESS = r'''
#include <cassert>
#include <cstdlib>

namespace ohos::phone_fork {
bool child = false;
bool IsOhosForkChild() { return child; }
}
namespace sandbox {
namespace mojom { enum class Sandbox { kRenderer, kUtility }; }
namespace policy {
namespace switches { enum Flag { kNoSandbox, kDisableSeccompFilterSandbox }; }
struct SandboxLinux {
  static SandboxLinux* GetInstance() { static SandboxLinux instance; return &instance; }
  static inline bool started;
  bool seccomp_bpf_started() const { return started; }
};
struct CommandLine {
  bool disabled, filter_disabled, renderer;
  bool HasSwitch(switches::Flag flag) const {
    return flag == switches::kNoSandbox ? disabled : filter_disabled;
  }
};
mojom::Sandbox SandboxTypeFromCommandLine(const CommandLine& args) {
  return args.renderer ? mojom::Sandbox::kRenderer : mojom::Sandbox::kUtility;
}
}
}
struct Platform {
  bool enabled;
  int calls = 0;
  bool EnableSandbox() { ++calls; return enabled; }
};
struct Client {
  int calls = 0;
  void PostSandboxInitialized() { ++calls; }
};

#define BUILDFLAG(x) 0
int Start(const sandbox::policy::CommandLine& command_line,
          Platform& platform, Client* client) {
  // PHONE_RENDERER_CHECKS
  return should_run_loop ? EXIT_SUCCESS : EXIT_FAILURE;
}

int main() {
  for (int flags = 0; flags < 64; ++flags) {
    const bool fork = flags & 1;
    ohos::phone_fork::child = fork;
    const bool started = flags & 2;
    sandbox::policy::SandboxLinux::started = started;
    const sandbox::policy::CommandLine args{
        bool(flags & 4), bool(flags & 8), bool(flags & 16)};
    Platform platform{bool(flags & 32)};
    Client client;
    const bool accepted = Start(args, platform, &client) == EXIT_SUCCESS;
    const bool policy = !args.disabled && !args.filter_disabled && args.renderer;
    if (fork) {
      assert(accepted == (policy && platform.enabled && started));
      assert(platform.calls == int(policy));
      assert(client.calls == int(accepted));
    } else {
      assert(accepted == (args.disabled || platform.enabled));
      assert(platform.calls == int(!args.disabled));
      assert(client.calls == 1);
    }
  }
}
'''


def main():
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        target = work / PATH
        target.parent.mkdir(parents=True)
        target.write_bytes((SOURCE / PATH).read_bytes())
        patch = (FORK / 'renderer.patch').read_text()
        part = patch[patch.index('--- a/' + PATH + '\n'):].split('\n--- a/', 1)[0]
        subprocess.run(['patch', '-s', '--batch', '--fuzz=0', '-p1'], cwd=work,
                       input=part.rstrip('\n') + '\n', text=True, check=True)
        source = target.read_text()
        start = source.index('    bool should_run_loop = true;')
        stop = source.index('#if BUILDFLAG(IS_LINUX) || BUILDFLAG(IS_CHROMEOS)', start)
        assert stop < source.index('new RenderThreadImpl(', start)
        program = HARNESS.replace('// PHONE_RENDERER_CHECKS', source[start:stop])
        compiler = SOURCE / 'third_party/llvm-build/Release+Asserts/bin/clang++'
        subprocess.run([compiler, '-std=c++20', '-Wall', '-Wextra', '-Werror',
                        '-x', 'c++', '-', '-o', work / 'gate'],
                       text=True, input=program, check=True)
        subprocess.run([work / 'gate'], check=True)


if __name__ == '__main__':
    main()
