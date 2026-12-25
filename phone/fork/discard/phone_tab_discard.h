// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_H_
#define CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_H_

namespace content {
class WebContents;
}

namespace chrome {
// Implemented by the mobile UI, which owns pending-undo and sign-in state.
bool IsProtectedPhoneTab(content::WebContents* contents);
}  // namespace chrome

#endif  // CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_H_
