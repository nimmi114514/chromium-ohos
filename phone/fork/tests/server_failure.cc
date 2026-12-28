// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

// Linux host fixture. Simulate an unavailable server restriction without
// changing system policy or allowing an unrestricted server to start.
#include <sys/prctl.h>

#include <string_view>

namespace {
std::string_view scenario;
template <typename... Args>
int ServerPrctl(int option, Args... args) {
  if (option == PR_SET_NO_NEW_PRIVS && scenario == "nnp-denied")
    return -1;
  if (option == PR_GET_NO_NEW_PRIVS && scenario == "nnp-unconfirmed")
    return 0;
  return prctl(option, args...);
}
}  // namespace

#define prctl ServerPrctl
#include "../fork_server_ohos.cc"
#undef prctl

#include <sys/time.h>

#include <cassert>

using namespace ohos::phone_fork;

namespace {
volatile sig_atomic_t interrupted = 0;

// Finish reaping the direct child before waitpid(-1) checks adopted children.
// Under host load the server can exit after the UI thread's short grace.
void DrainServer() {
  const auto deadline =
      std::chrono::steady_clock::now() + std::chrono::seconds(2);
  while (GetClient().pending_reap > 0) {
    assert(std::chrono::steady_clock::now() < deadline);
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
    assert(!IsOhosForkServerStarted());
  }
}

void InterruptWaits(bool enable) {
  struct sigaction handler = {};
  handler.sa_handler = [](int) { interrupted = 1; };
  sigemptyset(&handler.sa_mask);
  assert(sigaction(SIGALRM, &handler, nullptr) == 0);
  itimerval timer = {};
  if (enable)
    timer.it_interval.tv_usec = timer.it_value.tv_usec = 10000;
  assert(setitimer(ITIMER_REAL, &timer, nullptr) == 0);
}
}  // namespace

extern "C" ssize_t __real_send(int, const void*, size_t, int);
extern "C" ssize_t __wrap_send(int fd, const void* data, size_t size, int flags) {
  if (size == sizeof(Reply)) {
    const auto& reply = *static_cast<const Reply*>(data);
    if (scenario == "short-hello")
      return __real_send(fd, data, size - 1, flags);
    if (scenario == "no-hello" || (scenario == "launch" && reply.pid > 0))
      _exit(41);
    if (reply.progress_pid > 0) {
      if (scenario == "disconnect")
        _exit(42);
      if (scenario == "timeout") {
        for (;;)
          pause();
      }
      if (scenario == "interrupt")
        usleep(100000);
    }
  }
  return __real_send(fd, data, size, flags);
}

int main(int argc, char** argv) {
  assert(argc == 3);
  scenario = argv[2];
  // Own any orphaned fixture processes even if the host's init cannot reap.
  assert(prctl(PR_SET_CHILD_SUBREAPER, 1) == 0);
  assert(!IsPhoneForkServerConnected());
  const bool handshake = scenario != "no-hello" && scenario != "short-hello" &&
                         scenario != "nnp-denied" &&
                         scenario != "nnp-unconfirmed";
  errno = EBUSY;
  assert(StartOhosForkServer(argv[1]) == handshake);
  assert(IsPhoneForkServerConnected() == handshake);
  if (!handshake) {
    assert(errno == (scenario == "short-hello" ? EPROTO : EPIPE));
    assert(!IsPhoneForkBrowser());
  } else if (scenario == "idle" || scenario == "restart") {
    auto& client = GetClient();
    assert(shutdown(client.socket, SHUT_WR) == 0);
    siginfo_t info{};
    assert(waitid(P_PID, client.server, &info, WEXITED | WNOWAIT) == 0);
    if (scenario == "restart")
      assert(!StartOhosForkServer(argv[1]));
  } else {
    int sockets[2];
    assert(socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, sockets) == 0);
    errno = EBUSY;
    const pid_t child = LaunchOhosForkChild("probe#1", {{sockets[1], 8}});
    const int launch_error = errno;
    close(sockets[1]);
    if (scenario == "launch") {
      assert(child == -1 && launch_error == EPIPE);
    } else {
      pid_t peer = -1;
      assert(child > 0);
      assert(recv(sockets[0], &peer, sizeof(peer), 0) == sizeof(peer));
      assert(peer == child);
      InterruptWaits(scenario != "disconnect");
      const auto start = std::chrono::steady_clock::now();
      const auto status = GetOhosForkChildStatus(child);
      const int error = errno;
      const auto elapsed = std::chrono::steady_clock::now() - start;
      InterruptWaits(false);
      if (scenario == "interrupt") {
        assert(interrupted && status && status->running);
        assert(IsOhosForkServerStarted());
        assert(IsPhoneForkServerConnected());
        StopOhosForkServer();
      } else {
        if (scenario == "timeout") {
          assert(interrupted && error == ETIMEDOUT);
          assert(elapsed >= std::chrono::milliseconds(kRpcTimeoutMs - 50));
        } else {
          assert(scenario == "disconnect" && error == EPIPE);
        }
        assert(status && !status->running && status->wait_status == -1);
        int code = 123;
        assert(!WaitForOhosForkChild(child, -1, &code).value() && code == 123);
        assert(!SignalOhosForkChildKnownDead(child).value());
      }
    }
    if (scenario != "interrupt") {
      // The test server exited before it could reap its only child.
      DrainServer();
      int status;
      const pid_t adopted = waitpid(-1, &status, 0);
      assert(adopted > 0 && (child == -1 || child == adopted));
      assert((WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL) ||
             (scenario == "launch" && WIFEXITED(status) && WEXITSTATUS(status) == 77));
    }
    // A child can send its PID before the launch reply is lost.
    pid_t payload;
    ssize_t received = recv(sockets[0], &payload, sizeof(payload), 0);
    if (scenario == "launch" && received == sizeof(payload))
      received = recv(sockets[0], &payload, sizeof(payload), 0);
    assert(received == 0);
    close(sockets[0]);
  }
  assert(!IsOhosForkServerStarted());
  assert(!IsPhoneForkServerConnected());
  assert(IsPhoneForkBrowser() == handshake);
  assert(!StartOhosForkServer(argv[1]));
  assert(LaunchOhosForkChild("probe#1", {}) < 0 && errno == EPIPE);
  StopOhosForkServer();
  DrainServer();
  assert(waitpid(-1, nullptr, WNOHANG) == -1 && errno == ECHILD);
}
