// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef OHOS_ADAPTER_MULTIPROCESS_PHONE_ISOLATED_RENDERER_LAUNCH_H_
#define OHOS_ADAPTER_MULTIPROCESS_PHONE_ISOLATED_RENDERER_LAUNCH_H_

#include <fcntl.h>
#include <sys/stat.h>

#include <algorithm>
#include <cerrno>
#include <cstdint>
#include <set>
#include <span>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "ohos/adapter/multiprocess/command_line/command_line_helper.h"
#include "ohos/adapter/multiprocess/native_child_process/native_child_process_args_wrapper.h"
#include "ohos/adapter/multiprocess/native_child_process/native_child_process_configs_wrapper.h"

namespace ohos::adapter::multiprocess::isolated {

// The browser chooses its process model before ChromeMain. Never reinterpret
// an existing same-UID fork session as a platform-isolated session.
enum class BrowserMode { kUnknown, kSingleProcess, kPhoneFork, kAppSpawn };

enum class Status {
  kIncompatibleRequest,
  kMissingApi,
  kCreateFailed,
  kModeFailed,
  kUidFailed,
  kStartFailed,
  kInvalidPid,
  kStartAccepted,
};

struct LaunchResult {
  Status status;
  Ability_NativeChildProcess_ErrCode error;
  int32_t pid = -1;
};

enum class ResourceRole {
  kIcu,
  kV8Snapshot,
  kLocale,
  kCommonPack,
  kScale100Pack,
  kScale200Pack,
  kCount,
};

struct ResourceFd {
  ResourceRole role;
  int source;
  int target;
  // From the trusted resource metadata for the selected build and locale.
  uint64_t expected_size;
};

// Standalone experiment, deliberately outside the adapter build. A call here
// is a strict request. Never retry through the normal manager on failure.
// Start acceptance does not verify the child's identity or IPC readiness.
// The caller owns the descriptors through startup and must verify their
// provenance, contents and permitted scope before calling. Size is a
// consistency check and cannot establish build identity.
[[nodiscard]] inline LaunchResult StartIsolatedRenderer(
    NativeChildProcessLibrary& api,
    BrowserMode mode,
    const std::vector<std::string>& commands,
    const std::vector<std::pair<int, int>>& startup_fds,
    std::span<const ResourceFd> resources) {
  // ChromeMain reserves argv[0] for the program name.
  if (mode != BrowserMode::kAppSpawn || commands.size() < 2 ||
      commands.front().empty() || commands.front().starts_with('-')) {
    return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
  }
  bool renderer = false;
  constexpr std::string_view kWhitespace = " \f\n\r\t\v";
  for (size_t index = 0; index < commands.size(); ++index) {
    std::string_view arg = commands[index];
    // Reject tokens that CommandLine would trim, ChildMain would rewrite
    // or RunIsolateProcessType would route to the crash handler.
    if (arg.empty() || kWhitespace.find(arg.front()) != std::string_view::npos ||
        kWhitespace.find(arg.back()) != std::string_view::npos ||
        arg.find("--initial-client-fd=") != std::string_view::npos ||
        (arg.find("--type") != std::string_view::npos &&
         arg.ends_with("=CrashpadHandler"))) {
      return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
    }
    if (index == 0 || !arg.starts_with('-'))
      continue;
    auto key = arg.substr(0, arg.find('='));
    key.remove_prefix(arg.starts_with("--") ? 2 : 1);
    if (arg == "--" || key == "single-process" || key == "ohos-phone-fork" ||
        key == "ohos-phone-renderer-fallback" || key == "fds_to_remap") {
      return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
    }
    if (key == "type") {
      if (renderer || arg != "--type=renderer")
        return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
      renderer = true;
    }
  }
  if (!renderer)
    return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
  constexpr size_t kMaxNativeFds = 16;
  if (startup_fds.empty() ||
      resources.size() != static_cast<size_t>(ResourceRole::kCount) ||
      startup_fds.size() > kMaxNativeFds ||
      resources.size() > kMaxNativeFds - startup_fds.size()) {
    return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
  }

  std::set<int> targets;
  for (const auto& [source, target] : startup_fds) {
    if (source < 0 || target < 0 || !targets.insert(target).second)
      return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
    struct stat info {};
    int result;
    do {
      result = fstat(source, &info);
    } while (result == -1 && errno == EINTR);
    if (result == -1 || S_ISDIR(info.st_mode))
      return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
  }

  auto fds_to_remap = startup_fds;
  std::set<ResourceRole> roles;
  std::set<std::pair<dev_t, ino_t>> files;
  for (const auto& [role, source, target, expected_size] : resources) {
    if (role < ResourceRole::kIcu || role >= ResourceRole::kCount ||
        !roles.insert(role).second || source < 0 || target < 0 ||
        !targets.insert(target).second || !expected_size) {
      return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
    }
    int flags;
    do {
      flags = fcntl(source, F_GETFL);
    } while (flags == -1 && errno == EINTR);
    if (flags == -1 || (flags & O_ACCMODE) != O_RDONLY
#ifdef O_PATH
        || (flags & O_PATH)
#endif
    ) {
      return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
    }
    struct stat info {};
    int result;
    do {
      result = fstat(source, &info);
    } while (result == -1 && errno == EINTR);
    if (result == -1 || !S_ISREG(info.st_mode) || info.st_size <= 0 ||
        static_cast<uint64_t>(info.st_size) != expected_size ||
        !files.emplace(info.st_dev, info.st_ino).second) {
      return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
    }
    fds_to_remap.emplace_back(source, target);
  }
  if (!api.HasIsolatedStartSymbols())
    return {Status::kMissingApi, NCP_ERR_NOT_SUPPORTED};

  // The common adapter appends a descriptor map and splits the wire format
  // on '#', with a maximum number of tokens. Refuse a lossy round trip.
  NativeChildProcessArgsWrapper args(commands, fds_to_remap);
  const auto native_args = args.Get();
  if (!native_args.entryParams)
    return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
  // Apply the SDK's 150 KB recommendation conservatively, using decimal
  // bytes and including the terminating NUL in the budget.
  constexpr size_t kMaxEntryParamsBytes = 150'000;
  if (std::string_view(native_args.entryParams).size() >= kMaxEntryParamsBytes)
    return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
  const auto decoded = CommandLineHelper::Split(native_args.entryParams);
  if (decoded.size() != commands.size() + 1 ||
      !std::equal(commands.begin(), commands.end(), decoded.begin()) ||
      decoded.back() != CommandLineHelper::BuildSharedFDCommand(fds_to_remap)) {
    return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
  }
  // The wrapper emits decimal ASCII IDs. Count their bytes before the NUL.
  constexpr size_t kMaxFdNameBytes = 20;
  const auto* node = native_args.fdList.head;
  for (const auto& [source, target] : fds_to_remap) {
    if (!node || node->fd != source || !node->fdName)
      return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
    const std::string_view name(node->fdName);
    if (name.size() > kMaxFdNameBytes || name != std::to_string(target)) {
      return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};
    }
    node = node->next;
  }
  if (node)
    return {Status::kIncompatibleRequest, NCP_ERR_INVALID_PARAM};

  NativeChildProcessConfigsWrapper scoped_configs(api);
  auto* configs = scoped_configs.Get();
  if (!configs)
    return {Status::kCreateFailed, NCP_ERR_INTERNAL};
  auto error = api.SetIsolationMode(configs, NCP_ISOLATION_MODE_ISOLATED);
  if (error != NCP_NO_ERROR)
    return {Status::kModeFailed, error};
  error = api.SetIsolationUid(configs, true);
  if (error != NCP_NO_ERROR)
    return {Status::kUidFailed, error};

  int32_t pid = -1;
  error = api.StartNativeChildProcessWithConfigs(
      "libadapter.so:ChildMain", native_args, configs, &pid);
  if (error != NCP_NO_ERROR)
    return {Status::kStartFailed, error};
  if (pid <= 0)
    return {Status::kInvalidPid, NCP_ERR_INTERNAL};
  return {Status::kStartAccepted, NCP_NO_ERROR, pid};
}

}  // namespace ohos::adapter::multiprocess::isolated

#endif  // OHOS_ADAPTER_MULTIPROCESS_PHONE_ISOLATED_RENDERER_LAUNCH_H_
