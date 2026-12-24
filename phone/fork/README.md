# Experimental phone launcher

The fork service in `fork_server_ohos.{cc,h}` is adapted from
[miramira8295/chromium-hmos, hmos-158-adapter](https://github.com/miramira8295/chromium-hmos/tree/hmos-158-adapter/overlay/base/process)
(original source blobs a5a2da7 and 01da50d). Copyright The Chromium Authors.
See [LICENSE](LICENSE) for the upstream BSD terms. This port uses the OHOS
adapter's own ChildMain entry and a separate namespace.

Only use with the opt-in phone experiment. A separate address space with the
application UID does not provide renderer security isolation. The official
NativeChildProcess path remains separate.

## Build and tests

On the phone overlay, apply `adapter.patch`, `lifecycle.patch`, `renderer.patch` and
`pressure.patch` in that order after
the HAP repository's phone UI and this repository's media patches.
Copy the top-level C++ sources and headers into
`ohos/adapter/multiprocess/`. The HAP repository's
`phone/build-engine.sh` does this only for `--experimental-phone-fork`.
Do not apply the patches to the desktop checkout.

The browser requests one early server before ChromeMain. The server is
the direct parent of each child and owns its wait status. The adapter
transfers descriptors over a private socket and accepts only renderer
and utility arguments. Diagnostic stages use shared memory. The GPU stays
in the browser. The experiment declines an isolated-child build. It cannot
supply an appspawn security context or guarantee process-local system
libraries will be safe after fork.

Run `bash phone/fork/tests/host.sh` from the port root with the prepared
source tree on Linux. It checks descriptor transfer, child identity,
ordinary exits, signal exits, polling, rejection of unrelated PIDs and
one-shot shutdown. It also checks pressure acknowledgements and preservation
of terminal error details. It does not start Chromium or call phone services.

The 70 RS experiment keeps NetworkService in the browser via Chromium
158's Android default, NetworkServiceInProcess2. The adapter snapshots
the system font file names before starting the service. In fork children,
Skia opens files independently, with its normal enumeration as a fallback.
The snapshot does not reflect changes to installed fonts during the session.
See the HAP repository's phone/experiments/phone_fork for measurements.

## Renderer activity and memory pressure

`CrForkRoles` samples regular browser contexts about 4 and 45 seconds after
launch requests. Each interval has at most one pending sample. Counts are
per live renderer, except `primary` which counts primary main frames.
Categories can overlap. For example, `extworker` is the intersection of
extension processes and running service worker processes. `component`
counts extensions in component locations. No extension names, identifiers,
site keys or URLs are emitted. `CrForkReuse` reports cumulative non-worker
allocations made through GetProcessHostForSiteInstance. An unassigned
allocation can later host a committed page. Assignment counts do not
measure the number of live processes.

The OHOS browser already samples available physical memory. Upstream 158
only forwards RenderProcessHost pressure callbacks on Android and CastOS.
In the opt-in phone browser, forward the listener's initial level and
subsequent notifications to the existing ChildProcess Mojo interface.
The renderer dispatches these on its main thread through the Chromium
listener registry. This does not forcibly collect V8 heaps or discard
tabs. A connected child can acknowledge dispatch in the existing shared
status word. At stage 9, detail 1, 2 or 3 denotes none, moderate or
critical respectively. Zero means no acknowledgement at sampling time.
The server's delayed status check is a sample, not an event stream.
The host test exercises status reporting without simulating real system
pressure or asserting a particular amount of memory reclaimed.
