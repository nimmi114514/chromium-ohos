// The phone experiment is built only in the isolated native overlay.
#ifndef OHOS_ADAPTER_MULTIPROCESS_PHONE_FORK_ADAPTER_H_
#define OHOS_ADAPTER_MULTIPROCESS_PHONE_FORK_ADAPTER_H_

#include <AbilityKit/native_child_process.h>
#include <string>
#include <utility>
#include <vector>

namespace ohos::phone_fork {
void PrepareBrowser(std::vector<std::string>& arguments);
const char* BrowserFeatureSwitch();
int LaunchBrowserChild(const std::vector<std::string>& arguments,
                       const std::vector<std::pair<int, int>>& fds);
[[noreturn]] void RunBrowserChild(NativeChildProcess_Args args);
}  // namespace ohos::phone_fork

#endif
