#!/usr/bin/env python3
"""Exercise the fork's actual page-save tokens, callbacks and discard checks."""
from pathlib import Path
import subprocess
import tempfile


def main():
    fork = Path(__file__).resolve().parents[1]
    source = '\n'.join(line[1:] for line in (fork / 'discard.patch').read_text().splitlines()
                       if line.startswith((' ', '+')))

    def section(start, stop):
        pos = source.index(start)
        return source[pos:source.index(stop, pos)]

    harness = FAKES + section('class PhoneSaveActivity :', '// Keep ownership') + """
class PhoneSaveTarget {
 public:
  int path() const { return 1; }
  void OnDownloadUpdated(download::DownloadItem*) {}
""" + section('  static void Track(', '\n  }') + """
  }
""" + section(' private:\n  static inline constexpr char kKey', '  base::FilePath path_;') + """
};
""" + section('bool chrome::IsSavingPhonePage(', '#endif') + """
auto ReservePath(content::WebContents* web_contents, download::DownloadItem* item) {
  bool can_save_as_complete = true;
  BrowserWindowInterface* browser = nullptr;
  content::SavePackagePathPickedCallback callback{item};
  return """ + section('base::BindOnce([](bool archive,', 'std::move(callback)));') + """
      std::move(callback));
}
bool Protected(content::WebContents& page, DiscardReason discard_reason) {
  auto* page_node = &page;
  auto result = CanDiscardResult::kEligible;
  auto add_reason_and_update_result = [&](CannotDiscardReason, CanDiscardResult r) { result = r; };
""" + section('  if ((discard_reason == DiscardReason::URGENT', '  // Record metrics') + """
  return result == CanDiscardResult::kProtected;
}
""" + CASES
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / 'page_save'
        subprocess.run(['c++', '-std=c++20', '-Wall', '-Wextra', '-Werror', '-x', 'c++',
                        '-', '-o', exe], input=harness, text=True, check=True)
        subprocess.run([exe], check=True)


FAKES = r"""
#include <cassert>
#include <functional>
#include <memory>
#include <utility>

namespace ohos::phone_fork {
bool enabled = true;
bool IsPhoneForkBrowser() { return enabled; }
}

namespace base {
struct OnceClosure : std::function<void()> {
  using std::function<void()>::function;
  void Run() && { std::exchange(*this, {})(); }
};
struct ScopedClosureRunner {
  OnceClosure f;
  ScopedClosureRunner() = default;
  explicit ScopedClosureRunner(OnceClosure cb) : f(std::move(cb)) {}
  ScopedClosureRunner(ScopedClosureRunner&&) = default;
  ScopedClosureRunner& operator=(ScopedClosureRunner&&) = default;
  ~ScopedClosureRunner() { if (f) std::move(f).Run(); }
};
template<class T> using WeakPtr = std::shared_ptr<int>;
template<class T> struct WeakPtrFactory {
  explicit WeakPtrFactory(T* t) : ptr(t, [](T*) {}) {}
  std::shared_ptr<T> ptr;
  std::weak_ptr<T> GetWeakPtr() { return ptr; }
};
template<class T> auto BindOnce(void (T::*method)(), std::weak_ptr<T> ptr) {
  return [ptr, method] { if (auto t = ptr.lock()) (t.get()->*method)(); };
}
template<class... T> auto BindOnce(T&&... values) {
  return std::bind_front(std::forward<T>(values)...);
}
}
#define PAGE_USER_DATA_KEY_DECL()
#define PAGE_USER_DATA_KEY_IMPL(Type)
struct BrowserWindowInterface { std::shared_ptr<int> GetWeakPtr() { return {}; } };
namespace download {
struct DownloadItem {
  std::shared_ptr<void> owner;
  template<class T> void SetUserData(const char*, std::unique_ptr<T> value) {
    owner = std::move(value);
  }
  void AddObserver(void*) {}
};
}
namespace content {
struct Page { std::shared_ptr<void> data; };
template<class T> struct PageUserData {
  explicit PageUserData(Page&) {}
  static T* GetForPage(Page& p) { return static_cast<T*>(p.data.get()); }
  static T* GetOrCreateForPage(Page& p) {
    if (!p.data) p.data.reset(new T(p));
    return GetForPage(p);
  }
};
struct Entry { bool post = false; bool GetHasPostData() const { return post; } };
struct WebContents {
  Page page;
  Entry committed, pending;
  bool navigating = false, transient = false;
  Page& GetPrimaryPage() { return page; }
  struct Weak { WebContents* ptr; WebContents* get() { return ptr; } };
  Weak GetWebContents() { return {this}; }
  auto& GetController() { return *this; }
  Entry* GetLastCommittedEntry() { return &committed; }
  Entry* GetPendingEntry() { return &pending; }
  bool HasUncommittedNavigationInPrimaryMainFrame() { return navigating; }
};
enum SavePageType { SAVE_PAGE_TYPE_AS_MHTML, SAVE_PAGE_TYPE_AS_ONLY_HTML };
struct SavePackagePathPickedParams { int file_path; SavePageType save_type; };
struct SavePackagePathPickedCallback {
  download::DownloadItem* item;
  template<class F> void Run(SavePackagePathPickedParams params, F f) {
    assert(params.save_type == SAVE_PAGE_TYPE_AS_MHTML);
    if (item) std::move(f)(item);
  }
};
}
namespace chrome {
void NotifyPhonePageSave(int*, const char*) {}
bool IsSavingPhonePage(content::WebContents*);
void WatchPendingPhonePageSave(content::WebContents*, base::OnceClosure);
bool IsProtectedPhoneTab(content::WebContents* contents) { return contents->transient; }
}
enum class DiscardReason { URGENT, PROACTIVE, SUGGESTED, EXTERNAL, FROZEN_WITH_GROWING_MEMORY };
enum class CannotDiscardReason { kPhoneNonRestorableState };
enum class CanDiscardResult { kEligible, kProtected };
"""

CASES = r"""
int main() {
  using enum DiscardReason;
  content::WebContents tab, other;
  download::DownloadItem a, b;
  auto target = [] { return std::make_unique<PhoneSaveTarget>(); };
  auto check = [&](bool expected) {
    for (auto reason : {PROACTIVE, URGENT}) {
      assert(Protected(tab, reason) == expected);
      assert(!Protected(other, reason));
    }
    for (auto reason : {SUGGESTED, EXTERNAL, FROZEN_WITH_GROWING_MEMORY})
      assert(!Protected(tab, reason));
  };

  // No fork: no page data, even while a save target exists.
  ohos::phone_fork::enabled = false;
  ReservePath(&tab, &a)(target());
  assert(!tab.page.data);
  check(false);
  a.owner.reset();
  ohos::phone_fork::enabled = true;

  // Dropped UI reply, failed path allocation and cancelled item creation.
  int finished = 0;
  auto watch = [&] { chrome::WatchPendingPhonePageSave(&tab, [&]{ ++finished; }); };
  { auto pending = ReservePath(&tab, &a); check(true); watch(); }
  check(false);
  assert(finished == 1);
  auto failed = ReservePath(&tab, &a);
  watch();
  std::move(failed)(nullptr);
  check(false);
  assert(finished == 2);
  auto cancelled = ReservePath(&tab, nullptr);
  watch();
  std::move(cancelled)(target());
  check(false);
  assert(finished == 3);

  // Independent overlapping saves. Ending one may not release the other.
  auto pending = ReservePath(&tab, &a);
  check(true);
  ReservePath(&tab, &b)(target());
  std::move(pending)(target());
  assert(a.owner && b.owner);
  chrome::WatchPendingPhonePageSave(&tab, []{ assert(false); });
  watch();  // A new scan replaces its predecessor.
  a.owner.reset();
  check(true);
  assert(finished == 3);
  b.owner.reset();
  check(false);
  assert(finished == 4);

  // An older reply completing after navigation must not mark the new page.
  auto stale = ReservePath(&tab, &a);
  watch();
  content::Page old = std::move(tab.page);
  check(false);
  std::move(stale)(target());
  check(false);
  ReservePath(&tab, &b)(target());
  watch();
  old.data.reset();
  a.owner.reset();
  assert(finished == 4);  // No notification from a destroyed document.
  check(true);
  b.owner.reset();
  check(false);
  assert(finished == 5);
  watch();  // Watching an idle page does not subscribe to future saves.
  ReservePath(&tab, &a)(target());
  a.owner.reset();
  assert(finished == 5);

  for (bool* flag : {&tab.committed.post, &tab.pending.post, &tab.navigating, &tab.transient}) {
    *flag = true;
    check(true);
    *flag = false;
    check(false);
  }
}
"""


if __name__ == '__main__':
    main()
