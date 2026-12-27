#!/usr/bin/env python3
"""Verify OHOS passes its profile's group service to the sync controller builder."""
import argparse
from pathlib import Path
import subprocess
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parents[1] / 'src')
    source = parser.parse_args().source
    factory = (source / 'chrome/browser/sync/sync_service_factory.cc').read_text()
    start = factory.index('tab_groups::TabGroupSyncService* GetTabGroupSyncService(')
    function = factory[start:factory.index('\n}', start) + 2]
    call = next(line for line in factory.splitlines() if 'builder.SetTabGroupSyncService(' in line)
    # OHOS's Linux kernel does not imply Chromium's desktop IS_LINUX.
    harness = """
#include <cassert>
#define BUILDFLAG(flag) flag
#define IS_OHOS 1
#define CHECK assert
namespace tab_groups { struct TabGroupSyncService {}; }
struct Profile { tab_groups::TabGroupSyncService service; };
namespace tab_groups {
struct TabGroupSyncServiceFactory {
  static TabGroupSyncService* GetForProfile(Profile* p) { return &p->service; }
};
}
struct Builder {
  tab_groups::TabGroupSyncService* received = nullptr;
  void SetTabGroupSyncService(tab_groups::TabGroupSyncService* s) { received = s; }
};
""" + function + """
int main() {
  Profile profiles[2];
  for (auto& p : profiles) {
    Profile* profile = &p;
    Builder builder;
""" + call + """
    assert(builder.received == &profile->service);
  }
}
"""
    with tempfile.TemporaryDirectory() as folder:
        test = Path(folder) / 'group_sync'
        subprocess.run(['c++', '-std=c++17', '-x', 'c++', '-', '-o', test],
                       input=harness, text=True, check=True)
        subprocess.run([test], cwd=folder, check=True)


if __name__ == '__main__':
    main()
