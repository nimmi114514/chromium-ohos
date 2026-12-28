// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

// No real process or signal. Simulate a server that is still unreapable
// after the RPC socket closed, including during the startup handshake.
#include "../fork_server_ohos.cc"

#include <cassert>
#include <string_view>

using namespace ohos::phone_fork;

namespace {
constexpr pid_t kServer = 101;
constexpr pid_t kChild = 102;
std::string_view scenario;
std::atomic<int> forks{0}, checks{0}, signals{0}, reaped{0};
bool ready = false;
}  // namespace

extern "C" pid_t __wrap_fork() {
  assert(++forks == 1);
  if (scenario == "fork-failed") {
    errno = EAGAIN;
    return -1;
  }
  return kServer;
}

extern "C" int __wrap_kill(pid_t pid, int sig) {
  assert(pid == kServer && sig == SIGKILL && ++signals == 1);
  if (scenario == "denied") {
    errno = EPERM;
    return -1;
  }
  return 0;
}

extern "C" pid_t __wrap_waitpid(pid_t pid, int*, int flags) {
  assert(pid == kServer && flags == WNOHANG && reaped == 0);
  ++checks;
  if (scenario == "echild") {
    ++reaped;
    errno = ECHILD;
    return -1;
  }
  if (ready || scenario == "exited") {
    ++reaped;
    return pid;
  }
  if (scenario == "interrupted" || (scenario == "startup" && checks == 1)) {
    errno = EINTR;
    return -1;
  }
  return 0;
}

int main(int argc, char** argv) {
  assert(argc == 2);
  scenario = argv[1];
  auto& client = GetClient();
  const bool runtime = scenario == "delayed" || scenario == "denied";
  if (runtime) {
    int sockets[2];
    assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, sockets) == 0);
    close(sockets[1]);
    client.socket = sockets[0];
    client.server = kServer;
    client.attempted = true;
    client.children.emplace(kChild, OhosForkChildStatus{true, -1});
    client.children.emplace(kChild + 1, OhosForkChildStatus{false, 0});
    server_state = ServerState::kConnected;
    // UI state reads must not take the RPC mutex or probe this closed socket.
    std::lock_guard<std::mutex> lock(client.mutex);
    assert(IsPhoneForkBrowser() && IsPhoneForkServerConnected());
  }

  const auto start = std::chrono::steady_clock::now();
  if (runtime) {
    auto status = GetOhosForkChildStatus(kChild);
    assert(errno == EPIPE && status && !status->running &&
           status->wait_status == -1);
    assert(GetOhosForkChildStatus(kChild + 1)->wait_status == 0);
  } else {
    assert(!StartOhosForkServer("/unused.so"));
    assert(errno == (scenario == "fork-failed" ? EAGAIN : EPIPE));
  }
  assert(std::chrono::steady_clock::now() - start < std::chrono::seconds(1));
  assert(client.server == -1 && client.socket == -1 && !client.starting);
  assert(IsPhoneForkBrowser() == runtime);
  assert(!IsPhoneForkServerConnected());
  const bool pending =
      runtime || scenario == "startup" || scenario == "interrupted";
  assert(client.pending_reap == (pending ? kServer : -1));
  assert(signals == (runtime || scenario == "startup" ? 1 : 0));
  assert(reaped == (scenario == "echild" || scenario == "exited" ? 1 : 0));

  // Each later entry may attempt just one nonblocking reap, without masking
  // errno, resending SIGKILL or switching to another execution model.
  const int initial_checks = checks;
  errno = ERANGE;
  StopOhosForkServer();
  assert(errno == ERANGE);
  assert(!IsOhosForkServerStarted() && errno == ERANGE);
  assert(!StartOhosForkServer("/unused.so") && errno == EINVAL);
  assert(LaunchOhosForkChild("probe#1", {}) == -1 && errno == EPIPE);
  assert(!SignalOhosForkChildKnownDead(kChild).value_or(false));
  assert(GetOhosForkChildStatus(kChild).has_value() == runtime);
  assert(checks == initial_checks + (pending ? 6 : 0));

  ready = true;
  std::thread query([] { assert(!IsOhosForkServerStarted()); });
  std::thread stop(StopOhosForkServer);
  assert(!StartOhosForkServer("/unused.so"));
  query.join();
  stop.join();
  assert(forks == (runtime ? 0 : 1) && IsPhoneForkBrowser() == runtime);
  assert(client.pending_reap == -1);
  assert(reaped == (scenario == "fork-failed" ? 0 : 1));
}
