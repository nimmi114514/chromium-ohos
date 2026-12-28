#!/usr/bin/env bash
set -euo pipefail
if (( $# != 0 && $# != 3 )); then
  echo "Usage: host.sh [HAP RESOURCE_DIR LOCALE]" >&2
  exit 2
fi
invocation_dir="$PWD"
cd "$(dirname "$0")"
src=$(realpath ../../../src)
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
export TMPDIR="$build"
compiler="$src/third_party/llvm-build/Release+Asserts/bin/clang++"
mp=ohos/adapter/multiprocess
native=$mp/native_child_process
mkdir -p "$build/$native" "$build/$mp/command_line"
cp "$src/$mp"/command_line/command_line_helper.{cc,h} "$build/$mp/command_line/"
cp "$src/$native"/native_child_process_{args_wrapper,configs_wrapper,library,main}.{cc,h} \
  "$build/$native/"
patch --batch --fuzz=0 -d "$build" -p1 < ../isolated-launch.patch
# Only this fixture uses a pristine ChildMain. The fork adapter owns its entry.
patch --batch --fuzz=0 -d "$build" -p1 < host-child-main.patch
"$compiler" -std=c++20 -O2 -Wall -Wextra -Werror \
  -Wno-ignored-attributes -Wno-unknown-attributes -Wno-availability \
  -I"$build" -I"$src" -idirafter "$src/ohos_sdk/openharmony/native/sysroot/usr/include" \
  host_test.cc "$build/$native"/*.cc "$build/$mp/command_line/command_line_helper.cc" \
  -o "$build/test"
if (( $# == 0 )); then
  for resource in icudtl.dat snapshot_blob.bin locale.pak resources.pak \
      chrome_100_percent.pak chrome_200_percent.pak; do
    printf '%s\n' "$resource" > "$build/$resource"
    set -- "$@" "$build/$resource"
  done
  "$build/test" "$@"
else
  hap=$1
  resources=$2
  [[ "$hap" = /* ]] || hap="$invocation_dir/$hap"
  [[ "$resources" = /* ]] || resources="$invocation_dir/$resources"
  python3 -B check_resources.py --run-host "$build/test" "$hap" "$resources" "$3"
fi
echo "Isolated renderer launch host tests passed"
