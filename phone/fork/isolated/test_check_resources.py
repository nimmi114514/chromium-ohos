# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import hashlib
import io
import os
import stat
from pathlib import Path
import tempfile
import unittest
import warnings
import zipfile
from contextlib import redirect_stderr, redirect_stdout

from check_resources import CheckFailed, check, main, verified_resources


class CheckResourcesTest(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.hap = self.root / "synthetic.hap"
        self.staging = self.root / "staged"
        (self.staging / "locales").mkdir(parents=True)
        self.resources = {
            "icudtl.dat": b"icu",
            "snapshot_blob.bin": b"snapshot",
            "locales/zh-CN_FEMININE.pak": b"locale",
            "resources.pak": b"common" * (1 << 18),
            "chrome_100_percent.pak": b"100",
            "chrome_200_percent.pak": b"200",
        }
        for name, data in self.resources.items():
            (self.staging / name).write_bytes(data)
        self.write_hap()

    def write_hap(self):
        with zipfile.ZipFile(self.hap, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in self.resources.items():
                archive.writestr(f"resources/resfile/{name}", data)
            archive.writestr("resources/resfile/locales/en-US.pak", b"ignore")
            archive.writestr("other/unrelated", b"ignore")

    def verify(self, locale="zh-CN_FEMININE"):
        return check(self.hap, self.staging, locale)

    def test_matches_and_returns_metadata(self):
        matches = self.verify()
        self.assertEqual(set(matches), {"icu", "v8", "locale", "common",
                                        "scale100", "scale200"})
        common = self.resources["resources.pak"]
        self.assertEqual(matches["common"],
                         (len(common), hashlib.sha256(common).hexdigest()))

    def test_rejects_wrong_contents_even_with_same_size(self):
        (self.staging / "snapshot_blob.bin").write_bytes(b"wrongV8!")
        with self.assertRaisesRegex(CheckFailed, "^v8$"):
            self.verify()

    def test_rejects_empty_resource(self):
        self.resources["icudtl.dat"] = b""
        (self.staging / "icudtl.dat").write_bytes(b"")
        self.write_hap()
        with self.assertRaisesRegex(CheckFailed, "^icu$"):
            self.verify()

    def test_rejects_missing_and_duplicate_members(self):
        pack = "chrome_200_percent.pak"
        del self.resources[pack]
        self.write_hap()
        with self.assertRaisesRegex(CheckFailed, "^scale200$"):
            self.verify()
        with zipfile.ZipFile(self.hap, "a") as archive:
            archive.writestr(f"resources/resfile/{pack}", b"200")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                archive.writestr(f"resources/resfile/{pack}", b"200")
        with self.assertRaisesRegex(CheckFailed, "^scale200$"):
            self.verify()

    def test_rejects_missing_staged_resource_and_sanitizes_output(self):
        (self.staging / "chrome_100_percent.pak").unlink()
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main([self.hap, self.staging, "zh-CN_FEMININE"])
        self.assertEqual(status, 1)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), "scale100 failed; verified 0\n")

    def test_holds_verified_descriptor_at_start_of_file(self):
        original = self.staging / "icudtl.dat"
        with verified_resources(self.hap, self.staging, "zh-CN_FEMININE") as (
            _, descriptors
        ):
            fd = descriptors["icu"]
            original.rename(self.staging / "original")
            original.write_bytes(b"new")
            self.assertEqual(os.read(fd, 3), b"icu")
            self.assertEqual(len(descriptors), 6)
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_rejects_symlinked_resource_directories(self):
        locales = self.staging / "locales"
        renamed = self.staging / "moved"
        locales.rename(renamed)
        locales.symlink_to(renamed, target_is_directory=True)
        with self.assertRaisesRegex(CheckFailed, "^locale$"):
            self.verify()

        moved_root = self.root / "moved"
        self.staging.rename(moved_root)
        self.staging.symlink_to(moved_root, target_is_directory=True)
        with self.assertRaisesRegex(CheckFailed, "^input$"):
            self.verify()

    def test_rejects_hap_symlink_entry(self):
        with zipfile.ZipFile(self.hap, "w") as archive:
            for name, data in self.resources.items():
                member = zipfile.ZipInfo(f"resources/resfile/{name}")
                if name == "icudtl.dat":
                    member.create_system = 3
                    member.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(member, data)
        with self.assertRaisesRegex(CheckFailed, "^icu$"):
            self.verify()

    def test_rejects_multiple_roles_for_same_staged_file(self):
        self.resources["chrome_200_percent.pak"] = b"100"
        self.write_hap()
        scale_200 = self.staging / "chrome_200_percent.pak"
        scale_200.unlink()
        os.link(self.staging / "chrome_100_percent.pak", scale_200)
        with self.assertRaisesRegex(CheckFailed, "^scale200$"):
            self.verify()

    def test_rejects_symlink_and_locale_path(self):
        staged = self.staging / "icudtl.dat"
        outside = self.root / "outside"
        staged.rename(outside)
        staged.symlink_to(outside)
        with self.assertRaisesRegex(CheckFailed, "^icu$"):
            self.verify()
        with self.assertRaisesRegex(CheckFailed, "^locale$"):
            self.verify("../icudtl")
