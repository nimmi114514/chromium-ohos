#!/usr/bin/env python3
"""Exercise the unpacked-directory grant lifecycle without a device or a profile."""
import os
from pathlib import Path
import subprocess
import tempfile

src = Path(__file__).resolve().parents[1] / 'src'
browser = src / 'extensions/browser'
installer = (browser / 'unpacked_installer.cc').read_text()
loader = (src / 'chrome/browser/extensions/installed_loader.cc').read_text()
install = installer[installer.index('void UnpackedInstaller::LoadWithFileAccessOnFileThread'):]
startup = loader[loader.index('void InstalledLoader::LoadAllExtensions(Profile*'):]
register = installer[installer.index('void UnpackedInstaller::InstallExtension()'):]
assert (register.index('->OnExtensionInstalled(') < register.index('->CommitPendingWrite()') <
        register.index('std::move(callback_).Run('))
assert install.index('if (!LoadExtension(') < install.index('UnpackedDirectoryAccess::kPersist')
assert (startup.index('mojom::ManifestLocation::kUnpacked') <
        startup.index('UnpackedDirectoryAccess::kActivate') <
        startup.index('file_util::LoadExtension('))

harness = r'''
#include <cassert>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <memory>
#include <string>
#include "extensions/browser/unpacked_extension_access_ohos.h"

#define LOG(level) std::cerr
namespace base {
struct FilePath {
  std::string path;
  const auto& value() const { return path; }
  bool ReferencesParent() const { return path.find("/../") != std::string::npos; }
};
struct FreeDeleter { void operator()(void* p) const { free(p); } };
template<class T> T checked_cast(size_t value) { return static_cast<T>(value); }
}
enum { ERR_OK = 0, READ_MODE = 1 };
struct FileShare_PolicyInfo { char* uri; unsigned length, operationMode; };
struct FileShare_PolicyErrorResult { int code; };
const std::string dir = "/storage/Users/currentUser/Documents/My Extension";
const std::string uri = "file://docs/storage/Users/currentUser/Documents/My%20Extension";
bool persisted = false, active = false;
int saves = 0, releases = 0;
int OH_FileUri_GetUriFromPath(const char* path, unsigned length, char** out) {
  assert(std::string(path, length) == dir);
  *out = strdup(uri.c_str());
  return ERR_OK;
}
void CheckPolicy(const FileShare_PolicyInfo* p, unsigned n) {
  assert(n == 1 && p->operationMode == READ_MODE && std::string(p->uri, p->length) == uri);
}
int OH_FileShare_CheckPersistentPermission(const FileShare_PolicyInfo* p,
    unsigned n, bool** result, unsigned* count) {
  CheckPolicy(p,n);
  *result = static_cast<bool*>(malloc(sizeof(bool)));
  **result = persisted;
  *count = 1;
  return ERR_OK;
}
int OH_FileShare_PersistPermission(const FileShare_PolicyInfo* p, unsigned n,
    FileShare_PolicyErrorResult**, unsigned*) {
  CheckPolicy(p,n);
  ++saves;
  persisted = true;
  return ERR_OK;
}
int OH_FileShare_ActivatePermission(const FileShare_PolicyInfo* p, unsigned n,
    FileShare_PolicyErrorResult** errors, unsigned* count) {
  CheckPolicy(p,n);
  if (!persisted) {
    *errors = new FileShare_PolicyErrorResult{4};
    *count = 1;
    return 13900001;
  }
  active = true;
  return ERR_OK;
}
void OH_FileShare_ReleasePolicyErrorResult(FileShare_PolicyErrorResult* e, unsigned n) {
  assert(n == 1);
  delete e;
  ++releases;
}
'''
source = (browser / 'unpacked_extension_access_ohos.cc').read_text()
harness += source[source.index('namespace extensions {'):]
harness += r'''
int main() {
  using namespace extensions;
  using Access = UnpackedDirectoryAccess;
  UpdateUnpackedDirectoryAccess({"/data/storage/el2/base/files/x"}, Access::kPersist);
  UpdateUnpackedDirectoryAccess({"/storage/Users/../x"}, Access::kActivate);
  UpdateUnpackedDirectoryAccess({dir}, Access::kPersist);
  assert(persisted && !active);
  UpdateUnpackedDirectoryAccess({dir}, Access::kActivate);
  assert(active);
  UpdateUnpackedDirectoryAccess({dir}, Access::kPersist);
  assert(saves == 1);
  persisted = active = false;  // User revoked access before restart.
  UpdateUnpackedDirectoryAccess({dir}, Access::kActivate);
  assert(!active && !persisted && saves == 1 && releases == 1);
}
'''
with tempfile.TemporaryDirectory() as folder:
    exe = Path(folder) / 'test'
    subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++20', '-I', src,
                    '-x', 'c++', '-', '-o', exe], input=harness, text=True, check=True)
    result = subprocess.run([exe], check=True, capture_output=True, text=True)
    assert 'activate' in result.stderr and '13900001' in result.stderr
print('PASS: unpacked directory persistence, activation, reload and revocation')
