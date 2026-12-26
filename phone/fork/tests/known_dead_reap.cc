// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

// Exercise the private server helper without exposing it to the browser API.
#include "../fork_server_ohos.cc"

#include <cassert>

namespace ohos::phone_fork {
namespace {

pid_t MakeReapableChild(int exit_code) {
  const pid_t pid = fork();
  assert(pid >= 0);
  if (pid == 0)
    _exit(exit_code);

  // Leave the kernel's wait status for the helper to collect.
  siginfo_t info{};
  assert(waitid(P_PID, pid, &info, WEXITED | WNOWAIT) == 0);
  assert(info.si_pid == pid && info.si_code == CLD_EXITED);
  assert(info.si_status == exit_code);
  return pid;
}

void TestKnownDeadReply() {
  sigset_t blocked, wait_mask;
  sigemptyset(&blocked);
  sigaddset(&blocked, SIGCHLD);
  assert(sigprocmask(SIG_BLOCK, &blocked, &wait_mask) == 0);

  int control[2];
  assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, control) == 0);
  std::array<ServerChild, kMaxChildren> children{};
  ChildProgress progress[2];
  const pid_t target_pid = MakeReapableChild(23);
  const pid_t other_pid = MakeReapableChild(29);
  children[0] = {target_pid, &progress[0]};
  children[1] = {other_pid, &progress[1]};

  Reply reply;
  constexpr pid_t kPreviouslyReaped = 1;
  reply.exited[reply.exited_count++] = {kPreviouslyReaped, 0, 0};
  ReapKnownDeadChild(control[0], wait_mask, children, children[0], reply);
  assert(children[0].pid == 0 && children[1].pid == 0);
  assert(reply.exited_count == 3);
  assert(reply.exited[0].pid == kPreviouslyReaped);
  assert(reply.exited[1].pid == target_pid);
  assert(WIFEXITED(reply.exited[1].status));
  assert(WEXITSTATUS(reply.exited[1].status) == 23);
  assert(reply.exited[2].pid == other_pid);
  assert(WIFEXITED(reply.exited[2].status));
  assert(WEXITSTATUS(reply.exited[2].status) == 29);

  int lifetime[2];
  assert(pipe(lifetime) == 0);
  const pid_t live_pid = fork();
  assert(live_pid >= 0);
  if (live_pid == 0) {
    close(control[0]);
    close(control[1]);
    close(lifetime[1]);
    char byte;
    _exit(read(lifetime[0], &byte, 1) == 0 ? 0 : 1);
  }
  close(lifetime[0]);
  children[0] = {live_pid, &progress[0]};

  // A live target remains owned after the wait expires.
  reply = Reply{};
  ReapKnownDeadChild(control[0], wait_mask, children, children[0], reply);
  assert(children[0].pid == live_pid && reply.exited_count == 0);

  // A closed control peer must also return without losing the live slot.
  close(control[1]);
  ReapKnownDeadChild(control[0], wait_mask, children, children[0], reply);
  assert(children[0].pid == live_pid && reply.exited_count == 0);

  close(control[0]);
  close(lifetime[1]);
  int status = -1;
  assert(waitpid(live_pid, &status, 0) == live_pid);
  assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
}

}  // namespace
}  // namespace ohos::phone_fork

int main() {
  ohos::phone_fork::TestKnownDeadReply();
}
