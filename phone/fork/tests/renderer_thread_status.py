#!/usr/bin/env python3
"""Replay the renderer self-check and check the diagnostic buckets offline."""
from pathlib import Path
import subprocess
import tempfile


def main():
    fork = Path(__file__).resolve().parents[1]
    src = fork.parents[1] / 'src'
    patch = fork / 'diagnostics/renderer-thread-status.patch'
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        impl = 'content/renderer/renderer_blink_platform_impl.cc'
        policy = 'sandbox/policy/linux/sandbox_linux.cc'
        for name in (impl, policy):
            (root / name).parent.mkdir(parents=True)
            (root / name).write_bytes((src / name).read_bytes())
        subprocess.run(['patch', '--batch', '--fuzz=0', '-s', '-p1', '-i', str(patch)],
                       cwd=root, check=True)
        code = (root / impl).read_text()
        start = code.index('struct PhoneThreadPolicy {')
        sample = code.index('void RecordPhoneThreadStatus(', start)
        body = code[start:code.index('\n}', sample) + 2]
        for role in ('Main', 'IO', 'BlinkWorker'):
            assert code.count(f'RecordPhoneThreadStatus("Sandbox.OhosTrial.Thread.{role}");') == 1
        linux = (root / policy).read_text()
        assert linux.index('  LogSandboxStarted("seccomp-bpf")') < linux.index(
            '"Sandbox.OhosTrial.RendererMultithreadedStart"')
        test = r"""
#include <algorithm>
#include <cassert>
#include <charconv>
#include <map>
#include <sstream>
#include <string_view>
#include <string>
constexpr int PR_GET_NO_NEW_PRIVS = 1, PR_GET_SECCOMP = 2;
int nnp, mode, calls;
std::map<std::string, int> recorded;
std::string example;
struct FakeStatus : public std::istringstream {
  explicit FakeStatus(const char* path) : std::istringstream(example) {
    assert(std::string_view(path) == "/proc/thread-self/status");
  }
};
int prctl(int query, long a, long b, long c, long d) {
  assert(!a && !b && !c && !d);
  assert(query == PR_GET_NO_NEW_PRIVS || query == PR_GET_SECCOMP);
  ++calls;
  return query == PR_GET_NO_NEW_PRIVS ? nnp : mode;
}
namespace switches { constexpr int kProcessType = 1, kRendererProcess = 2; }
namespace base {
constexpr int TRIM_ALL = 3;
std::string_view TrimWhitespaceASCII(std::string_view s, int) {
  const auto first = s.find_first_not_of(" \t");
  if (first == s.npos) return {};
  return s.substr(first, s.find_last_not_of(" \t") - first + 1);
}
bool StringToInt(std::string_view s, int* result) {
  if (s.empty()) return false;
  auto end = s.data() + s.size();
  const auto r = std::from_chars(s.data(), end, *result);
  return r.ec == std::errc{} && r.ptr == end;
}
struct CommandLine {
  static CommandLine* ForCurrentProcess() { static CommandLine line; return &line; }
  int type = 0;
  int GetSwitchValueASCII(int) { return type; }
};
void UmaHistogramExactLinear(std::string key, int value, int bound) {
  assert(value >= 0 && value < bound);
  assert(recorded.emplace(key, value).second);
}
}
""" + body.replace('std::ifstream status(', 'FakeStatus status(') + r"""
int main() {
  RecordPhoneThreadStatus("test");
  assert(!calls && recorded.empty());
  base::CommandLine::ForCurrentProcess()->type = switches::kRendererProcess;
  for (int i = -1; i <= 2; ++i) {
    for (int j = -1; j <= 3; ++j) {
      nnp = i;
      mode = j;
      calls = 0;
      recorded.clear();
      RecordPhoneThreadStatus("test");
      assert(calls == 2);
      const bool a = i >= 0 && i <= 1, b = j >= 0 && j <= 2;
      assert(recorded.at("test") == (a && b ? 1 + 2 * j + i : 0));
      assert(recorded.at("test.Getters") == int(a) + 2 * int(b));
      assert(recorded.at("test.Status") == 0 && recorded.at("test.Layers") == 0);
    }
  }
  auto check = [](std::string text, int bucket, int layers) {
    example = text;
    recorded.clear();
    RecordPhoneThreadStatus("test");
    assert(recorded.size() == 4);
    assert(recorded.at("test.Status") == bucket);
    assert(recorded.at("test.Layers") == layers);
  };
  const std::string fields = "Seccomp:\t2\nNoNewPrivs: 1\n";
  check("ignored: x\n" + fields + "Seccomp_filters: 3\n", 6, 4);
  check(fields + "Seccomp_filters: 90\n", 6, 9);
  check("Seccomp: 0\nNoNewPrivs: 0\nSeccomp_filters: 0", 1, 1);
  check(fields, 0, 0);
  check(fields + "Seccomp_filters: 0\n", 0, 0);
  check(fields + "Seccomp_filters: 3x\n", 0, 0);
  check(fields + "Seccomp_filters: 3\nNoNewPrivs: 1\n", 0, 0);
  check(fields + "Seccomp_filters: -1\n", 0, 0);
}
"""
        subprocess.run(['c++', '-std=c++20', '-Wall', '-Werror', '-x', 'c++', '-',
                        '-o', 'check'], input=test, text=True, cwd=root, check=True)
        subprocess.run(['./check'], cwd=root, check=True)


if __name__ == '__main__':
    main()
