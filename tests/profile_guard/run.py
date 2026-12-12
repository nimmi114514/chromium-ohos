"""Compile and run the Linux host regression against the shipped adapter patch."""

from pathlib import Path
import subprocess
import tempfile


def main():
    tests = Path(__file__).resolve().parent
    patch = tests.parents[1] / "patches/0006-ohos-native-adapter.patch"
    source = "ohos/adapter/web_entry/profile_directory_guard"
    with tempfile.TemporaryDirectory(prefix="ohos-profile-guard-") as directory:
        build = Path(directory)
        subprocess.run(["git", "init", "--quiet"], cwd=build, check=True)
        subprocess.run(
            ["git", "-c", "core.whitespace=cr-at-eol", "apply",
             f"--include={source}.cc", f"--include={source}.h", str(patch)],
            cwd=build, check=True)
        subprocess.run(
            ["c++", "-std=c++20", "-pthread", "-Wall", "-Wextra", "-Werror",
             "-I.", f"{source}.cc", str(tests / "profile_guard_test.cc"),
             "-o", "profile_guard_test"], cwd=build, check=True)
        subprocess.run([build / "profile_guard_test", build], cwd=build,
                       check=True, timeout=30)
    print("PASS: interprocess lock, startup contention and lock release")


if __name__ == "__main__":
    main()
