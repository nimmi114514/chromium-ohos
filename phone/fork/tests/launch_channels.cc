// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#include "../phone_fork_channels.h"

#include <sys/wait.h>
#include <unistd.h>

#include <cassert>
#include <initializer_list>

using ohos::phone_fork::PhoneForkChannels;

enum class PeerResult { kActual, kUnavailable, kShort, kOtherUid, kOtherGid };
static PeerResult peer_result = PeerResult::kActual;

extern "C" int __real_getsockopt(int, int, int, void*, socklen_t*);
extern "C" int __wrap_getsockopt(int fd, int level, int key, void* out,
                                 socklen_t* size) {
  const int result = __real_getsockopt(fd, level, key, out, size);
  if (result || level != SOL_SOCKET || key != SO_PEERCRED)
    return result;
  assert(*size == sizeof(struct ucred));
  auto* peer = static_cast<struct ucred*>(out);
  switch (peer_result) {
    case PeerResult::kUnavailable:
      return -1;
    case PeerResult::kShort:
      --*size;
      break;
    case PeerResult::kOtherUid:
      peer->uid ^= 1;
      break;
    case PeerResult::kOtherGid:
      peer->gid ^= 1;
      break;
    case PeerResult::kActual:
      break;
  }
  return result;
}

int main() {
  assert(PhoneForkChannels::Supported());
  const pid_t browser = getpid();
  int mojo[2], sandbox[2], pipe_fds[2];
  assert(socketpair(AF_UNIX, SOCK_STREAM, 0, mojo) == 0);
  assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, sandbox) == 0);
  // Match SandboxHostLinux's one-way child endpoint.
  assert(shutdown(sandbox[0], SHUT_RD) == 0);
  assert(shutdown(sandbox[1], SHUT_WR) == 0);
  assert(pipe(pipe_fds) == 0);
  const int disconnected = socket(AF_UNIX, SOCK_STREAM, 0);
  assert(disconnected >= 0);

  for (auto result : {PeerResult::kUnavailable, PeerResult::kShort,
                      PeerResult::kOtherUid, PeerResult::kOtherGid}) {
    peer_result = result;
    assert(!PhoneForkChannels::Supported());
    assert(!PhoneForkChannels(false, browser).Add(kMojoIPCChannel, mojo[0]));
    assert(!PhoneForkChannels(true, browser).Add(kSandboxIPCChannel, sandbox[1]));
  }
  peer_result = PeerResult::kActual;
  assert(PhoneForkChannels::Supported());
  PhoneForkChannels renderer(true, browser);
  assert(!renderer.Complete());
  assert(renderer.Add(kSandboxIPCChannel, sandbox[0]));
  assert(!renderer.Complete());
  assert(renderer.Add(kContentDynamicDescriptorStart, pipe_fds[0]));
  assert(renderer.Add(kMojoIPCChannel, mojo[0]));
  assert(renderer.Complete());
  assert(!renderer.Add(kMojoIPCChannel, mojo[0]));
  assert(!renderer.Add(kSandboxIPCChannel, sandbox[0]));

  PhoneForkChannels utility(false, browser);
  assert(!utility.Complete());
  assert(utility.Add(kMojoIPCChannel, mojo[1]));
  assert(utility.Complete());
  assert(!utility.Add(kSandboxIPCChannel, sandbox[0]));
  PhoneForkChannels incomplete(true, browser);
  assert(incomplete.Add(kMojoIPCChannel, mojo[0]));
  assert(!incomplete.Complete());
  for (int fd : {-1, pipe_fds[0], disconnected, sandbox[0]})
    assert(!PhoneForkChannels(true, browser).Add(kMojoIPCChannel, fd));
  for (int fd : {-1, pipe_fds[1], disconnected, mojo[0]})
    assert(!PhoneForkChannels(true, browser).Add(kSandboxIPCChannel, fd));

  assert(!PhoneForkChannels(false, -1).Add(kMojoIPCChannel, mojo[0]));
  assert(!PhoneForkChannels(true, 0).Add(kSandboxIPCChannel, sandbox[1]));
  // A child with identical credentials must still use the original
  // browser's channels. Neither PID comes from a serialized launch argument.
  const pid_t child = fork();
  assert(child >= 0);
  if (!child) {
    PhoneForkChannels inherited(true, browser);
    assert(inherited.Add(kMojoIPCChannel, mojo[0]));
    assert(inherited.Add(kSandboxIPCChannel, sandbox[1]));
    assert(inherited.Complete());
    assert(!PhoneForkChannels(false, getpid()).Add(kMojoIPCChannel, mojo[0]));
    int local[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, local) == 0);
    assert(!PhoneForkChannels(false, browser).Add(kMojoIPCChannel, local[0]));
    assert(close(local[0]) == 0 && close(local[1]) == 0);
    assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, local) == 0);
    assert(!PhoneForkChannels(true, browser).Add(kSandboxIPCChannel, local[1]));
    _exit(0);
  }
  int status = 0;
  assert(waitpid(child, &status, 0) == child);
  assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);

  // A connected named endpoint is not a bootstrap socket pair.
  const int listener = socket(AF_UNIX, SOCK_STREAM, 0);
  assert(listener >= 0);
  sockaddr_un address{};
  address.sun_family = AF_UNIX;
  auto* addr = reinterpret_cast<sockaddr*>(&address);
  assert(bind(listener, addr, offsetof(sockaddr_un, sun_path)) == 0);
  socklen_t length = sizeof(address);
  assert(getsockname(listener, addr, &length) == 0);
  assert(length > offsetof(sockaddr_un, sun_path));
  assert(listen(listener, 1) == 0);
  assert(connect(disconnected, addr, length) == 0);
  assert(!PhoneForkChannels(false, browser).Add(kMojoIPCChannel, disconnected));
  const int accepted = accept(listener, nullptr, nullptr);
  assert(accepted >= 0);
  assert(!PhoneForkChannels(false, browser).Add(kMojoIPCChannel, accepted));

  assert(write(mojo[1], "m", 1) == 1);
  assert(write(sandbox[0], "s", 1) == 1);
  char result = 0;
  assert(read(mojo[0], &result, 1) == 1 && result == 'm');
  assert(read(sandbox[1], &result, 1) == 1 && result == 's');
  for (int fd : {mojo[0], mojo[1], sandbox[0], sandbox[1], pipe_fds[0],
                 pipe_fds[1], disconnected, accepted, listener})
    assert(close(fd) == 0);
}
