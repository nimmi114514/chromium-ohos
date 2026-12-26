// Host-only tests for choosing a background tab and deferring one scan.
#include "../discard/phone_tab_discard_rank.h"

#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>

namespace {

using Rank = performance_manager::policies::PhoneDiscardRank<const int*, int>;

struct Page {
  int age;
  bool exclusive;
};

// Graph traversal order can change. Distinct ages must give the same result
// in all 24 orders, including when the oldest candidate arrives last.
void CheckEveryOrder(const Page (&pages)[4], int expected, bool wait = false) {
  constexpr int kMinimum = 1800;
  std::array<int, 4> order = {0, 1, 2, 3};
  do {
    Rank rank;
    for (int i : order) {
      const auto& page = pages[i];
      if (page.age >= kMinimum)
        rank.Consider(&page.age, page.age, page.exclusive);
      else if (page.exclusive)
        rank.ConsiderUpcoming(page.age);
    }
    assert(rank.ShouldWait(kMinimum, 30) == wait);
    // A future candidate must never be selected in this scan.
    assert(rank.Select(30) == &pages[expected].age);
  } while (std::next_permutation(order.begin(), order.end()));
}

void CheckBoundedWait() {
  Rank rank;
  assert(!rank.ShouldWait(1800, 30));
  rank.ConsiderUpcoming(1795);
  assert(!rank.ShouldWait(1800, 30));
  assert(!rank.Oldest() && !rank.Select(30));

  // Start at the ordinary 30-minute threshold. Rebuild the rank after
  // 30 seconds, both with and without the newly eligible exclusive page.
  CheckEveryOrder({{1800, false}, {1795, true}, {1770, false}, {1769, true}},
                  0, true);
  CheckEveryOrder({{1830, false}, {1825, true}, {1800, false}, {1799, true}}, 1);
  CheckEveryOrder({{1830, false}, {1825, false}, {1800, false}, {1799, true}}, 0);

  // No deferral if an eligible exclusive page already exists. Otherwise
  // use the oldest upcoming exclusive age, regardless of traversal order.
  CheckEveryOrder({{1810, false}, {1800, true}, {1799, true}, {1780, true}}, 1);
  CheckEveryOrder({{1820, false}, {1800, false}, {1790, true}, {1789, true}},
                  0, true);
  // Closer to the second shared page is not closer to the deadline.
  CheckEveryOrder({{1820, false}, {1800, false}, {1789, true}, {1788, true}}, 0);
}

// Use a duration with the same precision as base::TimeDelta. A one-tick
// difference must survive subtraction before comparing against the window.
void CheckWindowPrecision() {
  using namespace std::chrono_literals;
  using Age = std::chrono::microseconds;
  performance_manager::policies::PhoneDiscardRank<const int*, Age> rank;
  const int a = 1, b = 2, c = 3;
  rank.Consider(&a, 1800s, true);
  assert(rank.Select(30s) == &a);
  rank.Consider(&b, 1830s + 1us, false);
  assert(rank.Select(30s) == &b);
  rank.Consider(&c, 1800s + 1us, true);
  assert(rank.Select(30s) == &c);
  assert(rank.Oldest() == &b);
  assert(rank.Select(30s - 1us) == &b);
}

// Each wakeup starts a new scan. Even a scan one tick before the deadline
// must keep the original deadline instead of starting another full window.
void CheckFixedDeadline() {
  using namespace std::chrono_literals;
  using Age = std::chrono::microseconds;
  using TimedRank =
      performance_manager::policies::PhoneDiscardRank<const int*, Age>;
  constexpr Age minimum = 1800s;
  constexpr Age window = 30s;
  const int shared = 1, exclusive = 2;
  for (Age elapsed : {0us, 7s + 5us, window - 1us}) {
    TimedRank pending;
    pending.Consider(&shared, minimum + elapsed, false);
    pending.ConsiderUpcoming(minimum - window + elapsed);
    assert(pending.ShouldWait(minimum, window));
    assert(!pending.ShouldWait(minimum, window - 1us));
    const Age delay = minimum + window - pending.OldestAge();
    assert(delay > 0us && elapsed + delay == window);
  }
  TimedRank due;
  due.Consider(&shared, minimum + window, false);
  due.ConsiderUpcoming(minimum - 1us);
  assert(!due.ShouldWait(minimum, window));
  due.Consider(&exclusive, minimum, true);
  assert(!due.ShouldWait(minimum, window));
  assert(due.Select(window) == &exclusive);
}

}  // namespace

int main() {
  Rank rank;
  assert(!rank.Oldest());
  assert(!rank.Select(30));
  const int a = 1, b = 2, c = 3, d = 4;
  rank.Consider(&a, 1800, false);
  rank.Consider(&b, 1800, false);
  assert(rank.Select(30) == &a);
  rank.Consider(&c, 1800, true);
  rank.Consider(&d, 1800, true);
  assert(rank.Select(0) == &c);
  assert(rank.Oldest() == &a);
  CheckBoundedWait();
  CheckWindowPrecision();
  CheckFixedDeadline();

  // Include the edge of the window and exclude the next second.
  CheckEveryOrder({{1880, false}, {1850, true}, {1860, false}, {1820, true}}, 1);
  CheckEveryOrder({{1881, false}, {1850, true}, {1860, false}, {1820, true}}, 0);

  // Adjacent gaps are only 20 seconds. Don't slide the window along the chain.
  CheckEveryOrder({{1880, false}, {1860, true}, {1840, true}, {1820, true}}, 1);
  CheckEveryOrder({{1880, false}, {1860, false}, {1840, true}, {1820, true}}, 0);
  CheckEveryOrder({{1820, false}, {1860, false}, {1880, false}, {1840, false}}, 2);
  CheckEveryOrder({{1820, true}, {1860, true}, {1880, true}, {1840, true}}, 2);
}
