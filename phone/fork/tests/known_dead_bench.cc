// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

// Run with bench.sh on Linux. Both paths use the same server and fixture.
#include "../fork_server_ohos.h"

#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>
#include <csignal>
#include <cstdio>
#include <numeric>
#include <utility>

namespace {

namespace api = ohos::phone_fork;
using Clock = std::chrono::steady_clock;
constexpr size_t kSampleCount = 300;
using Samples = std::array<double, kSampleCount>;

std::pair<pid_t, int> LaunchFixture() {
  int sockets[2];
  assert(socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, sockets) == 0);
  const pid_t child = api::LaunchOhosForkChild("probe#1", {{sockets[1], 8}});
  close(sockets[1]);
  assert(child > 0);
  pid_t peer = -1;
  assert(recv(sockets[0], &peer, sizeof(peer), 0) == sizeof(peer));
  assert(peer == child);
  return {child, sockets[0]};
}

int ReadExitSignal(pid_t child) {
  assert(api::WaitForOhosForkChild(child, -1, nullptr).value_or(false));
  const auto status = api::GetOhosForkChildStatus(child);
  assert(status && !status->running && status->wait_status >= 0);
  assert(WIFSIGNALED(status->wait_status));
  return WTERMSIG(status->wait_status);
}

double Measure(bool known_dead) {
  const auto [child, socket] = LaunchFixture();
  const auto start = Clock::now();
  const auto sent = known_dead ? api::SignalOhosForkChildKnownDead(child)
                               : api::SignalOhosForkChild(child, SIGKILL);
  assert(sent.value_or(false));
  const int signal = ReadExitSignal(child);
  const std::chrono::duration<double, std::micro> elapsed = Clock::now() - start;
  assert(signal == SIGKILL);
  close(socket);
  return elapsed.count();
}

void PrintStats(const char* label, Samples& samples) {
  std::sort(samples.begin(), samples.end());
  const double median =
      std::midpoint(samples[(samples.size() - 1) / 2], samples[samples.size() / 2]);
  const double p95 = samples[(samples.size() * 95 + 99) / 100 - 1];
  std::printf("%s  n=%zu  median=%.1f us  p95=%.1f us\n", label,
              samples.size(), median, p95);
}

}  // namespace

int main(int argc, char** argv) {
  assert(argc == 2);
  assert(api::StartOhosForkServer(argv[1]));

  const auto [child, socket] = LaunchFixture();
  assert(api::SignalOhosForkChild(child, SIGTERM).value_or(false));
  assert(ReadExitSignal(child) == SIGTERM);
  assert(api::SignalOhosForkChildKnownDead(child).value_or(false));
  assert(ReadExitSignal(child) == SIGTERM);
  close(socket);

  Samples ordinary, known_dead;
  for (size_t i = 0; i < kSampleCount; ++i) {
    // Alternate the order within each pair to reduce scheduler drift.
    if (i % 2 == 0) {
      ordinary[i] = Measure(false);
      known_dead[i] = Measure(true);
    } else {
      known_dead[i] = Measure(true);
      ordinary[i] = Measure(false);
    }
  }
  api::StopOhosForkServer();

  PrintStats("ordinary signal + query", ordinary);
  PrintStats("known-dead signal + query", known_dead);
}
