// Opt-in dev launcher for the phone build. The app UID stays unchanged.
#include "ohos/adapter/multiprocess/phone_fork_adapter.h"

#include <dlfcn.h>
#include <hilog/log.h>
#include <native_drawing/drawing_text_font_descriptor.h>
#include <native_drawing/drawing_text_typography.h>
#include <sys/prctl.h>
#include <unistd.h>

#include <algorithm>
#include <charconv>
#include <chrono>
#include <string_view>

#include "ohos/adapter/common/constants.h"
#include "ohos/adapter/multiprocess/app_spawn_communication.h"
#include "ohos/adapter/multiprocess/fork_server_ohos.h"
#include "ohos/adapter/multiprocess/phone_fork_fonts.h"
#include "ohos/adapter/multiprocess/native_child_process/native_child_process_main.h"
#include "ohos/adapter/multiprocess/phone_fork_channels.h"
#include "ohos/adapter/web_entry/web_entry.h"

// An isolated build must use a verified system launcher. It must not ship
// this overlay with the pre-ChromeMain single-process fallback instead.
#if defined(ENABLE_ISOLATED_CHILD_PROCESS)
#error "The phone fork experiment cannot provide system-isolated renderers."
#endif

namespace ohos::phone_fork {
namespace {
constexpr char kRequest[] = "--ohos-phone-fork";
constexpr char kV8SizeTrial[] = "--ohos-phone-v8-optimize-for-size";
// Set before ChromeMain builds the browser command line.
bool optimize_for_size = false;
constexpr size_t kMaxBytes = 65535;

// Enumerating the same fonts from a forked renderer is unexpectedly slow
// on the first forced layout. Snapshot before starting the server and let
// each child open its own streams. No system objects survive this routine.
const std::vector<std::string>* font_paths = nullptr;

void SnapshotFonts() {
  if (font_paths)
    return;
  const auto begin = std::chrono::steady_clock::now();
  auto* names = OH_Drawing_GetSystemFontFullNamesByType(OH_Drawing_SystemFontType::ALL);
  if (!names)
    return;
  std::vector<std::string> paths;
  const size_t count = OH_Drawing_GetDrawingArraySize(names);
  for (size_t i = 0; i < count; ++i) {
    const auto* name = OH_Drawing_GetSystemFontFullNameByIndex(names, i);
    if (!name)
      continue;
    auto* desc = OH_Drawing_GetFontDescriptorByFullName(name, OH_Drawing_SystemFontType::ALL);
    if (!desc)
      continue;
    if (desc->path && *desc->path)
      paths.emplace_back(desc->path);
    OH_Drawing_DestroyFontDescriptor(desc);
  }
  OH_Drawing_DestroySystemFontFullNames(names);
  if (!paths.empty())
    font_paths = new const std::vector<std::string>(std::move(paths));
  const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
      std::chrono::steady_clock::now() - begin);
  OH_LOG_Print(LOG_APP, LOG_WARN, 1, "CrForkRun",
               "fonts=%{public}d ms=%{public}d", font_paths != nullptr, static_cast<int>(ms.count()));
}

int Role(const std::vector<std::string>& args) {
  int result = 0;
  for (const auto& arg : args) {
    if (!arg.starts_with("--type="))
      continue;
    if (result)
      return 0;
    if (arg == "--type=renderer")
      result = 1;
    else if (arg == "--type=utility")
      result = 2;
    else
      return 0;
  }
  return result;
}

// Unlike the appspawn text format, preserve '#' and empty arguments. Never
// send pointers, environment variables, or more than the wire buffer holds.
bool Parse(std::string_view wire, std::vector<std::string>& args) {
  while (!wire.empty()) {
    size_t size = 0;
    const auto* end = wire.data() + wire.size();
    auto [ptr, ec] = std::from_chars(wire.data(), end, size);
    if (ec != std::errc{} || ptr == end || *ptr != ':')
      return false;
    wire.remove_prefix(static_cast<size_t>(ptr - wire.data()) + 1);
    if (size > wire.size())
      return false;
    args.emplace_back(wire.substr(0, size));
    wire.remove_prefix(size);
  }
  return true;
}
}  // namespace

const char* FontPathAt(size_t index) {
  if (!IsOhosForkChild() || !font_paths || index >= font_paths->size())
    return nullptr;
  return (*font_paths)[index].c_str();
}

// Run a single delayed check on the existing launcher thread. Children may
// have inherited stale hilog descriptors, so report from the browser only.
void LogOhosForkStatus(pid_t pid, bool renderer) {
  const auto status = GetOhosForkChildStatus(pid);
  if (status) {
    OH_LOG_Print(LOG_APP, LOG_WARN, 1, "CrForkRun",
                 "active=%{public}d renderer=%{public}d stage=%{public}u detail=%{public}d",
                 status->running, renderer, status->stage, status->detail);
  }
}

const char* BrowserFeatureSwitch() {
  if (!IsPhoneForkBrowser())
    return "--enable-features=UseOzonePlatform,MiddleClickAutoscroll";
  // Keep NetworkService in the browser even in the V8 trial. A fork
  // snapshot cannot safely reuse application IPC service handles.
  return optimize_for_size
             ? "--enable-features=UseOzonePlatform,MiddleClickAutoscroll,"
               "NetworkServiceInProcess2,V8Flag_optimize_for_size"
             : "--enable-features=UseOzonePlatform,MiddleClickAutoscroll,"
               "NetworkServiceInProcess2";
}

void PrepareBrowser(std::vector<std::string>& args) {
  const auto has = [&](std::string_view flag) {
    return std::find(args.begin(), args.end(), flag) != args.end();
  };
  if (!has(kRequest))
    return;
  const bool size_trial = std::erase(args, kV8SizeTrial) != 0;
  const bool eligible = has("--ohos-phone-ui") && has("--in-process-gpu") &&
      !has("--single-process") && !has("--ohos-phone-renderer-fallback") &&
      std::none_of(args.begin(), args.end(), [](const std::string& arg) {
        return arg.starts_with("--ohos-phone-vault=") || arg.starts_with("--type=");
      });
  if (eligible)
    SnapshotFonts();
  Dl_info info{};
  if (eligible && dladdr(reinterpret_cast<void*>(&ChildMain), &info) &&
      info.dli_fname && PhoneForkChannels::Supported() &&
      StartOhosForkServer(info.dli_fname, "libchrome_main_web.so")) {
    optimize_for_size = size_trial;
    OH_LOG_Print(LOG_APP, LOG_WARN, 1, "CrForkRun", "server=1");
    return;
  }
  // This is still pre-ChromeMain. A broken server after startup must not
  // silently start another server or switch a running renderer to single mode.
  OH_LOG_Print(LOG_APP, LOG_WARN, 1, "CrForkRun",
               "server=0 eligible=%{public}d", eligible);
  std::erase_if(args, [](const std::string& arg) {
    return arg == kRequest || arg == "--process-per-site" ||
           arg.starts_with("--renderer-process-limit=");
  });
  if (!has("--single-process"))
    args.emplace_back("--single-process");
  if (!has("--ohos-phone-renderer-fallback"))
    args.emplace_back("--ohos-phone-renderer-fallback");
}

int LaunchBrowserChild(const std::vector<std::string>& arguments,
                       const std::vector<std::pair<int, int>>& fds) {
  const int role = Role(arguments);
  if (!role || fds.empty())
    return -1;
  PhoneForkChannels channels(/*renderer=*/role == 1, getpid());
  for (const auto& [fd, key] : fds) {
    if (!channels.Add(key, fd))
      return -1;
  }
  if (!channels.Complete())
    return -1;
  std::string wire;
  for (const auto& arg : arguments) {
    if (arg.size() > kMaxBytes || arg.find('\0') != std::string::npos)
      return -1;
    wire.append(std::to_string(arg.size())).push_back(':');
    wire.append(arg);
    if (wire.size() > kMaxBytes)
      return -1;
  }
  int child = LaunchOhosForkChild(wire, fds);
  OH_LOG_Print(LOG_APP, LOG_WARN, 1, "CrForkRun",
               "role=%{public}d started=%{public}d files=%{public}zu error=%{public}d",
               role, child > 0, fds.size(), child > 0 ? 0 : errno);
  return child;
}

[[noreturn]] void RunBrowserChild(NativeChildProcess_Args args) {
  ReportOhosForkStage(OhosForkStage::kNativeMain);
  std::vector<std::string> argv;
  if (!args.entryParams || !Parse(args.entryParams, argv))
    _exit(81);
  const int role = Role(argv);
  if (!role)
    _exit(82);
  prctl(PR_SET_NAME, role == 1 ? "CrForkRenderer" : "CrForkUtility", 0, 0, 0);
  adapter::multiprocess::AppSpawnCommunication::FdRemapVector handles;
  PhoneForkChannels channels(/*renderer=*/role == 1, OhosForkChildBrowserPid());
  for (auto* node = args.fdList.head; node; node = node->next) {
    if (!node->fdName || node->fd < 0)
      _exit(83);
    std::string_view name(node->fdName);
    int id = -1;
    const char* end = name.data() + name.size();
    auto [ptr, ec] = std::from_chars(name.data(), end, id);
    if (ec != std::errc{} || ptr != end || id < 0 ||
        !channels.Add(id, node->fd))
      _exit(84);
    handles.emplace_back(id, node->fd);
  }
  if (!channels.Complete())
    _exit(85);
  adapter::multiprocess::AppSpawnCommunication::SetFdIdsRemap(handles);
  ReportOhosForkStage(OhosForkStage::kDescriptors, handles.size());
  // The loader uses the common Chrome entry for both roles. Chromium
  // dispatches on --type. No ArkTS or UI services are initialized here.
  const int result = adapter::web_entry::RunIsolateProcessType(
      ::ProcessType::kRenderProcess, argv);
  ReportOhosForkStage(OhosForkStage::kReturned, result);
  _exit(result);
}
}  // namespace ohos::phone_fork
