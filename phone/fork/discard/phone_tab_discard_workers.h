// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_WORKERS_H_
#define CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_WORKERS_H_

#include "base/containers/flat_set.h"
#include "base/time/time.h"
#include "chrome/browser/performance_manager/policies/discard_eligibility_policy.h"
#include "chrome/browser/performance_manager/policies/phone_tab_discard.h"
#include "components/performance_manager/public/graph/frame_node.h"
#include "components/performance_manager/public/graph/graph.h"
#include "components/performance_manager/public/graph/graph_operations.h"
#include "components/performance_manager/public/graph/graph_registered.h"
#include "components/performance_manager/public/graph/page_node.h"
#include "components/performance_manager/public/graph/worker_node.h"
#include "components/tabs/public/tab_interface.h"
#include "content/public/browser/navigation_controller.h"
#include "content/public/browser/navigation_entry.h"
#include "content/public/browser/render_frame_host.h"
#include "content/public/browser/site_instance.h"
#include "content/public/browser/web_contents.h"
#include "ohos/adapter/multiprocess/fork_server_ohos.h"
#include "services/network/public/cpp/phone_worker_requests.h"

namespace performance_manager::policies {

inline constexpr base::TimeDelta kPhoneWorkerGrace = base::Seconds(30);

// The graph may have no phone policy, or may be tearing it down. Never
// retain either policy in the other or carry a PageNode across this switch.
class PhoneDiscardScheduler : public GraphOwnedAndRegistered<PhoneDiscardScheduler> {
 public:
  static void OnSaverModeChanged(Graph* graph, bool was_enabled, bool enabled) {
    if (graph && was_enabled && !enabled) {
      if (auto* scheduler = GetFromGraph(graph))
        scheduler->ScheduleAfterSaverDisabled();
    }
  }

 private:
  virtual void ScheduleAfterSaverDisabled() = 0;
};

// A worker may run outside its client's renderer and may itself have
// worker clients. Protect only active documents, including subframes.
inline base::flat_set<const PageNode*> BusyPhoneWorkerClients(Graph* graph) {
  base::flat_set<const PageNode*> pages;
  const auto workers = graph->GetAllWorkerNodes();
  if (workers.empty())
    return pages;
  const auto busy = network::GetBusyPhoneWorkerTokens(kPhoneWorkerGrace);
  if (busy.empty())
    return pages;
  for (const auto* worker : workers) {
    using Type = WorkerNode::WorkerType;
    const auto type = worker->GetWorkerType();
    if ((type != Type::kShared && type != Type::kDedicated) ||
        !busy.contains(worker->GetWorkerToken().value())) {
      continue;
    }
    GraphOperations::VisitAllWorkerClients(
        worker,
        [&pages](const FrameNode* frame) {
          if (frame->IsActive())
            pages.insert(frame->GetPageNode());
          return true;
        },
        [](const WorkerNode*) { return true; });
  }
  return pages;
}

// Only the phone scan and the automatic Memory Saver timer use these
// extra guards. Never relax Chromium's own final eligibility check.
inline bool CanReloadPhoneTab(const PageNode* page,
                              content::WebContents* contents,
                              bool* waiting_for_related = nullptr) {
  auto* tab = tabs::TabInterface::MaybeGetFromContents(contents);
  if (!tab || tab->IsActivated() || tab->IsVisible() || tab->IsPinned() ||
      !tab->CanShowModalUI() ||
      contents->GetVisibility() != content::Visibility::HIDDEN ||
      contents->IsLoading() || contents->IsBeingCaptured() ||
      contents->GetCurrentlyPlayingVideoCount() ||
      contents->NeedToFireBeforeUnload() ||
      page->UsesWebRTC() || page->IsHoldingWebLock() ||
      page->IsHoldingBlockingIndexedDBLock() ||
      page->GetLoadingState() != PageNode::LoadingState::kLoadedIdle ||
      chrome::IsProtectedPhoneTab(contents)) {
    return false;
  }
  auto& controller = contents->GetController();
  const auto* entry = controller.GetLastCommittedEntry();
  if (controller.GetPendingEntry() || controller.NeedsReload() || !entry ||
      entry->IsInitialEntry() || entry->GetHasPostData() ||
      entry->GetPageType() != content::PAGE_TYPE_NORMAL ||
      entry->GetURL() != page->GetMainFrameUrl() ||
      entry->GetVirtualURL() != entry->GetURL()) {
    return false;
  }
  if (contents->HasOpener() ||
      contents->GetPrimaryMainFrame()->GetSiteInstance()
              ->GetRelatedActiveContentsCount() > 1) {
    if (waiting_for_related)
      *waiting_for_related = true;
    return false;
  }
  return true;
}

// This check belongs only to the automatic Memory Saver timer. Manual
// discards can use PROACTIVE too and have their own eligibility rules.
enum class PhoneSaverAction { kProceed, kRetry, kDefer, kStop };

inline PhoneSaverAction CheckPhoneSaverTimer(Graph* graph,
                                            const PageNode* page) {
  if (!::ohos::phone_fork::IsPhoneForkBrowser())
    return PhoneSaverAction::kProceed;
  if (!::ohos::phone_fork::IsPhoneForkServerConnected() ||
      page->GetType() != PageType::kTab || page->IsOffTheRecord() ||
      page->IsVisible() || !page->GetPrimaryMainFrameNode()) {
    return PhoneSaverAction::kStop;
  }
  auto contents = page->GetWebContents();
  if (!contents || contents->IsCrashed() || contents->IsBeingDestroyed() ||
      !contents->GetPrimaryMainFrame()->IsRenderFrameLive()) {
    return PhoneSaverAction::kStop;
  }
  const bool can_reload = CanReloadPhoneTab(page, contents.get());
  const bool busy = can_reload && BusyPhoneWorkerClients(graph).contains(page);
  if (!::ohos::phone_fork::IsPhoneForkServerConnected())
    return PhoneSaverAction::kStop;
  if (can_reload && !busy)
    return PhoneSaverAction::kProceed;
  // Only rearm the timer for otherwise eligible pages. Match the default
  // of ImmediatelyDiscardMultiplePages for a fully elapsed timer.
  auto* policy = DiscardEligibilityPolicy::GetFromGraph(graph);
  if (!policy ||
      policy->CanDiscard(page, DiscardEligibilityPolicy::DiscardReason::PROACTIVE,
                         /*ignore_recent_visibility=*/true) !=
          CanDiscardResult::kEligible) {
    return PhoneSaverAction::kStop;
  }
  // A lock, silent video, related window or prompt may last for hours.
  // Use the current mode's normal interval instead of polling every 30s.
  return busy ? PhoneSaverAction::kRetry : PhoneSaverAction::kDefer;
}

}  // namespace performance_manager::policies

#endif  // CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_WORKERS_H_
