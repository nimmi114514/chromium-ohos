// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_POLICY_H_
#define CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_POLICY_H_

#include <hilog/log.h>

#include <algorithm>

#include "base/feature_list.h"
#include "base/metrics/field_trial_params.h"
#include "base/time/time.h"
#include "base/timer/timer.h"
#include "chrome/browser/performance_manager/policies/discard_eligibility_policy.h"
#include "chrome/browser/performance_manager/policies/memory_saver_mode_policy.h"
#include "chrome/browser/performance_manager/policies/page_discarding_helper.h"
#include "chrome/browser/performance_manager/policies/phone_tab_discard.h"
#include "components/performance_manager/public/features.h"
#include "components/performance_manager/public/graph/graph.h"
#include "components/performance_manager/public/graph/page_node.h"
#include "components/tabs/public/tab_interface.h"
#include "content/public/browser/browser_context.h"
#include "content/public/browser/download_manager.h"
#include "content/public/browser/navigation_controller.h"
#include "content/public/browser/navigation_entry.h"
#include "content/public/browser/render_frame_host.h"
#include "content/public/browser/site_instance.h"
#include "content/public/browser/web_contents.h"
#include "ohos/adapter/multiprocess/fork_server_ohos.h"

namespace performance_manager::policies {

// Included only by the phone experiment's performance manager translation unit.
// Leave the existing critical-pressure consumer and profile prefs alone.
BASE_FEATURE(kPhoneBackgroundTabDiscard, base::FEATURE_ENABLED_BY_DEFAULT);

class PhoneTabDiscardPolicy final : public GraphOwned, public PageNodeObserver {
 public:
  static bool ShouldInstall() {
    return ::ohos::phone_fork::IsPhoneForkBrowser() &&
           base::FeatureList::IsEnabled(kPhoneBackgroundTabDiscard) &&
           !base::FeatureList::IsEnabled(features::kDisableTabDiscarding);
  }

  void OnPassedToGraph(Graph* graph) override {
    graph->AddPageNodeObserver(this);
  }

  void OnTakenFromGraph(Graph* graph) override {
    timer_.Stop();
    graph->RemovePageNodeObserver(this);
  }

  void OnIsVisibleChanged(const PageNode* page) override {
    // LastVisibilityChangeTime still holds the previous value in this callback.
    if (page->GetType() == PageType::kTab && !page->IsVisible())
      Schedule(kInterval);
  }

  void OnLoadingStateChanged(const PageNode* page,
                             PageNode::LoadingState previous) override {
    if (page->GetType() == PageType::kTab &&
        page->GetLoadingState() == PageNode::LoadingState::kLoadedIdle)
      Schedule(kInterval);
  }

  void OnIsAudibleChanged(const PageNode* page) override {
    if (!page->IsAudible() && !page->IsVisible())
      Schedule(kTabAudioProtectionTime + kInterval);
  }

  void OnHasPictureInPictureChanged(const PageNode* page) override {
    if (!page->HasPictureInPicture() && !page->IsVisible())
      Schedule(kInterval);
  }

  void OnPageUsesWebRTCChanged(const PageNode* page) override {
    if (!page->UsesWebRTC() && !page->IsVisible())
      Schedule(kInterval);
  }

 private:
  using Reason = DiscardEligibilityPolicy::DiscardReason;
  static constexpr size_t kKeepLoaded = 5;
  static constexpr base::TimeDelta kInterval = base::Seconds(30);

  // One coalesced scan. Never retain a PageNode or WebContents across tasks.
  void Schedule(base::TimeDelta delay) {
    if (!timer_.IsRunning() ||
        timer_.desired_run_time() > base::TimeTicks::Now() + delay) {
      timer_.Start(FROM_HERE, delay, this, &PhoneTabDiscardPolicy::Scan);
    }
  }

  static bool SafeToReload(const PageNode* page, content::WebContents* contents) {
    auto* tab = tabs::TabInterface::MaybeGetFromContents(contents);
    if (!tab || tab->IsActivated() || tab->IsVisible() || tab->IsPinned() ||
        !tab->CanShowModalUI() ||
        contents->GetVisibility() != content::Visibility::HIDDEN ||
        contents->IsLoading() || contents->IsBeingCaptured() ||
        contents->GetCurrentlyPlayingVideoCount() ||
        contents->NeedToFireBeforeUnload() || contents->HasOpener() ||
        page->UsesWebRTC() || page->IsHoldingWebLock() ||
        page->IsHoldingBlockingIndexedDBLock() ||
        page->GetLoadingState() != PageNode::LoadingState::kLoadedIdle ||
        contents->GetPrimaryMainFrame()->GetSiteInstance()
                ->GetRelatedActiveContentsCount() > 1 ||
        chrome::IsProtectedPhoneTab(contents)) {
      return false;
    }
    auto& controller = contents->GetController();
    const auto* entry = controller.GetLastCommittedEntry();
    return !controller.GetPendingEntry() && !controller.NeedsReload() &&
           entry && !entry->IsInitialEntry() && !entry->GetHasPostData() &&
           entry->GetPageType() == content::PAGE_TYPE_NORMAL &&
           entry->GetURL() == page->GetMainFrameUrl() &&
           entry->GetVirtualURL() == entry->GetURL();
  }

  void Scan() {
    auto* saver = MemorySaverModePolicy::GetInstance();
    if (!saver || saver->IsMemorySaverDiscardingEnabled())
      return;
    auto* graph = GetOwningGraph();
    auto* eligibility = DiscardEligibilityPolicy::GetFromGraph(graph);
    auto* helper = PageDiscardingHelper::GetFromGraph(graph);
    if (!eligibility || !helper)
      return;

    // A shorter interval is useful for the isolated development workload.
    // Leave Chromium's recent-visibility check enabled at the normal setting.
    const auto minimum = base::Seconds(std::clamp(
        base::GetFieldTrialParamByFeatureAsInt(
            kPhoneBackgroundTabDiscard, "minimum_hidden_seconds", 1800),
        60, 86400));
    const bool short_trial = minimum < base::Minutes(10);
    const auto now = base::TimeTicks::Now();
    auto next = base::TimeDelta::Max();
    base::TimeDelta oldest_age;
    const PageNode* oldest = nullptr;
    size_t loaded = 0;
    for (const auto* page : graph->GetAllPageNodes()) {
      if (page->GetType() != PageType::kTab || page->IsOffTheRecord() ||
          !page->GetMainFrameUrl().SchemeIsHTTPOrHTTPS() ||
          !page->GetPrimaryMainFrameNode())
        continue;
      auto contents = page->GetWebContents();
      if (!contents || contents->IsCrashed() || contents->IsBeingDestroyed() ||
          !contents->GetPrimaryMainFrame()->IsRenderFrameLive())
        continue;
      ++loaded;
      if (page->IsVisible())
        continue;
      const auto age = std::min(now - page->GetLastVisibilityChangeTime(),
                                page->GetTimeSinceLastNavigation());
      if (age < minimum) {
        next = std::min(next, minimum - age);
        continue;
      }
      const auto since_audio = page->GetTimeSinceLastAudibleChange();
      if (!page->IsAudible() && since_audio &&
          *since_audio < kTabAudioProtectionTime) {
        next = std::min(next, kTabAudioProtectionTime - *since_audio);
        continue;
      }
      if (age <= oldest_age ||
          eligibility->CanDiscardWithCustomRecentVisibilityWindow(
              page, Reason::PROACTIVE, minimum) !=
              CanDiscardResult::kEligible ||
          !SafeToReload(page, contents.get()))
        continue;
      oldest = page;
      oldest_age = age;
    }
    if (short_trial) {
      OH_LOG_Print(LOG_APP, LOG_WARN, 1, "CrForkDiscard",
                   "live=%{public}zu eligible=%{public}d", loaded,
                   oldest != nullptr);
    }
    if (loaded <= kKeepLoaded)
      return;

    if (oldest) {
      // One regular profile on phone. Defer proactive work during downloads.
      auto contents = oldest->GetWebContents();
      if (!contents)
        return;
      auto* downloads = contents->GetBrowserContext()->GetDownloadManager();
      if (!downloads || downloads->InProgressCount()) {
        Schedule(base::Minutes(5));
        return;
      }
      const bool discarded = helper->ImmediatelyDiscardMultiplePages(
          {oldest}, Reason::PROACTIVE, /*ignore_recent_visibility=*/short_trial);
      if (short_trial) {
        OH_LOG_Print(LOG_APP, LOG_WARN, 1, "CrForkDiscard",
                     "loaded=%{public}zu discarded=%{public}d", loaded,
                     discarded);
      }
      if (discarded && loaded > kKeepLoaded + 1)
        Schedule(kInterval);
      else if (!discarded && !next.is_max())
        Schedule(std::max(kInterval, next));
    } else if (!next.is_max()) {
      Schedule(std::max(kInterval, next));
    }
  }

  base::OneShotTimer timer_;
};

}  // namespace performance_manager::policies

#endif  // CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_POLICY_H_
