// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

// No processes are launched. Only descriptors owned by the fixture are used.
#include "../fork_server_ohos.cc"

#include <cassert>

using namespace ohos::phone_fork;

int main() {
  int floor = 3;
  int pipe_fds[2];
  assert(pipe2(pipe_fds, O_CLOEXEC) == 0);
  const int keep = pipe_fds[0];
  const int release = pipe_fds[1];

  auto entry = [](const std::string& name) {
    RawDirent64Header header = {};
    header.d_reclen = sizeof(header) + name.size() + 1;
    std::string bytes(reinterpret_cast<const char*>(&header), sizeof(header));
    bytes.append(name);
    bytes.push_back(0);
    return bytes;
  };
  auto scan = [&](const std::string& bytes) {
    return CloseInheritedBatch(bytes.data(), bytes.size(), -1, keep, floor);
  };
  const auto ignored = entry(".") + entry("..") + entry(std::to_string(keep));
  assert(scan(ignored));
  assert(!scan(ignored + std::string(1, 'x')));
  assert(!scan(entry("unexpected")));
  assert(!scan(entry("2147483647")));
  auto invalid = entry("123");
  invalid.back() = 'a';
  assert(!scan(invalid));
  invalid.pop_back();
  assert(!scan(invalid));
  assert(!scan(std::string(sizeof(RawDirent64Header) + 1, 0)));
  assert(fcntl(keep, F_GETFD) >= 0);

  FdList fds;
  RequestHeader header;
  assert(!ValidateLaunchFds(header, fds));
  fds.data[0] = keep;
  fds.data[1] = release;
  fds.count = 2;
  assert(!ValidateLaunchFds(header, fds));
  header.fd_count = 2;
  assert(!ValidateLaunchFds(header, fds));
  header.destinations[1] = -1;
  assert(!ValidateLaunchFds(header, fds));
  header.destinations[1] = 1;
  assert(ValidateLaunchFds(header, fds));

  assert(scan(ignored + entry(std::to_string(release))));
  assert(floor > release);
  assert(fcntl(release, F_GETFD) == -1 && errno == EBADF);
  assert(!ValidateLaunchFds(header, fds));

  // A partial park must leave both the moved descriptors and any untouched
  // tail owned by the request, ready for the common error cleanup.
  const int source = fcntl(keep, F_DUPFD_CLOEXEC, 3);
  const int invalid_fd = fcntl(keep, F_DUPFD_CLOEXEC, 3);
  const int tail = fcntl(keep, F_DUPFD_CLOEXEC, 3);
  assert(source >= 3 && invalid_fd > source && tail > invalid_fd);
  fds.count = 3;
  fds.data[0] = source;
  fds.data[1] = invalid_fd;
  fds.data[2] = tail;
  header.fd_count = 3;
  header.destinations[2] = 2;
  assert(ValidateLaunchFds(header, fds));
  assert(close(invalid_fd) == 0);
  assert(!ParkReceivedFds(fds, tail + 1) && errno == EBADF);
  const int parked = fds.data[0];
  assert(parked > tail && fds.count == 3 && fds.data[2] == tail);
  assert(fcntl(source, F_GETFD) == -1 && errno == EBADF);
  assert(fcntl(parked, F_GETFD) == FD_CLOEXEC);
  assert(fcntl(tail, F_GETFD) == FD_CLOEXEC);
  CloseFds(fds);
  assert(fds.count == 0);
  assert(fcntl(parked, F_GETFD) == -1 && errno == EBADF);
  assert(fcntl(tail, F_GETFD) == -1 && errno == EBADF);
  assert(fcntl(keep, F_GETFD) >= 0);
  close(keep);
}
