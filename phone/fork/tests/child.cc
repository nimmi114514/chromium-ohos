// Linux host test fixture. No OHOS runtime or Chromium initialization.
#include "../fork_server_ohos.h"

#include <AbilityKit/native_child_process.h>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <pthread.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <unistd.h>

static const pid_t loaded_by = getpid();

// The test uses one fixture as both the packaged engine and the entry DSO.
extern "C" void ChromeMain() {
  _exit(35);
}

__attribute__((constructor)) static void StartUnexpectedThread() {
  // Both the preloaded engine and the separately loaded entry must start
  // under the launch server's restriction.
  if (prctl(PR_GET_NO_NEW_PRIVS, 0UL, 0UL, 0UL, 0UL) != 1)
    _exit(38);
  if (std::getenv("TEST_THREADED_DSO")) {
    pthread_t thread;
    if (pthread_create(&thread, nullptr, [](void*) -> void* {
          for (;;)
            pause();
        }, nullptr))
      _exit(36);
  }
}

extern "C" void ChildMain(NativeChildProcess_Args args) {
  if (prctl(PR_GET_NO_NEW_PRIVS, 0UL, 0UL, 0UL, 0UL) != 1)
    _exit(39);
  if (loaded_by != (std::getenv("TEST_PRELOAD") ? getppid() : getpid()))
    _exit(37);
  const auto* channel = args.fdList.head;
  if (!channel || channel->next || std::strcmp(channel->fdName, "8") ||
      std::strcmp(args.entryParams, "probe#1"))
    _exit(31);
  sigset_t mask;
  struct sigaction action = {};
  if (sigprocmask(SIG_BLOCK, nullptr, &mask) || sigismember(&mask, SIGCHLD) ||
      sigaction(SIGCHLD, nullptr, &action) || action.sa_handler != SIG_DFL)
    _exit(34);
  namespace api = ohos::phone_fork;
  api::ReportOhosForkStage(api::OhosForkStage::kConnected);
  api::ReportPhonePressure(1);
  api::ReportPhonePressure(2);
  api::ReportPhonePressure(3);
  api::ReportPhonePressure(99);
  pid_t me = getpid();
  if (send(channel->fd, &me, sizeof(me), MSG_NOSIGNAL) != sizeof(me))
    _exit(32);
  char signal;
  if (recv(channel->fd, &signal, 1, 0) != 1)
    _exit(33);
  api::ReportOhosForkStage(api::OhosForkStage::kChannelError, 17);
  // A delayed task must not overwrite a terminal stage or its details.
  api::ReportPhonePressure(1);
  _exit(23);
}
