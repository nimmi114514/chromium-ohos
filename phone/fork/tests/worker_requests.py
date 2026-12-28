#!/usr/bin/env python3
"""Exercise the phone fork's request accounting with a controllable clock."""

from pathlib import Path
import subprocess
import tempfile


# Keep the production map, locking and callbacks. No network traffic or app data.
PRELUDE = r"""
#include <atomic>
#include <cassert>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <set>
#include <thread>
#include <utility>
#include <vector>
#define GUARDED_BY(lock)
namespace base {
using UnguessableToken = unsigned;
using TimeDelta = int;
struct TimeTicks {
  static inline std::atomic<int> now{10};
  int value = 0;
  static TimeTicks Now() { return {now.load()}; }
  bool is_null() const { return !value; }
  TimeDelta operator-(TimeTicks other) const { return value - other.value; }
};
using Lock = std::mutex;
using AutoLock = std::lock_guard<Lock>;
template <typename T> struct NoDestructor {
  T value;
  T& operator*() { return value; }
};
template <typename T> struct flat_set : std::set<T> {
  explicit flat_set(std::vector<T> values)
      : std::set<T>(values.begin(), values.end()) {}
};
auto BindOnce(auto function, auto value) {
  return [=] { function(value); };
}
struct ScopedClosureRunner {
  std::function<void()> cb;
  ScopedClosureRunner() = default;
  explicit ScopedClosureRunner(std::function<void()> f) : cb(std::move(f)) {}
  ScopedClosureRunner(ScopedClosureRunner&& other)
      : cb(std::exchange(other.cb, {})) {}
  explicit operator bool() const { return bool(cb); }
  ~ScopedClosureRunner() { if (cb) cb(); }
};
}  // namespace base
"""

TEST = r"""
int main() {
  using namespace network;
  auto busy = [] { return GetBusyPhoneWorkerTokens(30); };
  assert(!TrackPhoneWorkerWrite(91));
  RegisterPhoneWorker(1, 101);
  RegisterPhoneWorker(2, 102);
  assert(busy().empty());
  {
    auto first = TrackPhoneWorkerWrite(1);
    assert(first);
    {
      auto concurrent = TrackPhoneWorkerWrite(1);
      assert(concurrent && busy().size() == 1 && busy().contains(101));
    }
    base::TimeTicks::now += 100;
    assert(busy().contains(101));
    {
      auto abandoned = TrackPhoneWorkerWrite(2);
      assert(abandoned && busy().size() == 2);
      UnregisterPhoneWorker(2);
      RegisterPhoneWorker(3, 102);
      assert(busy().size() == 1 && !busy().contains(102));
    }
    assert(busy().size() == 1 && !busy().contains(102));
  }
  base::TimeTicks::now += 29;
  assert(busy().contains(101));
  ++base::TimeTicks::now;
  assert(busy().empty());
  // Concurrent loaders may complete on either side of worker teardown.
  std::vector<std::thread> io;
  for (int i = 0; i < 6; ++i) {
    io.emplace_back([] {
      for (int j = 0; j < 300; ++j) {
        auto write = TrackPhoneWorkerWrite(3);
        auto callback = std::move(write);
        assert(callback);
        auto late = TrackPhoneWorkerWrite(1);
      }
    });
  }
  UnregisterPhoneWorker(1);
  for (auto& thread : io) thread.join();
  assert(busy().size() == 1 && busy().contains(102));
  base::TimeTicks::now += 30;
  assert(busy().empty());
  UnregisterPhoneWorker(3);
  assert(!TrackPhoneWorkerWrite(3));
}
"""


def main():
    fork = Path(__file__).resolve().parents[1]
    patch = (fork / 'discard.patch').read_text()
    segment = patch.split('+++ b/services/network/public/cpp/phone_worker_requests.cc\n', 1)[1]
    source = '\n'.join(line[1:] for line in segment.split('\n--- ', 1)[0].splitlines()
                       if line.startswith('+'))
    source = source[source.index('namespace network {'):]
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / 'worker_requests'
        subprocess.run(['c++', '-std=c++20', '-pthread', '-Wall', '-Werror',
                        '-x', 'c++', '-', '-o', binary],
                       input=PRELUDE + source + TEST, text=True, check=True)
        subprocess.run([binary], timeout=10, check=True)


if __name__ == '__main__':
    main()
