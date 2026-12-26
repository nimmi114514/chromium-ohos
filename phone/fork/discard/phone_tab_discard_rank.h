// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_RANK_H_
#define CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_RANK_H_

namespace performance_manager::policies {

// Keep both maxima so the age window is anchored to the oldest eligible
// page, independent of iteration order. Only used within a single scan.
template <class T, class Duration>
class PhoneDiscardRank {
 public:
  void Consider(T candidate, Duration age, bool exclusive) {
    if (!oldest_ || age > oldest_age_) {
      oldest_ = candidate;
      oldest_age_ = age;
    }
    if (exclusive && (!exclusive_ || age > exclusive_age_)) {
      exclusive_ = candidate;
      exclusive_age_ = age;
    }
  }

  // The first age deadline can precede another page's by just a few
  // seconds. A future candidate can delay a scan, never win this one.
  void ConsiderUpcoming(Duration age) {
    if (age > upcoming_age_)
      upcoming_age_ = age;
  }

  bool ShouldWait(Duration minimum, Duration window) const {
    return oldest_ && !exclusive_ && upcoming_age_ > Duration{} &&
           upcoming_age_ < minimum && oldest_age_ - upcoming_age_ <= window;
  }

  Duration OldestAge() const { return oldest_age_; }

  T Select(Duration window) const {
    if (exclusive_ && oldest_age_ - exclusive_age_ <= window)
      return exclusive_;
    return oldest_;
  }

  T Oldest() const { return oldest_; }

 private:
  T oldest_ = nullptr;
  T exclusive_ = nullptr;
  Duration oldest_age_{};
  Duration exclusive_age_{};
  Duration upcoming_age_{};
};

}  // namespace performance_manager::policies

#endif  // CHROME_BROWSER_PERFORMANCE_MANAGER_POLICIES_PHONE_TAB_DISCARD_RANK_H_
