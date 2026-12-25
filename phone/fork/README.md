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

On the phone overlay, apply `adapter.patch`, `lifecycle.patch`, `renderer.patch`,
`pressure.patch`, `recovery.patch` and `discard.patch` in that order after
the HAP repository's phone UI and this repository's media patches.
Copy the top-level C++ sources and headers into
`ohos/adapter/multiprocess/` and the headers in `discard/` into
`chrome/browser/performance_manager/policies/`. The HAP repository's
`phone/build-engine.sh` does this only for `--experimental-phone-fork`.
Do not apply the patches to the desktop checkout.

The browser requests one early server before ChromeMain. The server is
the direct parent of each child and owns its wait status. The adapter
transfers descriptors over a private socket and accepts only renderer
and utility arguments. Diagnostic stages use shared memory. The GPU stays
in the browser. The experiment declines an isolated-child build. It cannot
supply an appspawn security context or guarantee process-local system
libraries will be safe after fork.

### Sharing engine relocations

The experimental phone adapter starts the server before the browser creates
its loader. The server loads the packaged `libchrome_main_web.so` once with
the same flags as `SharedLibrary::open`. It retains the handle until exit
and verifies the entry symbol without calling it. Children inherit relocated
pages via copy-on-write and still use the existing child loader and entry
point. The browser loads its own copy independently. The IPC-only probe
does not preload the engine.

This uses the relocation sharing described in Chromium's
[Linux zygote design](https://chromium.googlesource.com/chromium/src/+/main/docs/linux/zygote.md).
Library constructors do run. The server prunes inherited descriptors before
and after loading and rejects startup if it cannot verify a single thread.
The browser's existing startup deadline and pre-ChromeMain fallback apply.
Keep V8, Profile creation and Chromium task runners out of the server.
Sibling processes inherit the same engine mapping layout. They still share
the application UID. This design supplies neither a Linux namespace sandbox
nor an OHOS isolated process token. Check cold start, constructor side
effects, FD ownership and long-running stability on each target system.

### System isolation requirements

Keep the separate phone probe under `phone/experiments/child_process` in
the HAP repository as the capability check. On the test phone an isolated
request with both setters accepted still failed at process creation. The
phone fork path refuses requests for an isolated child.

Before attempting a system-managed isolated renderer, audit
`ohos/adapter/multiprocess/child_process_manager.cc` separately. In 158
the general launcher can turn an isolated request into an ordinary one
when isolation is disabled at build time. Its named configuration path
logs a failed mode setter and proceeds to launch, and does not request a
distinct UID. For the isolation experiment require both settings to succeed
and verify the child identity and access boundaries before supplying
browser capabilities. Do not infer isolation from an accepted launch.

In 158 the OHOS renderer passes default `SandboxLinux::Options` to
`Sandbox::Initialize`. The default for `engage_namespace_sandbox` is false
and the phone service does not create a Chromium namespace sandbox.
An extra seccomp filter and NoNewPrivs on renderer main threads give
no evidence of a separate UID or an independent OHOS access token.

Run `bash phone/fork/tests/host.sh` from the port root with the prepared
source tree on Linux. It checks descriptor transfer, child identity,
ordinary exits, signal exits, polling, rejection of unrelated PIDs and
one-shot shutdown. It also checks pressure acknowledgements, preservation
of terminal errors, invalid descriptor handling, the child's signal mask
and reaping a burst of exits while the browser is idle. A fixture records
the PID running its constructor, checking both server preload and independent
child loading. Separate runs reject a missing library and a constructor
that starts a thread. The test does not start Chromium or call phone services.

Only the server blocks SIGCHLD. It waits for a message or a child exit with
`ppoll` and reaps its own children. The browser does not install a handler.
A rejected descriptor list on a local launch can leave the control channel
usable. A lost reply still invalidates the channel because the server may
have started the child already.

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
counts extensions in component locations. `held` counts extension worker
hosts with a recorded keepalive for that process. A zero count does not
guarantee the worker has no other pending work. No extension names, identifiers,
site keys or URLs are emitted. `CrForkReuse` reports cumulative non-worker
allocations made through GetProcessHostForSiteInstance. An unassigned
allocation can later host a committed page. Assignment counts do not
measure the number of live processes.

The experimental browser gives an otherwise unlimited spare renderer the
upstream Android spare timeout (60 seconds by default). The existing
spare manager handles adoption and removal. The timeout cannot discard
a live tab and does not change extension worker lifetimes.

After a main renderer failure, a hidden, inactive regular HTTP(S) tab can
request a reload on activation, as in Android TabWebContentsObserver.
The guard excludes pending navigations, POST entries, error documents,
virtual URLs, sign-in and passkey recovery tabs. Foreground errors retain
Chromium's reload UI. Memory eviction uses the separate discard path below.
The phone shell clears the old document's gesture and continuation state.
See the HAP repository's `phone/experiments/phone_fork/bench` for the
loopback controls and validation procedure.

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

### V8 size trial

The phone build option `--phone-v8-optimize-for-size` adds a private
marker consumed by `PrepareBrowser`. The adapter sets a single feature
list for ChromeMain and adds `V8Flag_optimize_for_size` only on successful
fork server startup with that marker. Chromium 158 forwards this override
to V8 through `gin/v8_initializer.cc` when permitted. The V8 flag limits
the semi-space size to 1 MiB. Do not infer GC pause length from JS execution
time. Keep the trial off for baselines and check the same workload and
rendering process counts on each side.

### Background tabs

The experimental browser installs `PhoneBackgroundTabDiscard` on the
performance manager graph. The normal urgent pressure handler stays in
place. The extra policy yields to Memory Saver when enabled and respects
the upstream switch disabling tab discards. It schedules a single timer
from page events. It only attempts proactive eviction above five live
regular HTTP(S) tabs. A tab must have spent at least 30 minutes hidden
and on its current navigation. The oldest eligible page goes first.
Attempts are spaced by at least 30 seconds. Active downloads defer a
scan by five minutes. No page pointer survives a scan.

Chromium checks `PROACTIVE` eligibility again at discard time. Keep its
form, editing, audio, capture, site, notification and extension protections.
Also check for pending closes, POST, pending navigation, beforeunload,
sign-in, passkey recovery, related windows, media and locks. The UI reuses
the existing tab activation and reload path. A discarded document loses
its JS state. A renderer shared with another page may stay alive.

For isolated tests, `minimum_hidden_seconds` accepts 60 to 86400.
Values under ten minutes replace the upstream recent-visibility interval
with the explicitly checked trial interval and enable aggregate diagnostic
counts. Keep that override out of normal builds. Test a form and POST
before the heavy GET page so their age alone cannot explain retention.
