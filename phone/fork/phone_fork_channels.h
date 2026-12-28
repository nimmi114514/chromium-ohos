// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef OHOS_ADAPTER_MULTIPROCESS_PHONE_FORK_CHANNELS_H_
#define OHOS_ADAPTER_MULTIPROCESS_PHONE_FORK_CHANNELS_H_

#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <cstddef>
#include <initializer_list>

#include "content/public/common/content_descriptors.h"

namespace ohos::phone_fork {

// The browser's mapping is (fd, key). The child receives (key, fd) and
// must validate the descriptors it actually got before publishing them.
// Check only Chromium's bootstrap channels. The launch server separately
// validates all mappings, including dynamically numbered shared files.
class PhoneForkChannels {
 public:
  PhoneForkChannels(bool renderer, pid_t browser_pid)
      : renderer_(renderer), browser_pid_(browser_pid) {}

  // Check both kinds before choosing the experimental launcher. This is
  // the only point where the existing single-process fallback is safe.
  static bool Supported() {
    PhoneForkChannels channels(/*renderer=*/true, getpid());
    for (int type : {SOCK_STREAM, SOCK_SEQPACKET}) {
      int pair[2];
      if (socketpair(AF_UNIX, type | SOCK_CLOEXEC, 0, pair) != 0)
        return false;
      const bool supported = channels.IsLocalPair(pair[1], type);
      close(pair[0]);
      close(pair[1]);
      if (!supported)
        return false;
    }
    return true;
  }

  bool Add(int key, int fd) {
    if (key == kMojoIPCChannel) {
      if (mojo_ || !IsLocalPair(fd, SOCK_STREAM))
        return false;
      mojo_ = true;
    } else if (key == kSandboxIPCChannel) {
      if (!renderer_ || sandbox_ || !IsLocalPair(fd, SOCK_SEQPACKET))
        return false;
      sandbox_ = true;
    }
    return true;
  }

  bool Complete() const { return mojo_ && sandbox_ == renderer_; }

 private:
  // PlatformChannel and SandboxHostLinux both use unnamed socket pairs.
  // Do not read, write, duplicate or change the flags of a live channel.
  bool IsLocalPair(int fd, int expected_type) const {
    int type = 0;
    socklen_t length = sizeof(type);
    if (getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &length) != 0 ||
        length != sizeof(type) || type != expected_type) {
      return false;
    }
    sockaddr_un address{};
    auto* endpoint = reinterpret_cast<sockaddr*>(&address);
    length = sizeof(address);
    if (getsockname(fd, endpoint, &length) != 0 ||
        length != offsetof(sockaddr_un, sun_path) ||
        address.sun_family != AF_UNIX) {
      return false;
    }
    length = sizeof(address);
    if (getpeername(fd, endpoint, &length) != 0 ||
        length != offsetof(sockaddr_un, sun_path) ||
        address.sun_family != AF_UNIX) {
      return false;
    }
    // Both pairs are created by the browser. SO_PEERCRED identifies the
    // creator at socketpair() time, even after SCM_RIGHTS transfer. It
    // cannot identify the current holder of a forwarded endpoint.
    struct ucred peer{};
    length = sizeof(peer);
    return browser_pid_ > 0 &&
           getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &length) == 0 &&
           length == sizeof(peer) && peer.pid == browser_pid_ &&
           peer.uid == geteuid() && peer.gid == getegid();
  }

  const bool renderer_;
  const pid_t browser_pid_;
  bool mojo_ = false;
  bool sandbox_ = false;
};

}  // namespace ohos::phone_fork

#endif  // OHOS_ADAPTER_MULTIPROCESS_PHONE_FORK_CHANNELS_H_
