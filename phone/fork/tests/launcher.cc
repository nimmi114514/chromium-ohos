// Run using tests/host.sh. Only ask the server to signal its own test child.
#include "../fork_server_ohos.h"

#include <cassert>
#include <cerrno>
#include <csignal>
#include <cstdlib>
#include <fcntl.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

namespace api = ohos::phone_fork;

int main(int argc, char** argv) {
  assert(argc == 2 && !api::IsPhoneForkBrowser());
  if (std::getenv("TEST_THREADED_DSO") || std::getenv("TEST_MISSING_DSO")) {
    const char* library = std::getenv("TEST_MISSING_DSO") ? "/missing.so" : argv[1];
    assert(!api::StartOhosForkServer(argv[1], library));
    assert(!api::IsOhosForkServerStarted() && !api::IsPhoneForkBrowser());
    assert(!api::StartOhosForkServer(argv[1]));
    return 0;
  }
  assert(api::StartOhosForkServer(argv[1], std::getenv("TEST_PRELOAD") ? argv[1] : nullptr));
  assert(api::IsPhoneForkBrowser() && !api::IsOhosForkChild());
  assert(!api::SignalOhosForkChild(getpid(), SIGTERM).has_value());
  assert(!api::WaitForOhosForkChild(getpid(), 0, nullptr).has_value());
  for (int i = 0; i < 6; ++i) {
    int fds[2];
    assert(socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, fds) == 0);
    assert(api::LaunchOhosForkChild("x", {{fds[1], 8}, {fds[1], 8}}) < 0);
    pid_t child = api::LaunchOhosForkChild("probe#1", {{fds[1], 8}});
    close(fds[1]);
    assert(child > 0 && child != getpid());
    pid_t peer = -1;
    assert(recv(fds[0], &peer, sizeof(peer), 0) == sizeof(peer));
    assert(peer == child);
    auto live = api::GetOhosForkChildStatus(child);
    assert(live && live->running && live->detail == 3);
    assert(live->stage == static_cast<unsigned>(api::OhosForkStage::kConnected));
    // Reject just this launch. A bad source for SCM_RIGHTS must not tear
    // down the control channel or the already connected child.
    const int stale = fcntl(fds[0], F_DUPFD_CLOEXEC, 32);
    assert(stale >= 0 && close(stale) == 0);
    assert(api::LaunchOhosForkChild("probe#1", {{stale, 8}}) < 0);
    assert(errno == EBADF);
    assert(api::IsOhosForkServerStarted());
    assert(!api::WaitForOhosForkChild(child, 0, nullptr).value());
    if (i % 2)
      assert(api::SignalOhosForkChild(child, SIGTERM).value());
    else
      assert(send(fds[0], "x", 1, MSG_NOSIGNAL) == 1);
    close(fds[0]);
    int result = 0;
    assert(api::WaitForOhosForkChild(child, 2000, &result).value());
    auto state = api::GetOhosForkChildStatus(child);
    assert(state && !state->running);
    if (i % 2) {
      assert(state->stage == static_cast<unsigned>(api::OhosForkStage::kConnected));
      assert(state->detail == 3);
      assert(result == -1 && WIFSIGNALED(state->wait_status));
      assert(WTERMSIG(state->wait_status) == SIGTERM);
    } else {
      assert(state->stage == static_cast<unsigned>(api::OhosForkStage::kChannelError));
      assert(state->detail == 17);
      assert(result == 23 && WIFEXITED(state->wait_status));
    }
  }

  // There must be no zombies while the browser is idle, even if more than
  // one child exits before the server wakes. Don't poll the RPC channel
  // until after the kernel has discarded all three process entries.
  struct Probe {
    pid_t pid;
    int socket;
  };
  Probe burst[3];
  for (auto& probe : burst) {
    int fds[2];
    assert(socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, fds) == 0);
    probe.socket = fds[0];
    probe.pid = api::LaunchOhosForkChild("probe#1", {{fds[1], 8}});
    close(fds[1]);
    pid_t peer = -1;
    assert(probe.pid > 0);
    assert(recv(probe.socket, &peer, sizeof(peer), 0) == sizeof(peer));
    assert(peer == probe.pid);
  }
  for (const auto& probe : burst) {
    assert(send(probe.socket, "x", 1, MSG_NOSIGNAL) == 1);
    close(probe.socket);
  }
  for (const auto& probe : burst) {
    for (int i = 0; i < 200 && kill(probe.pid, 0) == 0; ++i)
      usleep(10000);
    assert(kill(probe.pid, 0) == -1 && errno == ESRCH);
  }
  for (const auto& probe : burst) {
    int result = 0;
    assert(api::WaitForOhosForkChild(probe.pid, 0, &result).value());
    assert(result == 23);
  }
  api::StopOhosForkServer();
  assert(!api::IsOhosForkServerStarted());
  assert(!api::StartOhosForkServer(argv[1]));
}
