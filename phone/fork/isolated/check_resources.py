#!/usr/bin/env python3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Compare the six renderer resources of a trusted HAP with a staging tree."""

import hashlib
import os
import re
import stat
import subprocess
import sys
import zipfile
import zlib
from contextlib import ExitStack, contextmanager


DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
HAP_PREFIX = "resources/resfile/"
READ_ERRORS = (OSError, EOFError, ValueError, RuntimeError, zipfile.BadZipFile,
               zlib.error)


class CheckFailed(Exception):
    """A sanitized check failure identified by role or input category."""


@contextmanager
def open_fd(name, flags, parent=None):
    fd = os.open(name, flags, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def fingerprint(stream, expected_size):
    digest = hashlib.sha256()
    size = 0
    while chunk := stream.read(min(1024 * 1024, expected_size - size + 1)):
        size += len(chunk)
        if size > expected_size:
            raise ValueError
        digest.update(chunk)
    return size, digest.hexdigest()


@contextmanager
def verified_resources(hap, resource_dir, locale):
    """Hold the exact verified read-only descriptors through the caller's use."""
    if not re.fullmatch(r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*", locale):
        raise CheckFailed("locale")

    resources = {
        "icu": "icudtl.dat",
        "v8": "snapshot_blob.bin",
        "locale": f"locales/{locale}.pak",
        "common": "resources.pak",
        "scale100": "chrome_100_percent.pak",
        "scale200": "chrome_200_percent.pak",
    }
    entries = {HAP_PREFIX + name: [] for name in resources.values()}
    matches = {}
    descriptors = {}
    files = set()
    category = "input"
    with ExitStack() as opened:
        try:
            with zipfile.ZipFile(hap) as archive, open_fd(
                resource_dir, DIRECTORY_FLAGS
            ) as root:
                for member in archive.infolist():
                    if member.filename in entries:
                        entries[member.filename].append(member)
                for role, name in resources.items():
                    category = role
                    candidates = entries[HAP_PREFIX + name]
                    if len(candidates) != 1 or candidates[0].file_size <= 0:
                        raise CheckFailed(role)
                    member = candidates[0]
                    if member.create_system == 3:
                        file_type = stat.S_IFMT(member.external_attr >> 16)
                        if file_type not in (0, stat.S_IFREG):
                            raise CheckFailed(role)
                    with archive.open(member) as stream:
                        expected = fingerprint(stream, member.file_size)
                    if expected[0] != member.file_size:
                        raise CheckFailed(role)
                    parent = root
                    if role == "locale":
                        parent = opened.enter_context(
                            open_fd("locales", DIRECTORY_FLAGS, root))
                        name = f"{locale}.pak"
                    fd = opened.enter_context(open_fd(name, FILE_FLAGS, parent))
                    info = os.fstat(fd)
                    identity = info.st_dev, info.st_ino
                    if (not stat.S_ISREG(info.st_mode) or
                            info.st_size != expected[0] or identity in files):
                        raise CheckFailed(role)
                    with os.fdopen(fd, "rb", closefd=False) as stream:
                        actual = fingerprint(stream, expected[0])
                    if actual != expected:
                        raise CheckFailed(role)
                    os.lseek(fd, 0, os.SEEK_SET)
                    files.add(identity)
                    matches[role] = expected
                    descriptors[role] = fd
        except READ_ERRORS:
            raise CheckFailed(category) from None
        yield matches, descriptors


def check(hap, resource_dir, locale):
    """Return per-role (size, SHA-256) metadata after every resource matches."""
    with verified_resources(hap, resource_dir, locale) as (matches, _):
        return matches


def main(args):
    fixture = None
    if len(args) == 5 and args[0] == "--run-host":
        fixture = args[1]
        args = args[2:]
    if len(args) != 3:
        print("Usage: check_resources.py [--run-host FIXTURE] HAP RESOURCE_DIR LOCALE",
              file=sys.stderr)
        return 2
    try:
        with verified_resources(*args) as (matches, descriptors):
            if fixture is not None:
                fds = tuple(descriptors.values())
                try:
                    result = subprocess.run(
                        [fixture, "--fds", *(str(fd) for fd in fds)],
                        pass_fds=fds, check=False)
                except OSError:
                    print("host fixture failed to start", file=sys.stderr)
                    return 1
                if result.returncode != 0:
                    print("host fixture failed", file=sys.stderr)
                    return 1
    except CheckFailed as error:
        print(f"{error} failed; verified 0", file=sys.stderr)
        return 1
    for role in matches:
        print(f"{role} matched")
    print(f"verified {len(matches)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
