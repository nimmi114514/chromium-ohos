// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_POLICY_H_
#define CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_POLICY_H_

#include <hilog/log.h>

#include <algorithm>
#include <optional>
#include <vector>

#include "base/containers/flat_set.h"
#include "base/feature_list.h"
#include "base/functional/bind.h"
#include "base/memory/weak_ptr.h"
#include "base/metrics/field_trial_params.h"
#include "base/scoped_observation.h"
#include "base/time/time.h"
#include "base/timer/timer.h"
#include "chrome/browser/performance_manager/policies/cannot_discard_reason.h"
#include "chrome/browser/performance_manager/policies/discard_eligibility_policy.h"
#include "chrome/browser/performance_manager/policies/memory_saver_mode_policy.h"
#include "chrome/browser/performance_manager/policies/page_discarding_helper.h"
#include "chrome/browser/performance_manager/policies/phone_tab_discard.h"
#include "chrome/browser/performance_manager/policies/phone_tab_discard_rank.h"
#include "chrome/browser/performance_manager/policies/phone_tab_discard_workers.h"
#include "components/download/public/common/download_item.h"
#include "components/performance_manager/public/decorators/page_live_state_decorator.h"
#include "components/performance_manager/public/features.h"
#include "components/performance_manager/public/graph/frame_node.h"
#include "components/performance_manager/public/graph/graph.h"
#include "components/performance_manager/public/graph/page_node.h"
#include "components/performance_manager/public/graph/process_node.h"
#include "content/public/browser/browser_context.h"
#include "content/public/browser/download_manager.h"
#include "content/public/browser/render_frame_host.h"
#include "content/public/browser/web_contents.h"
#include "ohos/adapter/multiprocess/fork_server_ohos.h"
#include "third_party/blink/public/mojom/permissions/permission_status.mojom-shared.h"

namespace performance_manager::policies {

// Included only by the phone experiment's performance manager translation unit.
// Leave the existing critical-pressure consumer and profile prefs alone.
BASE_FEATURE(kPhoneBackgroundTabDiscard, base::FEATURE_ENABLED_BY_DEFAULT);

class PhoneTabDiscardPolicy final : public PhoneDiscardScheduler,
                                    public PageNodeObserver,
                                    public PageLiveStateObserver,
                                    public download::DownloadItem::Observer {
 public:
  static bool ShouldInstall() {
    return ::ohos::phone_fork::IsPhoneForkBrowser() &&
           base::FeatureList::IsEnabled(kPhoneBackgroundTabDiscard) &&
           !base::FeatureList::IsEnabled(features::kDisableTabDiscarding);
  }

  void OnPassedToGraph(Graph* graph) override {
    retry_available_ = true;
    graph->AddPageNodeObserver(this);
    for (const PageNode* page : graph->GetAllPageNodes())
      OnPageNodeAdded(page);
  }

  void OnTakenFromGraph(Graph* graph) override {
    waiting_for_related_page_ = false;
    weak_factory_.InvalidateWeakPtrs();
    download_.Reset();
    timer_.Stop();
    graph->RemovePageNodeObserver(this);
    for (const PageNode* page : graph->GetAllPageNodes())
      StopObservingLiveState(page);
  }

  void OnPageNodeAdded(const PageNode* page) override {
    // A new page is still kUnknown. Check the tab type at notification time.
    if (!page->IsOffTheRecord())
      LiveState::GetOrCreateForPageNode(page)->AddObserver(this);
  }

  void OnBeforePageNodeRemoved(const PageNode* page) override {
    StopObservingLiveState(page);
    OnWindowRelationshipChanged();
  }

  void OnMainFrameDocumentChanged(const PageNode*) override {
    OnWindowRelationshipChanged();
  }

  void OnOpenerFrameNodeChanged(const PageNode*, const FrameNode* previous) override {
    if (previous)
      OnWindowRelationshipChanged();
  }

  void OnIsVisibleChanged(const PageNode* page) override {
    // LastVisibilityChangeTime still holds the previous value in this callback.
    if (page->GetType() == PageType::kTab && !page->IsVisible())
      ScheduleAfterChange(kInterval);
  }

  void OnLoadingStateChanged(const PageNode* page,
                             PageNode::LoadingState previous) override {
    if (page->GetType() == PageType::kTab &&
        page->GetLoadingState() == PageNode::LoadingState::kLoadedIdle)
      ScheduleAfterChange(kInterval);
  }

  void OnIsAudibleChanged(const PageNode* page) override {
    if (!page->IsAudible() && !page->IsVisible())
      ScheduleAfterChange(kTabAudioProtectionTime + kInterval);
  }

  void OnHasPictureInPictureChanged(const PageNode* page) override {
    if (!page->HasPictureInPicture() && !page->IsVisible())
      ScheduleAfterChange(kInterval);
  }

  void OnPageUsesWebRTCChanged(const PageNode* page) override {
    if (!page->UsesWebRTC() && !page->IsVisible())
      ScheduleAfterChange(kInterval);
  }

  // A permission change in site settings does not require a navigation.
  // A second grant before the timer fires is caught by CanDiscard.
  void OnPageNotificationPermissionStatusChange(
      const PageNode* page,
      std::optional<blink::mojom::PermissionStatus> previous_status) override {
    using Status = blink::mojom::PermissionStatus;
    if (previous_status != Status::GRANTED ||
        page->GetNotificationPermissionStatus() == Status::GRANTED ||
        page->GetType() != PageType::kTab || page->IsOffTheRecord() ||
        page->IsVisible()) {
      return;
    }
    const auto* state = LiveState::FromPageNode(page);
    if (state && !state->IsActiveTab())
      ScheduleAfterChange(kInterval);
  }

  // A scan can stop when every old tab is protected. Recheck after the
  // last lock is released, even if no navigation or visibility change follows.
  void OnPageIsHoldingWebLockChanged(const PageNode* page) override {
    OnLockChanged(page);
  }

  void OnPageIsHoldingBlockingIndexedDBLockChanged(
      const PageNode* page) override {
    OnLockChanged(page);
  }

  // These protections are reported by PageLiveStateDecorator rather than the
  // PageNode itself. Ending one may leave other reasons to reject this page.
  void OnIsCapturingVideoChanged(const PageNode* page) override {
    OnLiveStateChanged(page, &LiveState::IsCapturingVideo);
  }

  void OnIsCapturingAudioChanged(const PageNode* page) override {
    OnLiveStateChanged(page, &LiveState::IsCapturingAudio);
  }

  void OnIsBeingMirroredChanged(const PageNode* page) override {
    OnLiveStateChanged(page, &LiveState::IsBeingMirrored);
  }

  void OnIsCapturingWindowChanged(const PageNode* page) override {
    OnLiveStateChanged(page, &LiveState::IsCapturingWindow);
  }

  void OnIsCapturingDisplayChanged(const PageNode* page) override {
    OnLiveStateChanged(page, &LiveState::IsCapturingDisplay);
  }

  void OnIsConnectedToUSBDeviceChanged(const PageNode* page) override {
    OnLiveStateChanged(page, &LiveState::IsConnectedToUSBDevice);
  }

  void OnIsConnectedToBluetoothDeviceChanged(const PageNode* page) override {
    OnLiveStateChanged(page, &LiveState::IsConnectedToBluetoothDevice);
  }

  void OnIsAutoDiscardableChanged(const PageNode* page) override {
    OnLiveStateChanged(page, &LiveState::IsAutoDiscardable,
                       /*released_value=*/true);
  }

  void OnIsActiveTabChanged(const PageNode* page) override {
    OnLiveStateChanged(page, &LiveState::IsActiveTab);
  }

  void OnIsPinnedTabChanged(const PageNode* page) override {
    OnLiveStateChanged(page, &LiveState::IsPinnedTab);
  }

  void OnIsDevToolsOpenChanged(const PageNode* page) override {
    OnLiveStateChanged(page, &LiveState::IsDevToolsOpen);
  }

 private:
  using LiveState = PageLiveStateDecorator::Data;
  using Reason = DiscardEligibilityPolicy::DiscardReason;
  static constexpr size_t kKeepLoaded = 5;
  static constexpr base::TimeDelta kInterval = kPhoneWorkerGrace;
  static constexpr base::TimeDelta kPreferenceWindow = base::Seconds(30);

  void StopObservingLiveState(const PageNode* page) {
    if (!page->IsOffTheRecord())
      LiveState::GetOrCreateForPageNode(page)->RemoveObserver(this);
  }

  void OnLiveStateChanged(const PageNode* page,
                          bool (LiveState::*property)() const,
                          bool released_value = false) {
    if (page->GetType() != PageType::kTab || page->IsOffTheRecord() ||
        page->IsVisible()) {
      return;
    }
    const auto* state = LiveState::FromPageNode(page);
    if (state && !state->IsActiveTab() &&
        (state->*property)() == released_value) {
      ScheduleAfterChange(kInterval);
    }
  }

  // Closing or navigating another window can release the last related
  // document without changing the blocked tab. Coalesce the graph events
  // and check live SiteInstances after teardown.
  void OnWindowRelationshipChanged() {
    if (waiting_for_related_page_) {
      waiting_for_related_page_ = false;
      ScheduleAfterChange(kInterval);
    }
  }

  void OnLockChanged(const PageNode* page) {
    if (page->GetType() == PageType::kTab && !page->IsOffTheRecord() &&
        !page->IsVisible() && !page->IsHoldingWebLock() &&
        !page->IsHoldingBlockingIndexedDBLock()) {
      ScheduleAfterChange(kInterval);
    }
  }

  void OnDownloadUpdated(download::DownloadItem* item) override {
    if (item->GetState() != download::DownloadItem::IN_PROGRESS)
      OnDownloadRemoved(item);
  }

  void OnDownloadRemoved(download::DownloadItem*) override {
    download_.Reset();
    ScheduleAfterChange(kInterval);
  }

  void OnDownloadDestroyed(download::DownloadItem*) override {
    // The manager may be shutting down. Do not initiate work here.
    download_.Reset();
  }

  // Count every frame in the primary renderer, including subframes from
  // other pages. A page can also have frames in other renderers. This is a
  // preference only and never grants permission to discard or kill a process.
  static bool HasExclusiveMainRenderer(const PageNode* page) {
    const auto* main = page->GetPrimaryMainFrameNode();
    if (!main || !main->IsActive())
      return false;
    const auto* process = main->GetProcessNode();
    if (!process || !process->GetWorkerNodes().empty())
      return false;
    const auto frames = process->GetFrameNodes();
    for (const auto* frame : frames) {
      if (frame->GetPageNode() != page)
        return false;
    }
    return !frames.empty();
  }

  void ScheduleAfterSaverDisabled() override { ScheduleAfterChange(kInterval); }

  // One coalesced scan. Never retain a PageNode or WebContents across tasks.
  void Schedule(base::TimeDelta delay) {
    if (!::ohos::phone_fork::IsPhoneForkServerConnected())
      return;
    if (!timer_.IsRunning() ||
        timer_.desired_run_time() > base::TimeTicks::Now() + delay) {
      timer_.Start(FROM_HERE, delay, this, &PhoneTabDiscardPolicy::Scan);
    }
  }

  void ScheduleAfterChange(base::TimeDelta delay) {
    retry_available_ = true;
    Schedule(delay);
  }

  // The final eligibility check or lifecycle discard can fail without a
  // subsequent notification. Allow one fresh scan, never a polling loop.
  void RetryOnce() {
    if (retry_available_) {
      retry_available_ = false;
      Schedule(kInterval);
    }
  }

  void Scan() {
    waiting_for_related_page_ = false;
    weak_factory_.InvalidateWeakPtrs();
    download_.Reset();
    // Fork identity survives a launcher disconnect. A queued scan must not
    // discard pages when the browser can no longer launch replacements.
    if (!::ohos::phone_fork::IsPhoneForkServerConnected())
      return;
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
    struct Candidate {
      const PageNode* page;
      base::TimeDelta age;
    };
    std::vector<Candidate> candidates;
    bool has_ready_candidate = false;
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
        // Predict only for scheduling. Use the real visibility threshold and
        // reject any other protection. Age may also be limited by navigation.
        if (minimum - age <= kPreferenceWindow &&
            CanReloadPhoneTab(page, contents.get()) &&
            HasExclusiveMainRenderer(page)) {
          std::vector<CannotDiscardReason> reasons;
          const auto result =
              eligibility->CanDiscardWithCustomRecentVisibilityWindow(
                  page, Reason::PROACTIVE, minimum, &reasons);
          if (result == CanDiscardResult::kEligible ||
              (result == CanDiscardResult::kProtected && reasons.size() == 1 &&
               reasons.front() == CannotDiscardReason::kRecentlyVisible)) {
            candidates.push_back({page, age});
          }
        }
        continue;
      }
      const auto since_audio = page->GetTimeSinceLastAudibleChange();
      if (!page->IsAudible() && since_audio &&
          *since_audio < kTabAudioProtectionTime) {
        next = std::min(next, kTabAudioProtectionTime - *since_audio);
        continue;
      }
      if (eligibility->CanDiscardWithCustomRecentVisibilityWindow(
              page, Reason::PROACTIVE, minimum) !=
              CanDiscardResult::kEligible) {
        // A saving page can be the only candidate. In that case there is
        // no DownloadItem observer below, or even a download to observe yet.
        chrome::WatchPendingPhonePageSave(
            contents.get(), base::BindOnce(&PhoneTabDiscardPolicy::ScheduleAfterChange,
                                           weak_factory_.GetWeakPtr(), kInterval));
        continue;
      }
      if (!CanReloadPhoneTab(page, contents.get(), &waiting_for_related_page_))
        continue;
      candidates.push_back({page, age});
      has_ready_candidate = true;
    }
    // Take one network snapshot only if this scan could discard a page.
    // A busy client must not win the rank or delay an unrelated candidate.
    base::flat_set<const PageNode*> busy_clients;
    if (loaded > kKeepLoaded && has_ready_candidate)
      busy_clients = BusyPhoneWorkerClients(graph);
    PhoneDiscardRank<const PageNode*, base::TimeDelta> rank;
    for (const auto& [page, age] : candidates) {
      if (busy_clients.contains(page)) {
        next = std::min(next, kInterval);
      } else if (age < minimum) {
        rank.ConsiderUpcoming(age);
      } else {
        rank.Consider(page, age, HasExclusiveMainRenderer(page));
      }
    }
    const auto* candidate = rank.Select(kPreferenceWindow);
    if (short_trial) {
      OH_LOG_Print(LOG_APP, LOG_WARN, 1, "CrForkDiscard",
                   "live=%{public}zu eligible=%{public}d", loaded,
                   candidate != nullptr);
    }
    if (loaded <= kKeepLoaded) {
      waiting_for_related_page_ = false;
      return;
    }

    if (candidate) {
      // Anchor the deadline to the oldest *eligible* page, not to the
      // current scan. Never retain a candidate or move the deadline forward
      // on repeated wakeups. All protections are checked again at that time.
      if (rank.ShouldWait(minimum, kPreferenceWindow)) {
        const auto delay = minimum + kPreferenceWindow - rank.OldestAge();
        if (short_trial) {
          OH_LOG_Print(LOG_APP, LOG_WARN, 1, "CrForkDiscard",
                       "wait_ms=%{public}lld",
                       static_cast<long long>(delay.InMilliseconds()));
        }
        Schedule(delay);
        return;
      }
      // One regular profile on phone. Defer proactive work during downloads.
      auto contents = candidate->GetWebContents();
      if (!contents)
        return;
      auto* downloads = contents->GetBrowserContext()->GetDownloadManager();
      if (!downloads) {
        RetryOnce();
        return;
      }
      if (downloads->InProgressCount()) {
        // Observe just one blocker. On completion the next full scan checks
        // for concurrent or replacement downloads and a different tab.
        content::DownloadManager::DownloadVector items;
        downloads->GetAllDownloads(&items);
        for (download::DownloadItem* item : items) {
          if (item->GetState() == download::DownloadItem::IN_PROGRESS) {
            download_.Observe(item);
            return;
          }
        }
        RetryOnce();
        return;
      }
      if (short_trial) {
        OH_LOG_Print(LOG_APP, LOG_WARN, 1, "CrForkDiscard",
                     "exclusive=%{public}d preferred=%{public}d",
                     HasExclusiveMainRenderer(candidate),
                     candidate != rank.Oldest());
      }
      // A write may have started on the network sequence during selection.
      if (BusyPhoneWorkerClients(graph).contains(candidate)) {
        Schedule(kInterval);
        return;
      }
      // The launch thread can report a disconnect while we inspect the graph.
      if (!::ohos::phone_fork::IsPhoneForkServerConnected())
        return;
      const bool discarded = helper->ImmediatelyDiscardMultiplePages(
          {candidate}, Reason::PROACTIVE, /*ignore_recent_visibility=*/short_trial);
      if (short_trial) {
        OH_LOG_Print(LOG_APP, LOG_WARN, 1, "CrForkDiscard",
                     "loaded=%{public}zu discarded=%{public}d", loaded,
                     discarded);
      }
      if (discarded) {
        if (loaded > kKeepLoaded + 1)
          ScheduleAfterChange(kInterval);
      } else if (!next.is_max()) {
        Schedule(std::max(kInterval, next));
      } else {
        RetryOnce();
      }
    } else if (!next.is_max()) {
      Schedule(std::max(kInterval, next));
    }
  }

  bool waiting_for_related_page_ = false;
  bool retry_available_ = true;
  base::OneShotTimer timer_;
  base::ScopedObservation<download::DownloadItem,
                          download::DownloadItem::Observer>
      download_{this};
  base::WeakPtrFactory<PhoneTabDiscardPolicy> weak_factory_{this};
};

}  // namespace performance_manager::policies

#endif  // CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_POLICY_H_
