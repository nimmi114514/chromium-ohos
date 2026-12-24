#ifndef OHOS_ADAPTER_MULTIPROCESS_PHONE_FORK_FONTS_H_
#define OHOS_ADAPTER_MULTIPROCESS_PHONE_FORK_FONTS_H_

#include <stddef.h>

namespace ohos::phone_fork {
// Read-only paths from the ordinary OHOS system font enumeration. No SDK
// object, file descriptor, or font data crosses the process boundary.
__attribute__((visibility("default"))) const char* FontPathAt(size_t index);
}

#endif
