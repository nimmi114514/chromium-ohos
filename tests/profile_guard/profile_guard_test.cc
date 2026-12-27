#include "ohos/adapter/web_entry/profile_directory_guard.h"

#include <fcntl.h>
#include <poll.h>
#include <sys/inotify.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#include <atomic>
#include <barrier>
#include <cassert>
#include <cerrno>
#include <cerrno>
#include <filesystem>
#include <string>
#include <thread>
#include <vector>

#ifdef NDEBUG
#error This test requires enabled assertions.
#endif

namespace fs = std::filesystem;
using ohos::adapter::web_entry::BrowserStartGuard;
using ohos::adapter::web_entry::GetBrowserDataDir;
using ohos::adapter::web_entry::kDefaultBrowserDataDir;
using ohos::adapter::web_entry::ProfileDirectoryGuard;

namespace {

void CheckChild(pid_t pid) {
  int status = 0;
  assert(waitpid(pid, &status, 0) == pid);
  assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
}

bool HasCloseOnExec(const fs::path& file) {
  for (const auto& entry : fs::directory_iterator("/proc/self/fd")) {
    std::error_code error;
    if (fs::read_symlink(entry.path(), error) == file && !error) {
      int fd = std::stoi(entry.path().filename().string());
      int flags = fcntl(fd, F_GETFD);
      assert(flags >= 0);
      return (flags & FD_CLOEXEC) != 0;
    }
  }
  return false;
}

void CheckOwnerFromChild(const fs::path& profile, pid_t expected) {
  const pid_t pid = fork();
  assert(pid >= 0);
  if (pid == 0) {
    ProfileDirectoryGuard observer;
    assert(observer.TryAcquire(profile.string()) == expected);
    _exit(0);
  }
  CheckChild(pid);
}

}  // namespace

int main(int argc, char** argv) {
  assert(argc == 2);
  const fs::path root = argv[1];
  const fs::path profile = root / "custom" / "data";
  const fs::path file = profile / "OHOSBrowserProfile.lock";
  const std::vector<std::string> args = {
      "--user-data-dir=/ignored", "https://example.test/",
      "--user-data-dir=" + profile.string(), "--", "--user-data-dir=/ignored"};
  assert(GetBrowserDataDir(args) == profile);
  assert(GetBrowserDataDir({}) == kDefaultBrowserDataDir);
  assert(GetBrowserDataDir({" -user-data-dir=path with spaces "}) ==
         "path with spaces");
  assert(GetBrowserDataDir({"--user-data-dir="}).empty());
  assert(GetBrowserDataDir({"--user-data-dir"}).empty());

  int channel[2];
  assert(socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, channel) == 0);
  const pid_t owner = fork();
  assert(owner >= 0);
  char signal = '1';
  if (owner == 0) {
    close(channel[0]);
    BrowserStartGuard first;
    bool start = false;
    assert(first.Prepare(args, true, start) == 0 && start);
    assert(first.Started() && !first.Finished());
    assert(HasCloseOnExec(file));
    assert(first.Prepare({"--user-data-dir=" + (profile / ".").string()},
                         true, start) == 0 && !start);
    assert(first.Prepare({"--user-data-dir=" + (root / "other").string()},
                         true, start) == -EBUSY && !start);
    const pid_t forked = fork();
    assert(forked >= 0);
    if (forked == 0) {
      assert(!first.Started());
      assert(first.Prepare(args, true, start) == getppid() && !start);
      _exit(0);
    }
    CheckChild(forked);
    assert(write(channel[1], &signal, 1) == 1);
    assert(read(channel[1], &signal, 1) == 1);
    // The kernel must release ownership even when no destructor runs.
    _exit(0);
  }

  close(channel[1]);
  assert(read(channel[0], &signal, 1) == 1);
  BrowserStartGuard candidate;
  bool start = false;
  assert(candidate.Prepare(args, true, start) == owner && !start);
  const int events = inotify_init1(IN_CLOEXEC | IN_NONBLOCK);
  assert(events >= 0);
  assert(inotify_add_watch(events, file.c_str(), IN_CLOSE_WRITE) >= 0);
  for (int i = 0; i < 80; ++i) {
    assert(candidate.Prepare(args, true, start) == owner && !start);
    assert(!candidate.Started() && !candidate.Finished());
  }
  // Retries must not generate false owner-exit notifications.
  inotify_event event{};
  assert(read(events, &event, sizeof(event)) == -1 && errno == EAGAIN);
  struct stat before, after;
  assert(stat(file.c_str(), &before) == 0);
  assert(write(channel[0], &signal, 1) == 1);
  close(channel[0]);
  CheckChild(owner);
  pollfd pending{events, POLLIN, 0};
  assert(poll(&pending, 1, 2000) == 1);
  assert(read(events, &event, sizeof(event)) == sizeof(event));
  assert(event.mask == IN_CLOSE_WRITE);
  close(events);

  constexpr int kThreads = 12;
  std::barrier together(kThreads);
  std::atomic<int> starts = 0;
  std::vector<std::thread> contenders;
  for (int i = 0; i < kThreads; ++i) {
    contenders.emplace_back([&] {
      bool start_this_thread = false;
      together.arrive_and_wait();
      assert(candidate.Prepare(args, true, start_this_thread) == 0);
      if (start_this_thread)
        ++starts;
    });
  }
  for (auto& thread : contenders)
    thread.join();
  assert(starts == 1 && candidate.Started() && !candidate.Finished());
  CheckOwnerFromChild(profile, getpid());
  candidate.Finish();
  assert(candidate.Finished());
  assert(candidate.Prepare(args, true, start) == -ESHUTDOWN && !start);
  CheckOwnerFromChild(profile, 0);
  assert(stat(file.c_str(), &after) == 0 && before.st_ino == after.st_ino);

  const fs::path bad = root / "bad";
  fs::create_directory(bad);
  fs::create_symlink(root / "no-target", bad / "OHOSBrowserProfile.lock");
  ProfileDirectoryGuard invalid;
  assert(invalid.TryAcquire(bad.string()) == -ELOOP);
  assert(invalid.TryAcquire(file.string()) < 0);
  assert(invalid.TryAcquire("") == -EINVAL);
}
