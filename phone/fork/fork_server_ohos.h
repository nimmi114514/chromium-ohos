// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef OHOS_ADAPTER_MULTIPROCESS_PHONE_FORK_SERVER_H_
#define OHOS_ADAPTER_MULTIPROCESS_PHONE_FORK_SERVER_H_

#include <sys/types.h>

#include <cstdint>
#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace ohos::phone_fork {

inline constexpr char kOhosPhoneFork[] = "ohos-phone-fork";

// Experimental, same-UID launcher. Start ONCE before ChromeMain/ICU/worker
// threads are initialized. Only the server preloads the packaged engine.
// No engine code is invoked via ChromeMain until after a child is forked.
// The standalone IPC probe has no engine. Failure never triggers a late fork.
bool StartOhosForkServer(const std::string& child_library,
                         const char* engine_library = nullptr);
void StopOhosForkServer();
bool IsOhosForkServerStarted();
// True for the lifetime of the browser which started the service, even
// after an IPC disconnect. Unknown PIDs must not fall back to OS signaling.
__attribute__((visibility("default"))) bool IsPhoneForkBrowser();
// UI policy snapshot only. Unlike IsOhosForkServerStarted(), this never waits
// for an RPC or probes the socket. False before hello and after a known loss.
__attribute__((visibility("default"))) bool IsPhoneForkServerConnected();
// True only in a child launched by this experimental server, not in its
// browser or in an official appspawn/NCP child. Set before loading the shim.
__attribute__((visibility("default")))
bool IsOhosForkChild();
// Captured before the server fork, never taken from a launch request.
// Returns -1 outside a child of this server.
pid_t OhosForkChildBrowserPid();
pid_t LaunchOhosForkChild(
    const std::string& encoded_params,
    const std::vector<std::pair<int, int>>& fds);

// Recorded in shared memory, independent of inherited hilog connections.
// Zero means that no child-side marker has been observed yet.
enum class OhosForkStage : uint32_t {
  kNotStarted,
  kForked,
  kLoading,
  kEntry,
  kNativeMain,
  kDescriptors,
  kChromeMain,
  kAcceptInvitation,
  kInvitationAccepted,
  kConnected,
  kChannelError,
  kConnectionTimeout,
  kReturned,
};
__attribute__((visibility("default")))
void ReportOhosForkStage(OhosForkStage stage, int detail = 0);
// For kConnected only, detail 1/2/3 acknowledges a delivered initial or
// updated pressure level. Never mask a channel error or exit.
__attribute__((visibility("default")))
void ReportPhonePressure(int detail);
__attribute__((visibility("default")))
void LogOhosForkStatus(pid_t pid, bool renderer);
const char* OhosForkStageName(uint32_t stage);
struct OhosForkChildStatus {
  bool running = true;
  // POSIX waitpid status. -1 means the server was lost, not a clean exit.
  int wait_status = -1;
  uint32_t stage = 0;
  int detail = 0;
};
// An unknown PID has no status. Never signal it through the platform path.
__attribute__((visibility("default")))
std::optional<OhosForkChildStatus> GetOhosForkChildStatus(pid_t pid);
__attribute__((visibility("default")))
std::optional<bool> SignalOhosForkChild(pid_t pid, int signal);
// Signal an owned child with SIGKILL and briefly wait for its raw status
// to be reaped in the same RPC. An ordinary signal never waits on the server.
__attribute__((visibility("default")))
std::optional<bool> SignalOhosForkChildKnownDead(pid_t pid);
// milliseconds < 0 means no deadline; a lost server returns false.
__attribute__((visibility("default")))
std::optional<bool> WaitForOhosForkChild(pid_t pid,
                                         int64_t milliseconds,
                                         int* exit_code);

}  // namespace ohos::phone_fork

#endif  // OHOS_ADAPTER_MULTIPROCESS_PHONE_FORK_SERVER_H_
