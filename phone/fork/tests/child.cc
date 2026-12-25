// Linux host test fixture. No OHOS runtime or Chromium initialization.
#include "../fork_server_ohos.h"

#include <AbilityKit/native_child_process.h>
#include <csignal>
#include <cstring>
#include <sys/socket.h>
#include <unistd.h>

extern "C" void ChildMain(NativeChildProcess_Args args) {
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
