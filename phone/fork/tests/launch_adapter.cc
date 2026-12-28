// Launch real phone adapter requests through the Linux host fork server.
// Use a test entry DSO and stop at the handoff to Chromium.
#include "../phone_fork_adapter.h"

extern "C" __attribute__((visibility("default"))) void RunHostChild(
    NativeChildProcess_Args args);

#if defined(TEST_ADAPTER_CHILD)
extern "C" void ChildMain(NativeChildProcess_Args args) {
  RunHostChild(args);
}
#else
#include "../fork_server_ohos.h"

#include <hilog/log.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

#include <cassert>
#include <map>

#include "content/public/common/content_descriptors.h"
#include "ohos/adapter/common/constants.h"
#include "ohos/adapter/multiprocess/app_spawn_communication.h"
#include "ohos/adapter/web_entry/web_entry.h"

namespace api = ohos::phone_fork;
using Spawn = ohos::adapter::multiprocess::AppSpawnCommunication;
static std::map<int, int> handles;
static pid_t original_browser = -1;

int OH_LOG_Print(LogType, LogLevel, unsigned, const char*, const char*, ...) {
  return 0;
}

void RunHostChild(NativeChildProcess_Args args) {
  assert(api::IsOhosForkChild());
  assert(api::OhosForkChildBrowserPid() == original_browser);
  assert(original_browser > 0 && original_browser != getppid());
  assert(prctl(PR_GET_NO_NEW_PRIVS, 0UL, 0UL, 0UL, 0UL) == 1);
  api::RunBrowserChild(args);
}

void Spawn::SetFdIdsRemap(FdRemapVector& fds) {
  assert(handles.empty());
  for (auto [key, fd] : fds)
    assert(handles.emplace(key, fd).second);
  // Only valid launches in this fixture include a resource.
  assert(handles.contains(kContentDynamicDescriptorStart));
}

int ohos::adapter::web_entry::RunIsolateProcessType(
    int type, const std::vector<std::string>& args) {
  // Both roles use the same loader. Chromium dispatches on the type flag.
  assert(type == ProcessType::kRenderProcess);
  assert(args.size() == 4 && args[0] == "chrome" && args[2].empty() &&
         args[3] == "x:#");
  const bool renderer = args[1] == "--type=renderer";
  assert(renderer || args[1] == "--type=utility");
  assert(handles.size() == (renderer ? 3u : 2u));
  assert(handles.contains(kSandboxIPCChannel) == renderer);
  char value;
  assert(read(handles.at(kContentDynamicDescriptorStart), &value, 1) == 1);
  assert(value == 'd');
  const int mojo = handles.at(kMojoIPCChannel);
  assert(read(mojo, &value, 1) == 1 && value == 'm');
  assert(write(mojo, renderer ? "r" : "u", 1) == 1);
  if (renderer)
    assert(write(handles.at(kSandboxIPCChannel), "s", 1) == 1);
  return 0;
}

static void ExpectExit(pid_t pid, int expected) {
  assert(pid > 0);
  int result = -1;
  assert(api::WaitForOhosForkChild(pid, 2000, &result).value());
  auto state = api::GetOhosForkChildStatus(pid);
  assert(state && !state->running && WIFEXITED(state->wait_status));
  assert(result == expected);
  assert(api::IsPhoneForkServerConnected());
}

int main(int argc, char** argv) {
  original_browser = getpid();
  assert(argc == 2 && api::StartOhosForkServer(argv[1]));
  assert(api::OhosForkChildBrowserPid() == -1);
  int mojo[2], sandbox[2], resource[2];
  assert(socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, mojo) == 0);
  assert(socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, sandbox) == 0);
  assert(shutdown(sandbox[0], SHUT_WR) == 0);
  assert(shutdown(sandbox[1], SHUT_RD) == 0);
  assert(pipe(resource) == 0);
  const std::pair<int, int> channel{mojo[1], kMojoIPCChannel};
  const std::pair<int, int> policy{sandbox[1], kSandboxIPCChannel};
  const std::pair<int, int> data{resource[0], kContentDynamicDescriptorStart};

  // The browser rejects invalid role/channel combinations before dispatch.
  assert(api::LaunchBrowserChild({"--type=renderer"}, {channel}) == -1);
  assert(api::LaunchBrowserChild({"--type=utility"}, {policy, channel}) == -1);
  assert(api::LaunchBrowserChild({"--type=utility", "--type=renderer"},
                                 {channel}) == -1);

  // Exercise the receiver independently with the same mappings. Neither
  // request may reach the remap/entry stubs or affect a subsequent launch.
  ExpectExit(api::LaunchOhosForkChild("15:--type=renderer", {channel}), 85);
  ExpectExit(api::LaunchOhosForkChild("14:--type=utility", {policy, channel}),
             84);
  for (bool renderer : {true, false}) {
    std::vector<std::pair<int, int>> fds{data, channel};
    if (renderer)
      fds.push_back(policy);
    assert(write(resource[1], "d", 1) == 1);
    assert(write(mojo[0], "m", 1) == 1);
    auto role = renderer ? "--type=renderer" : "--type=utility";
    ExpectExit(api::LaunchBrowserChild({"chrome", role, "", "x:#"}, fds), 0);
    char result;
    assert(read(mojo[0], &result, 1) == 1 && result == (renderer ? 'r' : 'u'));
    if (renderer)
      assert(read(sandbox[0], &result, 1) == 1 && result == 's');
  }
  for (int fd : {mojo[0], mojo[1], sandbox[0], sandbox[1], resource[0],
                 resource[1]}) {
    assert(close(fd) == 0);
  }
  api::StopOhosForkServer();
  assert(!api::IsOhosForkServerStarted());
}
#endif
