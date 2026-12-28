// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#include "renderer_launch.h"

#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cassert>
#include <charconv>
#include <cstdlib>
#include <limits>
#include <string_view>

#include "ohos/adapter/common/constants.h"
#include "ohos/adapter/common/trace.h"
#include "ohos/adapter/multiprocess/app_spawn_communication.h"
#include "ohos/adapter/multiprocess/native_child_process/native_child_process_main.h"
#include "ohos/adapter/web_entry/web_entry.h"

struct Ability_ChildProcessConfigs {
  bool live = false;
};

namespace {

using Error = Ability_NativeChildProcess_ErrCode;
using ohos::adapter::multiprocess::NativeChildProcessArgsWrapper;
using ohos::adapter::multiprocess::NativeChildProcessLibrary;
using namespace ohos::adapter::multiprocess::isolated;

struct Fixture {
  bool loaded = true;
  std::string_view missing;
  Ability_ChildProcessConfigs configs;
  bool allocation_failed = false;
  Error mode = NCP_NO_ERROR;
  Error uid = NCP_NO_ERROR;
  Error start = NCP_NO_ERROR;
  int32_t pid = 71;
  std::vector<std::string> commands;
  std::vector<std::pair<int, int>> fds;
  std::string calls;
  std::vector<std::string> expected_commands;
  std::vector<std::pair<int, int>> received;
  int entries = 0;
};

Fixture test;
std::vector<std::pair<int, int>> startup_fds;
std::vector<ResourceFd> resources;

Ability_ChildProcessConfigs* Create() {
  assert(!test.configs.live);
  test.calls += 'C';
  if (test.allocation_failed)
    return nullptr;
  test.configs.live = true;
  return &test.configs;
}

Error Destroy(Ability_ChildProcessConfigs* configs) {
  assert(configs == &test.configs && configs->live);
  test.calls += 'D';
  configs->live = false;
  return NCP_NO_ERROR;
}

Error Mode(Ability_ChildProcessConfigs* configs,
           NativeChildProcess_IsolationMode mode) {
  assert(configs == &test.configs && configs->live);
  assert(mode == NCP_ISOLATION_MODE_ISOLATED);
  test.calls += 'M';
  return test.mode;
}

Error Uid(Ability_ChildProcessConfigs* configs, bool enabled) {
  assert(configs == &test.configs && configs->live && enabled);
  test.calls += 'U';
  return test.uid;
}

void CheckReceivedArgs(NativeChildProcess_Args args) {
  std::vector<NativeChildProcess_Fd> received_nodes(test.fds.size());
  std::vector<std::pair<int32_t, int32_t>> expected;
  NativeChildProcess_Fd* received_head = nullptr;
  auto* sent = args.fdList.head;
  for (size_t index = 0; index < received_nodes.size(); ++index) {
    // Model the platform passing the same open file under a different
    // descriptor number and returning the list in reverse order.
    const int received_fd = dup(sent->fd);
    assert(received_fd >= 0);
    auto& node = received_nodes[index];
    node = {sent->fdName, received_fd, received_head};
    received_head = &node;
    expected.emplace_back(test.fds[index].second, received_fd);
    sent = sent->next;
  }
  args.fdList.head = received_head;
  std::vector<std::string> commands{"previous"};
  std::vector<std::pair<int32_t, int32_t>> received{{-1, -1}};
  NativeChildProcessArgsWrapper::Parse(args, commands, received);
  assert(commands == test.expected_commands);
  assert(std::is_permutation(received.begin(), received.end(),
                             expected.begin(), expected.end()));
  if (test.start == NCP_NO_ERROR && test.pid > 0) {
    ChildMain(args);
    assert(test.entries == 1 && test.received == received);
  }
  for (const auto& node : received_nodes)
    assert(close(node.fd) == 0);
}

void CheckIgnoredArgs(NativeChildProcess_Args args) {
  std::vector<std::string> commands{"previous"};
  std::vector<std::pair<int32_t, int32_t>> received{{-1, -1}};
  NativeChildProcessArgsWrapper::Parse(args, commands, received);
  assert(commands.empty() && received.empty());
  ChildMain(args);
  assert(test.received.empty() && !test.entries);
}

Error Start(const char* entry,
            NativeChildProcess_Args args,
            Ability_ChildProcessConfigs* configs,
            int32_t* pid) {
  assert(configs == &test.configs && configs->live);
  assert(std::string_view(entry) == "libadapter.so:ChildMain");
  std::string expected_params;
  for (const auto& command : test.commands)
    expected_params += command + "#";
  expected_params += "--fds_to_remap=";
  const auto* fd = args.fdList.head;
  for (const auto& [source, target] : test.fds) {
    const auto name = std::to_string(target);
    assert(fd && fd->fd == source && std::string_view(fd->fdName) == name);
    expected_params += name + ",";
    if (std::ranges::any_of(resources, [target](const ResourceFd& resource) {
          return resource.target == target;
        })) {
      char byte;
      assert(pread(fd->fd, &byte, sizeof(byte), 0) == sizeof(byte));
    }
    fd = fd->next;
  }
  expected_params.pop_back();
  assert(!fd && std::string_view(args.entryParams) == expected_params);
  test.expected_commands = test.commands;
  test.expected_commands.push_back(
      expected_params.substr(expected_params.rfind('#') + 1));
  CheckReceivedArgs(args);
  test.calls += 'S';
  *pid = test.pid;  // A platform failure may still leave a positive value.
  return test.start;
}

Error Legacy(const char*, NativeChildProcess_Args, NativeChildProcess_Options,
             int32_t*) {
  std::abort();  // Present even when the new API is absent. Never retry here.
}

Error Name(Ability_ChildProcessConfigs*, const char*) {
  return NCP_NO_ERROR;
}

void Check(Status status, Error error, std::string_view calls,
           BrowserMode mode = BrowserMode::kAppSpawn,
           const std::vector<std::string>& args = {"browser", "--type=renderer"},
           const std::vector<std::pair<int, int>>& fds = startup_fds,
           std::span<const ResourceFd> resource_set = resources) {
  NativeChildProcessLibrary api;
  assert(api.SupportsStartChildProcess() == test.loaded);
  if (test.missing == "OH_Ability_ChildProcessConfigs_SetIsolationUid")
    assert(api.SupportsStartChildProcessWithConfigs());
  test.commands = args;
  test.fds = fds;
  for (const auto& resource : resource_set)
    test.fds.emplace_back(resource.source, resource.target);
  const auto result = StartIsolatedRenderer(api, mode, args, fds, resource_set);
  assert(result.status == status && result.error == error);
  assert(result.pid == (status == Status::kStartAccepted ? test.pid : -1));
  assert(test.calls == calls && !test.configs.live);
  assert(test.entries == (status == Status::kStartAccepted ? 1 : 0));
  test = {};
}

}  // namespace

// Exercise ChildMain up to the adapter's handoff to the engine. No child,
// tracing service, browser runtime or platform process manager is started.
void ohos::adapter::multiprocess::AppSpawnCommunication::SetFdIdsRemap(
    FdRemapVector& fds) {
  assert(test.received.empty() && !fds.empty() && !test.entries);
  test.received = fds;
}

int ohos::adapter::web_entry::RunIsolateProcessType(
    int process_type, const std::vector<std::string>& commands) {
  assert(process_type == ProcessType::kRenderProcess);
  assert(!test.received.empty() && !test.entries);
  assert(commands == test.expected_commands);
  ++test.entries;
  return 0;
}

AdapterScopedTracer::~AdapterScopedTracer() { assert(!trace_enabled_); }
void AdapterScopedTracer::Initialize(bool, std::string&) { std::abort(); }
namespace ohos::adapter::tracing {
TracingAdapter& TracingAdapter::GetInstance() {
  static TracingAdapter instance;
  return instance;
}
bool TracingAdapter::IsAdapterTraceEnabled() { return false; }
}  // namespace ohos::adapter::tracing

int OH_LOG_Print(LogType, LogLevel level, unsigned int, const char*,
                 const char*, ...) {
  assert(level != LOG_DEBUG);
  return 0;
}

namespace ohos::adapter::common {

SharedLibrary::SharedLibrary(const char* name) {
  assert(std::string_view(name) == "child_process");
}
SharedLibrary::~SharedLibrary() = default;
bool SharedLibrary::IsLoaded() {
  return test.loaded;
}

void* SharedLibrary::GetSymbol(const char* name) const {
  const std::string_view symbol(name);
  if (symbol == test.missing)
    return nullptr;
  if (symbol == "OH_Ability_CreateChildProcessConfigs")
    return reinterpret_cast<void*>(&Create);
  if (symbol == "OH_Ability_DestroyChildProcessConfigs")
    return reinterpret_cast<void*>(&Destroy);
  if (symbol == "OH_Ability_ChildProcessConfigs_SetIsolationMode")
    return reinterpret_cast<void*>(&Mode);
  if (symbol == "OH_Ability_ChildProcessConfigs_SetIsolationUid")
    return reinterpret_cast<void*>(&Uid);
  if (symbol == "OH_Ability_ChildProcessConfigs_SetProcessName")
    return reinterpret_cast<void*>(&Name);
  if (symbol == "OH_Ability_StartNativeChildProcessWithConfigs")
    return reinterpret_cast<void*>(&Start);
  if (symbol == "OH_Ability_StartNativeChildProcess")
    return reinterpret_cast<void*>(&Legacy);
  return nullptr;
}

}  // namespace ohos::adapter::common

int main(int argc, char** argv) {
  NativeChildProcess_Args empty{};
  CheckIgnoredArgs(empty);
  char blank[] = "";
  empty.entryParams = blank;
  CheckIgnoredArgs(empty);
  // A bad second mapping must not deliver even the first mapping.
  char request[] = "browser#--type=renderer#--fds_to_remap=1,2";
  char first_name[] = "1";
  char bad_name[] = "2x";
  NativeChildProcess_Fd bad{bad_name, 4, nullptr};
  NativeChildProcess_Fd valid{first_name, 3, &bad};
  empty.entryParams = request;
  empty.fdList.head = &valid;
  CheckIgnoredArgs(empty);
  bad.fdName = nullptr;
  CheckIgnoredArgs(empty);
  // ICU, V8 snapshot, locale, common and two scale-specific packs.
  const bool inherited = argc == 8 && std::string_view(argv[1]) == "--fds";
  assert(inherited || argc == 7);
  const int first = inherited ? 2 : 1;
  int mojo[2];
  int control[2];
  assert(socketpair(AF_UNIX, SOCK_STREAM, 0, mojo) == 0);
  assert(pipe(control) == 0);
  startup_fds = {{mojo[0], 200}, {control[0], 42}};
  for (int index = first; index < argc; ++index) {
    int fd = -1;
    if (inherited) {
      std::string_view argument(argv[index]);
      const auto end = argument.data() + argument.size();
      const auto parsed = std::from_chars(argument.data(), end, fd);
      assert(parsed.ec == std::errc{} && parsed.ptr == end);
    } else {
      fd = open(argv[index], O_RDONLY | O_CLOEXEC);
    }
    assert(fd >= 0);
    struct stat info {};
    assert(fstat(fd, &info) == 0 && S_ISREG(info.st_mode) && info.st_size > 0);
    const int flags = fcntl(fd, F_GETFL);
    assert(flags >= 0 && (flags & O_ACCMODE) == O_RDONLY);
    // Targets are local to this test. Production must allocate its own IDs.
    const int role = index - first;
    resources.push_back({static_cast<ResourceRole>(role), fd, role + 1,
                         static_cast<uint64_t>(info.st_size)});
  }
  const int open_fd = resources.front().source;
  const int target = resources.front().target;
  const int closed_fd = dup(open_fd);
  assert(closed_fd >= 0 && close(closed_fd) == 0);
  for (const auto& fds : std::vector<std::vector<std::pair<int, int>>>{
           {}, {{-1, target}}, {{closed_fd, target}}, {{open_fd, -1}},
           {{open_fd, target}, {resources.back().source, target}}}) {
    Check(Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM, "",
          BrowserMode::kAppSpawn, {"browser", "--type=renderer"}, fds);
  }

  auto reject_resources = [](std::span<const ResourceFd> resource_set) {
    Check(Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM, "",
          BrowserMode::kAppSpawn, {"browser", "--type=renderer"}, startup_fds,
          resource_set);
  };
  reject_resources({});
  for (size_t index = 0; index < resources.size(); ++index) {
    auto missing = resources;
    missing.erase(missing.begin() + index);
    reject_resources(missing);
  }
  auto altered = resources;
  altered.push_back(resources.front());
  reject_resources(altered);
  altered = resources;
  altered.front().role = resources.back().role;
  reject_resources(altered);
  altered.front().role = ResourceRole::kCount;
  reject_resources(altered);
  altered = resources;
  altered.front().target = resources.back().target;
  reject_resources(altered);
  altered.front().target = startup_fds.front().second;
  reject_resources(altered);
  altered.front().target = -1;
  reject_resources(altered);
  altered = resources;
  altered.front().expected_size = 0;
  reject_resources(altered);
  altered.front().expected_size = resources.front().expected_size + 1;
  reject_resources(altered);
  altered.front().source = resources.back().source;
  altered.front().expected_size = resources.back().expected_size;
  reject_resources(altered);
  altered = resources;
  altered.front().source = closed_fd;
  reject_resources(altered);

  const int directory = open(".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
  assert(directory >= 0);
  Check(Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM, "",
        BrowserMode::kAppSpawn, {"browser", "--type=renderer"},
        {{directory, startup_fds.front().second}});
  altered.front().source = directory;
  reject_resources(altered);
  assert(close(directory) == 0);
  altered.front().source = control[0];
  reject_resources(altered);

  const char* tmpdir = std::getenv("TMPDIR");
  assert(tmpdir);
  std::string temp_path = std::string(tmpdir) + "/fd-test-XXXXXX";
  const int writable_fd = mkstemp(temp_path.data());
  assert(writable_fd >= 0);
  const int readonly_fd = open(temp_path.c_str(), O_RDONLY | O_CLOEXEC);
  assert(readonly_fd >= 0);
#ifdef O_PATH
  const int path_fd = open(temp_path.c_str(), O_PATH | O_CLOEXEC);
  assert(path_fd >= 0);
#endif
  assert(unlink(temp_path.c_str()) == 0);
  altered.front().source = readonly_fd;
  altered.front().expected_size = 1;
  reject_resources(altered);  // Empty regular file.
  assert(write(writable_fd, "x", 1) == 1);
  altered.front().source = writable_fd;
  reject_resources(altered);
#ifdef O_PATH
  altered.front().source = path_fd;
  reject_resources(altered);
  assert(close(path_fd) == 0);
#endif
  assert(close(writable_fd) == 0 && close(readonly_fd) == 0);

  for (auto mode : {BrowserMode::kUnknown, BrowserMode::kSingleProcess,
                    BrowserMode::kPhoneFork}) {
    Check(Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM, "", mode);
  }
  for (const auto& args : std::vector<std::vector<std::string>>{
           {}, {"browser", "--type=utility"}, {"browser", "--type=gpu-process"},
           {"--type=renderer"}, {"--type=renderer", "argument"},
           {"", "--type=renderer"}, {"--flag", "--type=renderer"},
           {" ", "--type=renderer"}, {"browser", " --", "--type=renderer"},
           {"browser", "--type=renderer", "\t--single-process "},
           {"browser", "--type=renderer", "--initial-client-fd=3"},
           {"browser", "--type=renderer", "--extra=--type=CrashpadHandler"},
           {"browser", "--type=renderer", "--single-process"},
           {"browser", "--type=renderer", "-single-process=true"},
           {"browser", "--type=renderer", "--ohos-phone-fork"},
           {"browser", "--type=renderer", "--ohos-phone-renderer-fallback"},
           {"browser", "--type=renderer", "--fds_to_remap=3"},
           {"browser", "--type=renderer", "--type=utility"},
           {"browser", "--type=renderer", "-type=utility"},
           {"browser", "--type=renderer", "--type=renderer"},
           {"browser", "--type=renderer", std::string("x\0y", 3)},
           {"browser", "--type=renderer", "invalid#argument"}}) {
    Check(Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM, "",
          BrowserMode::kAppSpawn, args);
  }
  std::vector<std::string> truncated(64, "argument");
  truncated.back() = "--type=renderer";
  Check(Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM, "",
        BrowserMode::kAppSpawn, truncated);

  const std::vector<std::string> renderer_args = {"browser", "--type=renderer"};
  auto limited_fds = startup_fds;
  while (limited_fds.size() + resources.size() < 15) {
    limited_fds.emplace_back(control[0],
                             1000 + static_cast<int>(limited_fds.size()));
  }
  // The largest supported target still fits in the native ASCII fdName.
  limited_fds.emplace_back(control[0], std::numeric_limits<int32_t>::max());
  Check(Status::kStartAccepted, NCP_NO_ERROR, "CMUSD", BrowserMode::kAppSpawn,
        renderer_args, limited_fds);
  limited_fds.emplace_back(control[0], 2000);
  Check(Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM, "",
        BrowserMode::kAppSpawn, renderer_args, limited_fds);

  // The wire limit includes separators, the generated FD map, and the NUL.
  constexpr std::string_view kWireWithoutPadding =
      "browser#--type=renderer#--test-padding=#--fds_to_remap=200,42,1,2,3,4,5,6";
  constexpr std::string_view kUtf8Character = "\xE4\xB8\xAD";
  auto padded = renderer_args;
  padded.push_back("--test-padding=" +
                   std::string(150'000 - kWireWithoutPadding.size() - 1 -
                                   kUtf8Character.size(),
                               'x'));
  padded.back().append(kUtf8Character);
  Check(Status::kStartAccepted, NCP_NO_ERROR, "CMUSD", BrowserMode::kAppSpawn,
        padded);
  padded.back().push_back('x');
  Check(Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM, "",
        BrowserMode::kAppSpawn, padded);

  test.loaded = false;
  Check(Status::kMissingApi, NCP_ERR_NOT_SUPPORTED, "");
  for (auto symbol : {"OH_Ability_CreateChildProcessConfigs",
                      "OH_Ability_DestroyChildProcessConfigs",
                      "OH_Ability_ChildProcessConfigs_SetProcessName",
                      "OH_Ability_ChildProcessConfigs_SetIsolationMode",
                      "OH_Ability_ChildProcessConfigs_SetIsolationUid",
                      "OH_Ability_StartNativeChildProcessWithConfigs"}) {
    test.missing = symbol;
    Check(Status::kMissingApi, NCP_ERR_NOT_SUPPORTED, "");
  }
  test.allocation_failed = true;
  Check(Status::kCreateFailed, NCP_ERR_INTERNAL, "C");
  test.mode = NCP_ERR_INVALID_PARAM;
  Check(Status::kModeFailed, NCP_ERR_INVALID_PARAM, "CMD");
  test.uid = NCP_ERR_NOT_SUPPORTED;
  Check(Status::kUidFailed, NCP_ERR_NOT_SUPPORTED, "CMUD");
  test.start = NCP_ERR_MULTI_PROCESS_DISABLED;
  Check(Status::kStartFailed, NCP_ERR_MULTI_PROCESS_DISABLED, "CMUSD");
  for (int32_t pid : {0, -1}) {
    test.pid = pid;
    Check(Status::kInvalidPid, NCP_ERR_INTERNAL, "CMUSD");
  }
  Check(Status::kStartAccepted, NCP_NO_ERROR, "CMUSD");
  for (const auto& mapping : startup_fds)
    assert(close(mapping.first) == 0);
  for (const auto& resource : resources)
    assert(close(resource.source) == 0);
  assert(close(mojo[1]) == 0 && close(control[1]) == 0);
}
