// Run using tests/host.sh. Only ask the server to signal its own test child.
#include "../fork_server_ohos.h"

#include <cassert>
#include <cerrno>
#include <csignal>
#include <cstdlib>
#include <fcntl.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>
#include <vector>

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
  int inherited[2];
  assert(pipe2(inherited, O_CLOEXEC | O_NONBLOCK) == 0);
  const int previous = prctl(PR_GET_NO_NEW_PRIVS, 0UL, 0UL, 0UL, 0UL);
  assert(previous >= 0);
  assert(api::StartOhosForkServer(argv[1], std::getenv("TEST_PRELOAD") ? argv[1] : nullptr));
  assert(prctl(PR_GET_NO_NEW_PRIVS, 0UL, 0UL, 0UL, 0UL) == previous);
  // The server (including the preload variant) must not keep the write end.
  close(inherited[1]);
  char byte;
  assert(read(inherited[0], &byte, 1) == 0);
  close(inherited[0]);
  assert(api::IsPhoneForkBrowser() && !api::IsOhosForkChild());
  // Reject only the request. Do not close a caller-owned handle or lose the
  // server when a directory or O_PATH handle follows a valid channel.
  int pair[2];
  assert(socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair) == 0);
  auto reject_handle = [&](int fd) {
    assert(fd >= 0);
    assert(api::LaunchOhosForkChild("probe#1", {{pair[1], 8}, {fd, 9}}) < 0);
    assert(errno == EACCES);
    assert(api::IsPhoneForkServerConnected() && fcntl(fd, F_GETFD) >= 0);
    close(fd);
  };
  reject_handle(open(".", O_DIRECTORY | O_RDONLY | O_CLOEXEC));
  reject_handle(open("/dev/null", O_PATH | O_CLOEXEC));
  close(pair[1]);
  assert(recv(pair[0], &byte, 1, MSG_DONTWAIT) == 0);
  close(pair[0]);
  constexpr int kUnchangedExitCode = 42;
  int unknown_result = kUnchangedExitCode;
  assert(!api::GetOhosForkChildStatus(getpid()).has_value());
  assert(!api::SignalOhosForkChild(getpid(), SIGTERM).has_value());
  assert(!api::SignalOhosForkChildKnownDead(getpid()).has_value());
  assert(!api::WaitForOhosForkChild(getpid(), 0, &unknown_result).has_value());
  assert(unknown_result == kUnchangedExitCode);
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
    int signal = 0;
    if (i % 3 == 1) {
      signal = SIGTERM;
      assert(api::SignalOhosForkChild(child, SIGTERM).value());
    } else if (i % 3 == 2) {
      signal = SIGKILL;
      assert(api::SignalOhosForkChildKnownDead(child).value());
    } else {
      assert(send(fds[0], "x", 1, MSG_NOSIGNAL) == 1);
    }
    close(fds[0]);
    int result = 0;
    assert(api::WaitForOhosForkChild(child, 2000, &result).value());
    auto state = api::GetOhosForkChildStatus(child);
    assert(state && !state->running);
    if (signal) {
      assert(state->stage == static_cast<unsigned>(api::OhosForkStage::kConnected));
      assert(state->detail == 3);
      assert(result == -1 && WIFSIGNALED(state->wait_status));
      assert(WTERMSIG(state->wait_status) == signal);
    } else {
      assert(state->stage == static_cast<unsigned>(api::OhosForkStage::kChannelError));
      assert(state->detail == 17);
      assert(result == 23 && WIFEXITED(state->wait_status));
    }
  }

  // Reap bursts of exits while the browser is idle, and cross the client
  // cache limit without assuming that the kernel allocates PIDs in order.
  struct Probe {
    pid_t pid;
    int socket;
  };
  const auto launch_probe = [] {
    int fds[2];
    assert(socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, fds) == 0);
    pid_t pid = api::LaunchOhosForkChild("probe#1", {{fds[1], 8}});
    close(fds[1]);
    pid_t peer = -1;
    assert(pid > 0);
    assert(recv(fds[0], &peer, sizeof(peer), 0) == sizeof(peer));
    assert(peer == pid);
    return Probe{pid, fds[0]};
  };
  const Probe keeper = launch_probe();
  std::vector<pid_t> exited;
  constexpr int kBatches = 17;
  for (int batch = 0; batch < kBatches; ++batch) {
    Probe burst[8];
    for (auto& probe : burst)
      probe = launch_probe();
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
      int result = kUnchangedExitCode;
      assert(api::SignalOhosForkChildKnownDead(probe.pid).value());
      assert(api::WaitForOhosForkChild(probe.pid, 0, &result).value());
      assert(result == 23);
      exited.push_back(probe.pid);
    }
  }
  int evicted = 0;
  for (pid_t pid : exited) {
    int result = kUnchangedExitCode;
    const auto waited = api::WaitForOhosForkChild(pid, 0, &result);
    if (!waited.has_value()) {
      ++evicted;
      assert(!api::GetOhosForkChildStatus(pid).has_value());
      assert(!api::SignalOhosForkChild(pid, SIGTERM).has_value());
      assert(!api::SignalOhosForkChildKnownDead(pid).has_value());
      assert(result == kUnchangedExitCode);
    } else {
      assert(*waited && result == 23);
    }
  }
  assert(evicted > 0 && evicted < static_cast<int>(exited.size()));
  int keeper_result = kUnchangedExitCode;
  assert(!api::WaitForOhosForkChild(keeper.pid, 0, &keeper_result).value());
  assert(keeper_result == kUnchangedExitCode);
  const auto keeper_live = api::GetOhosForkChildStatus(keeper.pid);
  assert(keeper_live && keeper_live->running);
  assert(api::SignalOhosForkChild(keeper.pid, SIGTERM).value());
  assert(api::WaitForOhosForkChild(keeper.pid, 2000, &keeper_result).value());
  assert(keeper_result == -1);
  const auto keeper_status = api::GetOhosForkChildStatus(keeper.pid);
  assert(keeper_status && !keeper_status->running &&
         WIFSIGNALED(keeper_status->wait_status) &&
         WTERMSIG(keeper_status->wait_status) == SIGTERM);
  close(keeper.socket);
  api::StopOhosForkServer();
  assert(!api::IsOhosForkServerStarted());
  assert(!api::StartOhosForkServer(argv[1]));
}
