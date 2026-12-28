// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#include "fork_server_ohos.h"

#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

#include <array>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <mutex>
#include <new>
#include <thread>

#include "AbilityKit/native_child_process.h"
#if defined(ENABLE_NATIVE_CHILD_PROCESS)
#include <hilog/log.h>
#endif

namespace ohos::phone_fork {
namespace {

// Deliberately libc/STL-only: the single-threaded server must not initialize
// Chromium, use its logging, start task runners, or enter the browser runtime.
constexpr uint32_t kMagic = 0x4f464b31;
constexpr size_t kMaxFds = 16;
constexpr size_t kMaxParams = 64 * 1024;
constexpr size_t kMaxChildren = 64;
constexpr int kRpcTimeoutMs = 5000;
constexpr auto kKnownDeadWait = std::chrono::milliseconds(2);
constexpr auto kServerReapGrace = std::chrono::milliseconds(10);
enum class Operation : uint32_t {
  kHello,
  kLaunch,
  kStatus,
  kSignal,
  kStop,
  kKnownDeadSignal,
};
struct RequestHeader {
  uint32_t magic = kMagic;
  Operation operation = Operation::kHello;
  uint32_t bytes = 0;
  uint32_t fd_count = 0;
  int32_t pid = 0;
  int32_t signal = 0;
  int32_t destinations[kMaxFds] = {};
};
struct FdList {
  int data[kMaxFds] = {};
  size_t count = 0;
  void clear() { count = 0; }
  bool empty() const { return count == 0; }
};
struct RawDirent64Header {
  uint64_t d_ino;
  int64_t d_off;
  uint16_t d_reclen;
  uint8_t d_type;
} __attribute__((packed));
static_assert(sizeof(RawDirent64Header) == 19);

// One lock-free word keeps stage and detail coherent across processes. Only
// the owning child writes; the server snapshots it before reusing the slot.
static_assert(std::atomic<uint64_t>::is_always_lock_free);
struct ChildProgress {
  std::atomic<uint64_t> value{0};
};
ChildProgress* child_progress = nullptr;
pid_t child_browser_pid = -1;
enum class ServerState : uint8_t { kNotStarted, kConnected, kDisconnected };
static_assert(std::atomic<ServerState>::is_always_lock_free);
std::atomic<ServerState> server_state{ServerState::kNotStarted};
uint64_t SnapshotProgress(const ChildProgress* progress) {
  return progress->value.load(std::memory_order_relaxed);
}
void SetProgress(OhosForkChildStatus& state, uint64_t value) {
  state.stage = static_cast<uint32_t>(value >> 32);
  state.detail = static_cast<int32_t>(value);
}
struct ExitRecord {
  int32_t pid = 0;
  int32_t status = -1;
  uint64_t progress = 0;
};
struct Reply {
  uint32_t magic = kMagic;
  int32_t error = 0;
  int32_t pid = 0;
  int32_t progress_pid = 0;
  uint64_t progress = 0;
  uint32_t exited_count = 0;
  ExitRecord exited[kMaxChildren] = {};
};
struct ServerChild {
  pid_t pid = 0;
  ChildProgress* progress = nullptr;
};
struct Client {
  const pid_t owner = getpid();
  std::mutex mutex;
  std::condition_variable cv;
  bool starting = false;
  int socket = -1;
  pid_t server = -1;
  // Reap only. The one-shot server cannot be started again after disconnect.
  pid_t pending_reap = -1;
  bool attempted = false;
  std::map<pid_t, OhosForkChildStatus> children;
};
Client& GetClient() {
  // Intentionally leaked; renderer snapshots never run browser destructors.
  static Client* client = new Client;
  // A renderer must never touch the browser snapshot's locked RPC mutex.
  if (client->owner != getpid())
    client = new Client;
  return *client;
}

bool WaitEvents(int fd, short events, int milliseconds) {
  auto deadline = std::chrono::steady_clock::now() +
                  std::chrono::milliseconds(milliseconds);
  for (;;) {
    const auto left = std::chrono::duration_cast<std::chrono::milliseconds>(
                          deadline - std::chrono::steady_clock::now())
                          .count();
    pollfd descriptor{fd, events, 0};
    int result = poll(&descriptor, 1, left > 0 ? static_cast<int>(left) : 0);
    if (result > 0) {
      if (descriptor.revents & (events | POLLHUP))
        return true;
      errno = descriptor.revents & POLLNVAL ? EBADF : EPIPE;
      return false;
    }
    if (result < 0 && errno != EINTR)
      return false;
    if (result < 0 && std::chrono::steady_clock::now() < deadline)
      continue;
    errno = ETIMEDOUT;
    return false;
  }
}

bool WaitReadable(int fd, int milliseconds) {
  return WaitEvents(fd, POLLIN, milliseconds);
}

bool WaitWritable(int fd, int milliseconds) {
  return WaitEvents(fd, POLLOUT, milliseconds);
}

void CloseFds(FdList& fds) {
  for (size_t i = 0; i < fds.count; ++i)
    close(fds.data[i]);
  fds.clear();
}

void PruneClientChildren(std::map<pid_t, OhosForkChildStatus>& children) {
  if (children.size() <= 128)
    return;
  for (auto it = children.begin();
       it != children.end() && children.size() > 128;) {
    if (!it->second.running)
      it = children.erase(it);
    else
      ++it;
  }
}

bool ParseNonNegativeFd(const char* name, int* out) {
  if (!name || !name[0])
    return false;
  uint64_t val = 0;
  for (size_t i = 0; name[i] != '\0'; ++i) {
    const char c = name[i];
    if (c < '0' || c > '9')
      return false;
    val = val * 10 + static_cast<uint64_t>(c - '0');
    if (val >= INT_MAX)
      return false;
  }
  *out = static_cast<int>(val);
  return true;
}

bool IsLoaderRelroFd(int directory_fd, const char* name, int fd) {
  // OHOS musl caches this descriptor in its inherited prelink state. Closing
  // or renumbering it lets a later dlopen mmap an unrelated, reused FD at a
  // RELRO offset (and can SIGBUS beyond that file's end). Keep the original
  // descriptor, not just the existing mappings or a duplicate at another FD.
  constexpr char kRelroTarget[] = "/memfd:relro_cache (deleted)";
  char target[sizeof(kRelroTarget)];
  ssize_t size = readlinkat(directory_fd, name, target, sizeof(target));
  if (size != sizeof(kRelroTarget) - 1 ||
      memcmp(target, kRelroTarget, sizeof(kRelroTarget) - 1) != 0)
    return false;
  // Phone policy can deny getattr (fstat returns EACCES) on this inherited
  // system memfd while readlink, fcntl and mmap remain usable. Metadata access
  // is not a liveness test. The exact procfs target identifies the cache; keep
  // its live original descriptor even when metadata cannot be queried.
  return fcntl(fd, F_GETFD) >= 0;
}

bool IsSystemTraceMarkerFd(int directory_fd, const char* name, int fd) {
  // HiTrace caches its trace_marker FD in process-global state. fork inherits
  // that cache without exec: closing the FD lets later shared-memory allocation
  // reuse its number, so trace writes can corrupt Chromium's command buffers.
  // Match the exact kernel nodes, never arbitrary files or application channels.
  char target[PATH_MAX];
  const ssize_t size = readlinkat(directory_fd, name, target, sizeof(target));
  if (size <= 0 || size >= static_cast<ssize_t>(sizeof(target)))
    return false;
  constexpr const char* paths[] = {
      "/sys/kernel/debug/tracing/trace_marker",
      "/sys/kernel/tracing/trace_marker",
  };
  for (const char* path : paths) {
    if (static_cast<size_t>(size) == strlen(path) &&
        memcmp(target, path, static_cast<size_t>(size)) == 0)
      return fcntl(fd, F_GETFD) >= 0;
  }
  return false;
}

// Consume one getdents64 buffer. Do not report a clean descriptor table
// after an incomplete scan, an unknown entry or a failed close.
bool CloseInheritedBatch(const char* buffer, size_t size, int directory_fd,
                         int keep, int& minimum_received_fd) {
  for (size_t pos = 0; pos < size;) {
    RawDirent64Header entry;
    if (size - pos < sizeof(entry))
      return false;
    memcpy(&entry, buffer + pos, sizeof(entry));
    if (entry.d_reclen <= sizeof(entry) || entry.d_reclen > size - pos)
      return false;
    const char* name = buffer + pos + sizeof(entry);
    if (!memchr(name, '\0', entry.d_reclen - sizeof(entry)))
      return false;
    pos += entry.d_reclen;
    if (strcmp(name, ".") == 0 || strcmp(name, "..") == 0)
      continue;
    int fd = -1;
    if (!ParseNonNegativeFd(name, &fd))
      return false;
    if (fd >= minimum_received_fd)
      minimum_received_fd = fd + 1;
    if (fd <= 2 || fd == keep || fd == directory_fd ||
        IsLoaderRelroFd(directory_fd, name, fd) ||
        IsSystemTraceMarkerFd(directory_fd, name, fd))
      continue;
    if (close(fd) < 0)
      return false;
  }
  return true;
}

// Close inherited application channels before the server can fork children.
// Loader and HiTrace caches must retain their original descriptor numbers.
// Async-signal-safe: uses raw open + SYS_getdents64 without heap allocation.
bool CloseInheritedFds(int keep, int& minimum_received_fd) {
  int directory_fd;
  do {
    directory_fd = open("/proc/self/fd", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
  } while (directory_fd < 0 && errno == EINTR);
  if (directory_fd < 0)
    return false;

  alignas(uint64_t) char buffer[4096];
  for (;;) {
    long nread;
    do {
      nread = syscall(SYS_getdents64, directory_fd, buffer, sizeof(buffer));
    } while (nread < 0 && errno == EINTR);
    if (nread < 0) {
      close(directory_fd);
      return false;
    }
    if (nread == 0)
      break;
    if (!CloseInheritedBatch(buffer, static_cast<size_t>(nread), directory_fd,
                             keep, minimum_received_fd)) {
      close(directory_fd);
      return false;
    }
  }
  if (close(directory_fd) < 0)
    return false;

  struct rlimit fd_limit = {};
  if (getrlimit(RLIMIT_NOFILE, &fd_limit) == 0 &&
      fd_limit.rlim_cur != RLIM_INFINITY) {
    const int cap =
        fd_limit.rlim_cur > 64 ? static_cast<int>(fd_limit.rlim_cur - 32) : 3;
    if (minimum_received_fd > cap)
      minimum_received_fd = cap;
  }
  return true;
}

// Validate the handles actually received over the private socket. Neither
// renderer nor utility startup needs a directory or a path-only handle.
bool ValidateLaunchFds(const RequestHeader& header, const FdList& fds) {
  if (fds.empty() || fds.count > kMaxFds || fds.count != header.fd_count) {
    errno = EINVAL;
    return false;
  }
  for (size_t i = 0; i < fds.count; ++i) {
    if (header.destinations[i] < 0) {
      errno = EINVAL;
      return false;
    }
    for (size_t j = 0; j < i; ++j) {
      if (header.destinations[i] == header.destinations[j]) {
        errno = EINVAL;
        return false;
      }
    }
    int flags = fcntl(fds.data[i], F_GETFL);
    struct stat st = {};
    if (flags < 0 || fstat(fds.data[i], &st) < 0)
      return false;
    if ((flags & O_PATH) || S_ISDIR(st.st_mode)) {
      errno = EACCES;
      return false;
    }
  }
  return true;
}

bool ParkReceivedFds(FdList& fds, int minimum_fd) {
  // Avoid descriptors cached by inherited libraries. On the phone, low-number
  // SCM_RIGHTS channels closed before the child entry; parking fixes that.
  // Stay above both the inherited high-water mark and a conservative floor.
  for (size_t i = 0; i < fds.count; ++i) {
    int parked;
    do {
      parked = fcntl(fds.data[i], F_DUPFD_CLOEXEC, minimum_fd);
    } while (parked < 0 && errno == EINTR);
    if (parked < 0)
      return false;
    close(fds.data[i]);
    fds.data[i] = parked;
  }
  return true;
}

bool SendRequest(int socket,
                 const RequestHeader& header,
                 const char* params,
                 const int* fds,
                 size_t fd_count) {
  iovec vectors[2] = {
      {const_cast<RequestHeader*>(&header), sizeof(header)},
      {const_cast<char*>(params), header.bytes},
  };
  alignas(cmsghdr) char control[CMSG_SPACE(kMaxFds * sizeof(int))] = {};
  msghdr message{};
  message.msg_iov = vectors;
  message.msg_iovlen = header.bytes > 0 ? 2 : 1;
  if (fd_count > 0) {
    message.msg_control = control;
    message.msg_controllen =
        static_cast<socklen_t>(CMSG_SPACE(fd_count * sizeof(int)));
    cmsghdr* cmsg = CMSG_FIRSTHDR(&message);
    cmsg->cmsg_level = SOL_SOCKET;
    cmsg->cmsg_type = SCM_RIGHTS;
    cmsg->cmsg_len = static_cast<socklen_t>(CMSG_LEN(fd_count * sizeof(int)));
    memcpy(CMSG_DATA(cmsg), fds, fd_count * sizeof(int));
  }
  const ssize_t expected = static_cast<ssize_t>(sizeof(header) + header.bytes);
  for (;;) {
    const ssize_t sent =
        sendmsg(socket, &message, MSG_NOSIGNAL | MSG_DONTWAIT);
    if (sent == expected)
      return true;
    if (sent >= 0) {
      errno = EPROTO;
      return false;
    }
    if (errno == EINTR)
      continue;
    if (errno == EAGAIN || errno == EWOULDBLOCK) {
      if (WaitWritable(socket, kRpcTimeoutMs))
        continue;
      return false;
    }
    return false;
  }
}

#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wsign-compare"
bool ReceiveRequest(int socket,
                    RequestHeader& header,
                    char* params,
                    FdList& fds,
                    bool* would_block) {
  *would_block = false;
  fds.clear();
  iovec vectors[2] = {
      {&header, sizeof(header)},
      {params, kMaxParams},
  };
  alignas(cmsghdr) char control[CMSG_SPACE(kMaxFds * sizeof(int))] = {};
  msghdr message{};
  message.msg_iov = vectors;
  message.msg_iovlen = 2;
  message.msg_control = control;
  message.msg_controllen = sizeof(control);
  ssize_t received;
  do {
    received = recvmsg(socket, &message, MSG_CMSG_CLOEXEC | MSG_DONTWAIT);
  } while (received < 0 && errno == EINTR);
  if (received < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
    *would_block = true;
    return false;
  }
  if (received <= 0)
    return false;
  bool valid_control = true;
  for (cmsghdr* cmsg = CMSG_FIRSTHDR(&message); cmsg;
       cmsg = CMSG_NXTHDR(&message, cmsg)) {
    if (cmsg->cmsg_level != SOL_SOCKET || cmsg->cmsg_type != SCM_RIGHTS ||
        cmsg->cmsg_len < CMSG_LEN(0)) {
      valid_control = false;
      continue;
    }
    size_t bytes = cmsg->cmsg_len - CMSG_LEN(0);
    if (bytes % sizeof(int))
      valid_control = false;
    for (size_t offset = 0; offset + sizeof(int) <= bytes;
         offset += sizeof(int)) {
      int fd;
      memcpy(&fd, CMSG_DATA(cmsg) + offset, sizeof(fd));
      if (fds.count < kMaxFds) {
        fds.data[fds.count++] = fd;
      } else {
        valid_control = false;
        close(fd);
      }
    }
  }
  return valid_control && !(message.msg_flags & (MSG_TRUNC | MSG_CTRUNC)) &&
         received >= static_cast<ssize_t>(sizeof(header)) &&
         header.magic == kMagic && header.bytes < kMaxParams &&
         header.fd_count <= kMaxFds && fds.count == header.fd_count &&
         received == static_cast<ssize_t>(sizeof(header) + header.bytes);
}

#pragma GCC diagnostic pop

bool SendReply(int socket, const Reply& reply) {
  for (;;) {
    const ssize_t sent =
        send(socket, &reply, sizeof(reply), MSG_NOSIGNAL | MSG_DONTWAIT);
    if (sent == sizeof(reply))
      return true;
    if (sent >= 0)
      return false;
    if (errno == EINTR)
      continue;
    if (errno == EAGAIN || errno == EWOULDBLOCK) {
      if (WaitWritable(socket, kRpcTimeoutMs))
        continue;
      return false;
    }
    return false;
  }
}

void ReapServerChildren(std::array<ServerChild, kMaxChildren>& children,
                        Reply& reply) {
  for (auto& child : children) {
    if (child.pid <= 0 || reply.exited_count >= kMaxChildren)
      continue;
    int status = -1;
    pid_t result;
    do {
      result = waitpid(child.pid, &status, WNOHANG);
    } while (result < 0 && errno == EINTR);
    if (result == child.pid || (result < 0 && errno == ECHILD)) {
      // Keep a record until a reply transfers it to the browser. At most
      // kMaxChildren records, because these slots are reused only after send.
      reply.exited[reply.exited_count++] = {child.pid,
                                            result > 0 ? status : -1,
                                            SnapshotProgress(child.progress)};
      child.pid = 0;
    }
  }
}

void ReapKnownDeadChild(int socket,
                       const sigset_t& wait_mask,
                       std::array<ServerChild, kMaxChildren>& children,
                       const ServerChild& target,
                       Reply& reply) {
  // The client holds its RPC lock. Give a just-killed child a brief chance
  // to exit in this reply, without queuing other requests for the full
  // known-dead timeout. SIGCHLD can also be for a different owned child.
  const auto deadline = std::chrono::steady_clock::now() + kKnownDeadWait;
  ReapServerChildren(children, reply);
  while (target.pid > 0) {
    const auto remaining = std::chrono::duration_cast<std::chrono::nanoseconds>(
        deadline - std::chrono::steady_clock::now());
    if (remaining.count() <= 0)
      return;
    const timespec timeout{0, static_cast<long>(remaining.count())};
    // No new request can arrive while the client awaits this reply. Watch
    // for disconnect and unblock SIGCHLD atomically as in the outer loop.
    pollfd control{socket, 0, 0};
    const int ready = ppoll(&control, 1, &timeout, &wait_mask);
    const bool interrupted = ready < 0 && errno == EINTR;
    ReapServerChildren(children, reply);
    if (!interrupted)
      return;
  }
}

bool BindLifetime(pid_t parent) {
  // Check PPID after prctl to close the parent-died-before-registration race.
  return prctl(PR_SET_PDEATHSIG, SIGKILL) == 0 && getppid() == parent;
}

// Apply only in the single-threaded launch server, before preloading any
// engine code. All subsequently forked roles and their threads inherit this
// restriction on privilege gains at exec. The browser retains its own state.
bool RequireNoNewPrivileges() {
  return prctl(PR_SET_NO_NEW_PRIVS, 1UL, 0UL, 0UL, 0UL) == 0 &&
         prctl(PR_GET_NO_NEW_PRIVS, 0UL, 0UL, 0UL, 0UL) == 1;
}

void ResetSignals() {
  // Reset process lifecycle signals, but leave libc/runtime private signals
  // alone: this is a fork snapshot of loaded system libraries, not an exec.
  struct sigaction action = {};
  action.sa_handler = SIG_DFL;
  sigemptyset(&action.sa_mask);
  for (int signal : {SIGCHLD, SIGTERM, SIGINT, SIGHUP, SIGPIPE, SIGABRT})
    sigaction(signal, &action, nullptr);
  sigset_t empty;
  sigemptyset(&empty);
  sigprocmask(SIG_SETMASK, &empty, nullptr);
}

[[noreturn]] void RunChild(int control,
                           pid_t server,
                           pid_t browser,
                           const char* library,
                           const RequestHeader& header,
                           char* params,
                           const FdList& fds,
                           ChildProgress* progress) {
  child_progress = progress;
  child_browser_pid = browser;
  ReportOhosForkStage(OhosForkStage::kForked);
  close(control);
  if (!BindLifetime(server))
    _exit(77);
  ResetSignals();
  // Refresh process-local state before the entry can start multiple threads.
  GetClient();
  prctl(PR_SET_NAME, "ohos-fork-child", 0, 0, 0);
  std::array<NativeChildProcess_Fd, kMaxFds> nodes{};
  char names[kMaxFds][16] = {};
  for (size_t i = 0; i < fds.count; ++i) {
    snprintf(names[i], sizeof(names[i]), "%d", header.destinations[i]);
    nodes[i].fdName = names[i];
    nodes[i].fd = fds.data[i];
    nodes[i].next = i + 1 < fds.count ? &nodes[i + 1] : nullptr;
  }
  params[header.bytes] = '\0';
  NativeChildProcess_Args args{params, {fds.empty() ? nullptr : nodes.data()}};
  prctl(PR_SET_NAME, "ohos-fork-load", 0, 0, 0);
  ReportOhosForkStage(OhosForkStage::kLoading);
  void* handle = dlopen(library, RTLD_NOW | RTLD_LOCAL);
  using Entry = void (*)(NativeChildProcess_Args);
  auto entry =
      handle ? reinterpret_cast<Entry>(dlsym(handle, "ChildMain"))
             : nullptr;
  if (!entry)
    _exit(78);
  prctl(PR_SET_NAME, "ohos-fork-entry", 0, 0, 0);
  ReportOhosForkStage(OhosForkStage::kEntry);
  entry(args);
  ReportOhosForkStage(OhosForkStage::kReturned);
  _exit(0);
}

// Keep one reference until _exit. The standard child loader will dlopen the
// same DSO again, inheriting its relocated pages by copy-on-write. Match
// SharedLibrary::open's flags. Never construct a loader, V8 or a Profile here.
bool PreloadEngine(const char* engine_library) {
  void* engine = dlopen(engine_library, RTLD_NOW | RTLD_GLOBAL);
  if (!engine || !dlsym(engine, "ChromeMain"))
    return false;

  // DSO constructors run at dlopen. Reject a server with live worker threads
  // before acknowledging startup, while the browser can still fall back.
  DIR* tasks = opendir("/proc/self/task");
  if (!tasks)
    return false;
  size_t count = 0;
  errno = 0;
  while (dirent* entry = readdir(tasks)) {
    if (entry->d_name[0] != '.')
      ++count;
  }
  const bool single_threaded = errno == 0 && count == 1;
  closedir(tasks);
  return single_threaded;
}

[[noreturn]] void ServerLoop(int socket,
                             pid_t browser,
                             const char* library,
                             const char* engine_library) {
  ResetSignals();
  int minimum_received_fd = 256;
  // Prune inherited channels before running library constructors, and prune
  // again afterwards to avoid passing newly opened descriptors to children.
  if (!BindLifetime(browser) || !RequireNoNewPrivileges() ||
      !CloseInheritedFds(socket, minimum_received_fd) ||
      (engine_library && (!PreloadEngine(engine_library) ||
                          !CloseInheritedFds(socket, minimum_received_fd))))
    _exit(79);
  // This server is single-threaded. Keep SIGCHLD blocked except during
  // ppoll so an exit between waitpid and sleep cannot be lost. RunChild
  // restores default dispositions and unblocks signals before ChildMain.
  sigset_t child_signal, wait_mask;
  sigemptyset(&child_signal);
  sigaddset(&child_signal, SIGCHLD);
  struct sigaction wake = {};
  wake.sa_handler = [](int) {};
  wake.sa_flags = SA_NOCLDSTOP;
  sigemptyset(&wake.sa_mask);
  if (sigprocmask(SIG_BLOCK, &child_signal, &wait_mask) != 0 ||
      sigaction(SIGCHLD, &wake, nullptr) != 0)
    _exit(79);
  prctl(PR_SET_NAME, "ohos-fork-server", 0, 0, 0);
  void* shared = mmap(nullptr, sizeof(ChildProgress) * kMaxChildren,
                      PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
  if (shared == MAP_FAILED)
    _exit(79);
  auto* progress = static_cast<ChildProgress*>(shared);
  std::array<ServerChild, kMaxChildren> children{};
  for (size_t i = 0; i < children.size(); ++i) {
    new (&progress[i]) ChildProgress;
    children[i].progress = &progress[i];
  }
  Reply pending;
  if (!SendReply(socket, pending))
    _exit(79);
  static char params_buffer[kMaxParams] = {};
  for (;;) {
    // Reap on child exit even when there are no RPCs. Multiple exits may
    // coalesce into a single signal, so always check all owned children.
    pollfd control{socket, POLLIN, 0};
    int ready = ppoll(&control, 1, nullptr, &wait_mask);
    if (ready < 0 && errno != EINTR)
      break;
    ReapServerChildren(children, pending);
    if (ready < 0)
      continue;
    if (!(control.revents & POLLIN))
      break;
    RequestHeader header;
    FdList fds;
    bool would_block = false;
    if (!ReceiveRequest(socket, header, params_buffer, fds, &would_block)) {
      CloseFds(fds);
      if (would_block)
        continue;
      break;
    }
    // Reap any children that exited during ReceiveRequest before processing RPCs
    // or filling slots.
    ReapServerChildren(children, pending);
    Reply reply = pending;
    bool stop = false;
    if (header.operation == Operation::kLaunch) {
      auto* slot = static_cast<ServerChild*>(nullptr);
      for (auto& child : children)
        if (!child.pid) {
          slot = &child;
          break;
        }
      if (!ValidateLaunchFds(header, fds) ||
          !ParkReceivedFds(fds, minimum_received_fd)) {
        // The normal cleanup below closes both parked and remaining FDs.
        reply.error = errno;
      } else if (!slot || !header.bytes) {
        reply.error = slot ? EINVAL : EAGAIN;
      } else {
        slot->progress->value.store(0, std::memory_order_relaxed);
        pid_t server = getpid();
        pid_t child = fork();
        if (!child)
          RunChild(socket, server, browser, library, header, params_buffer, fds,
                   slot->progress);
        if (child < 0)
          reply.error = errno;
        else {
          slot->pid = child;
          reply.pid = child;
        }
      }
    } else if (header.operation == Operation::kSignal ||
               header.operation == Operation::kKnownDeadSignal) {
      const ServerChild* target = nullptr;
      for (const auto& child : children) {
        if (child.pid > 0 && child.pid == header.pid) {
          target = &child;
          break;
        }
      }
      const bool known_dead = header.operation == Operation::kKnownDeadSignal;
      if (!target)
        reply.error = ESRCH;
      else if (header.signal != SIGKILL &&
               (known_dead || header.signal != SIGTERM))
        reply.error = EINVAL;
      else if (kill(header.pid, header.signal))
        reply.error = errno;
      else if (known_dead)
        ReapKnownDeadChild(socket, wait_mask, children, *target, reply);
    } else if (header.operation == Operation::kStop) {
      stop = true;
    } else if (header.operation != Operation::kStatus) {
      reply.error = EINVAL;
    }
    if (header.operation == Operation::kStatus) {
      for (const auto& child : children) {
        if (child.pid > 0 && child.pid == header.pid) {
          reply.progress_pid = child.pid;
          reply.progress = SnapshotProgress(child.progress);
          break;
        }
      }
    }
    CloseFds(fds);
    if (!SendReply(socket, reply))
      break;
    pending = Reply{};
    if (stop)
      break;
  }
  // EOF means the browser closed the private channel. No child may survive
  // normal shutdown. Unexpected server death is covered by PDEATHSIG.
  for (const auto& child : children)
    if (child.pid > 0)
      kill(child.pid, SIGKILL);
  for (const auto& child : children)
    if (child.pid > 0) {
      while (waitpid(child.pid, nullptr, 0) < 0 && errno == EINTR) {
      }
    }
  close(socket);
  _exit(0);
}

// Called under client.mutex. Only a zero return from waitpid proves that the
// server is still a live direct child. Never let cleanup mask an RPC error.
bool PollServer(pid_t& pid) {
  if (pid <= 0)
    return false;
  const int saved_errno = errno;
  const pid_t result = waitpid(pid, nullptr, WNOHANG);
  if (result == pid || (result < 0 && errno == ECHILD))
    pid = -1;
  errno = saved_errno;
  return result == 0;
}

void LoseServer(Client& client) {
  if (IsPhoneForkBrowser())
    server_state.store(ServerState::kDisconnected, std::memory_order_release);
  if (client.socket >= 0)
    close(client.socket);
  client.socket = -1;
  for (auto& [pid, state] : client.children) {
    if (state.running) {
      state.running = false;
      state.wait_status = -1;
    }
  }
  if (client.server <= 0)
    return;

  // SIGKILL need not complete immediately. Both startup and termination
  // queries can run on UI threads. Leave only a nonblocking reap for later
  // callers, never another signal or a thread that could outlive the DSO.
  const int saved_errno = errno;
  const auto deadline = std::chrono::steady_clock::now() + kServerReapGrace;
  bool attempted_signal = false;
  for (;;) {
    if (PollServer(client.server) && !attempted_signal) {
      attempted_signal = true;
      if (kill(client.server, SIGKILL) < 0)
        break;
    }
    if (client.server <= 0 || std::chrono::steady_clock::now() >= deadline)
      break;
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
  }
  client.pending_reap = client.server;
  client.server = -1;
  errno = saved_errno;
}

// The caller holds the RPC mutex, so this is an idle channel. Detect a dead
// server without sending another request or consuming any queued data.
bool ServerConnected(Client& client) {
  if (client.socket < 0)
    return false;
  pollfd control{client.socket, 0, 0};
  if (poll(&control, 1, 0) <= 0)
    return true;
  LoseServer(client);
  errno = EPIPE;
  return false;
}

bool ReadReply(Client& client, Reply& reply) {
  if (!WaitReadable(client.socket, kRpcTimeoutMs))
    return false;
  ssize_t bytes;
  do {
    bytes = recv(client.socket, &reply, sizeof(reply), MSG_TRUNC | MSG_DONTWAIT);
  } while (bytes < 0 && errno == EINTR);
  if (bytes < 0)
    return false;
  if (bytes != sizeof(reply) || reply.magic != kMagic ||
      reply.exited_count > kMaxChildren) {
    // recv() leaves errno untouched on EOF or a short packet.
    errno = bytes == 0 ? EPIPE : EPROTO;
    return false;
  }
  for (size_t i = 0; i < reply.exited_count; ++i) {
    auto found = client.children.find(reply.exited[i].pid);
    if (found != client.children.end()) {
      found->second = {false, reply.exited[i].status};
      SetProgress(found->second, reply.exited[i].progress);
#if defined(ENABLE_NATIVE_CHILD_PROCESS)
      OH_LOG_Print(LOG_APP, LOG_WARN, 1, "CrForkRun",
                   "closed=1 status=%{public}d stage=%{public}u detail=%{public}d",
                   found->second.wait_status, found->second.stage, found->second.detail);
#endif
    }
  }
  auto found = client.children.find(reply.progress_pid);
  if (found != client.children.end() && found->second.running)
    SetProgress(found->second, reply.progress);
  PruneClientChildren(client.children);
  return true;
}

bool Rpc(Client& client,
         const RequestHeader& header,
         const char* params,
         const int* fds,
         size_t fd_count,
         Reply& reply) {
  if (client.socket < 0) {
    errno = EPIPE;
    return false;
  }
  const bool sent = SendRequest(client.socket, header, params, fds, fd_count);
  // SOCK_SEQPACKET sends the entire launch or nothing. A rejected rights
  // list or oversized packet has no pending reply. Keep other tabs alive.
  if (!sent && header.operation == Operation::kLaunch) {
    const int error = errno;
    if (error == EMSGSIZE || error == ETOOMANYREFS ||
        (error == EBADF && fd_count && fcntl(client.socket, F_GETFD) >= 0)) {
      errno = error;
      return false;
    }
  }
  if (!sent || !ReadReply(client, reply)) {
    int error = errno ? errno : EPROTO;
    LoseServer(client);
    errno = error;
    return false;
  }
  if (reply.error) {
    errno = reply.error;
    return false;
  }
  return true;
}

}  // namespace

void ReportOhosForkStage(OhosForkStage stage, int detail) {
  if (child_progress) {
    child_progress->value.store(
        (static_cast<uint64_t>(stage) << 32) | static_cast<uint32_t>(detail),
        std::memory_order_relaxed);
  }
}

void ReportPhonePressure(int detail) {
  if (!child_progress || detail < 1 || detail > 3)
    return;
  const auto connected = static_cast<uint64_t>(OhosForkStage::kConnected);
  uint64_t observed = child_progress->value.load(std::memory_order_relaxed);
  while ((observed >> 32) == connected) {
    if (child_progress->value.compare_exchange_weak(
            observed, (connected << 32) | static_cast<uint32_t>(detail),
            std::memory_order_relaxed))
      return;
  }
}

const char* OhosForkStageName(uint32_t stage) {
  switch (static_cast<OhosForkStage>(stage)) {
    case OhosForkStage::kNotStarted: return "not-started";
    case OhosForkStage::kForked: return "forked";
    case OhosForkStage::kLoading: return "loading";
    case OhosForkStage::kEntry: return "entry";
    case OhosForkStage::kNativeMain: return "native-main";
    case OhosForkStage::kDescriptors: return "descriptors";
    case OhosForkStage::kChromeMain: return "chrome-main";
    case OhosForkStage::kAcceptInvitation: return "accept-invitation";
    case OhosForkStage::kInvitationAccepted: return "invitation-accepted";
    case OhosForkStage::kConnected: return "connected";
    case OhosForkStage::kChannelError: return "channel-error";
    case OhosForkStage::kConnectionTimeout: return "connection-timeout";
    case OhosForkStage::kReturned: return "returned";
  }
  return "unknown";
}

bool IsPhoneForkBrowser() {
  return server_state.load(std::memory_order_acquire) != ServerState::kNotStarted;
}

bool IsPhoneForkServerConnected() {
  return server_state.load(std::memory_order_acquire) == ServerState::kConnected;
}

bool IsOhosForkChild() {
  return child_progress != nullptr;
}

pid_t OhosForkChildBrowserPid() {
  return child_browser_pid;
}

bool StartOhosForkServer(const std::string& child_library,
                         const char* engine_library) {
  Client& client = GetClient();
  std::unique_lock<std::mutex> lock(client.mutex);
  while (client.starting) {
    client.cv.wait(lock);
  }
  PollServer(client.pending_reap);
  if (client.socket >= 0)
    return ServerConnected(client);
  if (client.attempted || child_library.empty() || child_library[0] != '/' ||
      (engine_library && !*engine_library)) {
    errno = EINVAL;
    return false;
  }
  client.attempted = true;
  client.starting = true;
  const std::string library_copy = child_library;
  lock.unlock();

  int sockets[2];
  if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, sockets)) {
    const int saved_errno = errno;
    lock.lock();
    client.starting = false;
    client.cv.notify_all();
    errno = saved_errno;
    return false;
  }
  pid_t browser = getpid();
  // Release client.mutex across fork() so the forked server never inherits a
  // locked Client mutex if any thread contended on it.
  pid_t server = fork();
  if (server == 0) {
    close(sockets[0]);
    ServerLoop(sockets[1], browser, library_copy.c_str(), engine_library);
  }
  close(sockets[1]);
  if (server < 0) {
    const int saved_errno = errno;
    close(sockets[0]);
    lock.lock();
    client.starting = false;
    client.cv.notify_all();
    errno = saved_errno;
    return false;
  }

  lock.lock();
  client.server = server;
  client.socket = sockets[0];
  Reply hello;
  const bool ok = ReadReply(client, hello);
  const int error = ok ? 0 : (errno ? errno : EPROTO);
  if (!ok) {
    LoseServer(client);
  }
  client.starting = false;
  client.cv.notify_all();
  if (!ok)
    errno = error;
  else
    server_state.store(ServerState::kConnected, std::memory_order_release);
  return ok;
}

void StopOhosForkServer() {
  Client& client = GetClient();
  std::unique_lock<std::mutex> lock(client.mutex);
  while (client.starting) {
    client.cv.wait(lock);
  }
  PollServer(client.pending_reap);
  if (client.socket < 0)
    return;
  RequestHeader header;
  header.operation = Operation::kStop;
  Reply reply;
  Rpc(client, header, nullptr, nullptr, 0, reply);
  // Give the server a bounded chance to reap its children on a normal stop.
  if (client.server > 0) {
    const auto until =
        std::chrono::steady_clock::now() + std::chrono::seconds(3);
    while (std::chrono::steady_clock::now() < until) {
      PollServer(client.server);
      if (client.server <= 0)
        break;
      std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
  }
  LoseServer(client);
}

bool IsOhosForkServerStarted() {
  Client& client = GetClient();
  std::lock_guard<std::mutex> lock(client.mutex);
  PollServer(client.pending_reap);
  return ServerConnected(client);
}

pid_t LaunchOhosForkChild(const std::string& encoded_params,
                          const std::vector<std::pair<int, int>>& fds) {
  if (encoded_params.empty() || encoded_params.size() >= kMaxParams ||
      encoded_params.find('\0') != std::string::npos || fds.size() > kMaxFds) {
    errno = EINVAL;
    return -1;
  }
  RequestHeader header;
  header.operation = Operation::kLaunch;
  header.bytes = static_cast<uint32_t>(encoded_params.size());
  header.fd_count = static_cast<uint32_t>(fds.size());
  int sources[kMaxFds] = {};
  for (size_t i = 0; i < fds.size(); ++i) {
    if (fds[i].first < 0 || fds[i].second < 0) {
      errno = EINVAL;
      return -1;
    }
    for (size_t j = 0; j < i; ++j) {
      if (fds[i].second == fds[j].second) {
        errno = EINVAL;
        return -1;
      }
    }
    sources[i] = fds[i].first;
    header.destinations[i] = fds[i].second;
  }
  Client& client = GetClient();
  std::lock_guard<std::mutex> lock(client.mutex);
  PollServer(client.pending_reap);
  Reply reply;
  if (!Rpc(client, header, encoded_params.data(), sources, fds.size(), reply) ||
      reply.pid <= 0)
    return -1;
  client.children[reply.pid] = {true, -1};
  PruneClientChildren(client.children);
  return reply.pid;
}

std::optional<OhosForkChildStatus> GetOhosForkChildStatus(pid_t pid) {
  Client& client = GetClient();
  std::lock_guard<std::mutex> lock(client.mutex);
  PollServer(client.pending_reap);
  auto found = client.children.find(pid);
  if (found == client.children.end())
    return std::nullopt;
  if (found->second.running) {
    RequestHeader header;
    header.operation = Operation::kStatus;
    header.pid = pid;
    Reply reply;
    Rpc(client, header, nullptr, nullptr, 0, reply);
  }
  return found->second;
}

static std::optional<bool> SignalOhosForkChildImpl(pid_t pid,
                                                  int signal,
                                                  Operation operation) {
  Client& client = GetClient();
  std::lock_guard<std::mutex> lock(client.mutex);
  PollServer(client.pending_reap);
  auto found = client.children.find(pid);
  if (found == client.children.end())
    return std::nullopt;
  if (!found->second.running)
    return found->second.wait_status >= 0;
  RequestHeader header;
  header.operation = operation;
  header.pid = pid;
  header.signal = signal;
  Reply reply;
  bool ok = Rpc(client, header, nullptr, nullptr, 0, reply);
  return ok || (!found->second.running && found->second.wait_status >= 0);
}

std::optional<bool> SignalOhosForkChild(pid_t pid, int signal) {
  return SignalOhosForkChildImpl(pid, signal, Operation::kSignal);
}

std::optional<bool> SignalOhosForkChildKnownDead(pid_t pid) {
  return SignalOhosForkChildImpl(pid, SIGKILL, Operation::kKnownDeadSignal);
}

std::optional<bool> WaitForOhosForkChild(pid_t pid,
                                         int64_t milliseconds,
                                         int* exit_code) {
  const auto start = std::chrono::steady_clock::now();
  for (;;) {
    auto state = GetOhosForkChildStatus(pid);
    if (!state)
      return std::nullopt;
    if (!state->running) {
      if (state->wait_status < 0)
        return false;
      if (exit_code) {
        *exit_code = WIFEXITED(state->wait_status)
                         ? WEXITSTATUS(state->wait_status)
                         : -1;
      }
      return true;
    }
    if (milliseconds >= 0 &&
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now() - start)
                .count() >= milliseconds)
      return false;
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
  }
}

}  // namespace ohos::phone_fork
