#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
src=$(realpath ../../../src)
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
compiler="$src/third_party/llvm-build/Release+Asserts/bin/clang++"
flags=(-std=c++20 -O2 -Wall -Wextra -Werror -Wno-ignored-attributes -Wno-unknown-attributes
       -Wno-availability -idirafter "$src/ohos_sdk/openharmony/native/sysroot/usr/include")
"$compiler" "${flags[@]}" discard_rank.cc -o "$build/discard_rank"
"$build/discard_rank"
"$compiler" "${flags[@]}" known_dead_reap.cc -pthread -ldl -o "$build/known_dead_reap"
timeout 15 "$build/known_dead_reap"
"$compiler" "${flags[@]}" -fPIC -shared child.cc -o "$build/fixture.so"
"$compiler" "${flags[@]}" launcher.cc ../fork_server_ohos.cc -rdynamic -pthread -ldl -o "$build/launcher"
timeout 15 "$build/launcher" "$build/fixture.so"
TEST_PRELOAD=1 timeout 15 "$build/launcher" "$build/fixture.so"
TEST_THREADED_DSO=1 timeout 15 "$build/launcher" "$build/fixture.so"
TEST_MISSING_DSO=1 timeout 15 "$build/launcher" "$build/fixture.so"
