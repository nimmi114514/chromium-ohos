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

### Known-dead child cleanup

The server still owns each child and collects its raw wait status. For
Chromium's known-dead path the browser uses a dedicated signal request.
On a successful SIGKILL the server reaps immediately and can briefly wait
for SIGCHLD while monitoring the control socket. It checks all owned
children after each wakeup, including unrelated exits. The 2 ms budget
limits this extra wait in the server. Scheduling, IPC and the browser's
existing fallback wait can add latency. Ordinary signal and wait requests
keep their previous behavior. Build the adapter and engine together.

Run `bash phone/fork/tests/host.sh` from the port root for correctness.
The optional `bash phone/fork/tests/bench.sh` compares 300 alternating
pairs of ordinary and known-dead signal requests on the same server.
It times the request through collection of the real SIGKILL status for
a test fixture. There is no performance pass threshold. This measures
Linux host cleanup latency only. It excludes launching a replacement
renderer and redrawing a page on a phone.

### Optional V8 layout trial

The phone build flag `--phone-v8-39bit` requires `--experimental-phone-fork`.
Apply `v8-sandbox.patch` after `discard.patch` only in that phone overlay.
The layout follows the [Lumie 159 ARM64 patch](https://github.com/miramira8295/chromium-hmos/blob/c535d47eb0bdc8b959f4d318b2efacd88fdf04d2/patches/ohos-v8-sandbox-39bit-159.patch)
under the same Chromium BSD terms. It sets one shared layout define for
the ARM64 target and the cross snapshot generator. Package the external
snapshot from that build with its matching engine. This only changes V8's
virtual address space layout. It does not provide an isolated process UID.

See [the separate strict launch experiment](isolated/README.md) for the
native appspawn API tests. Its overlay is excluded from both phone builds.

For an instrumented experiment only, apply
[`diagnostics/v8-reservation.patch`](diagnostics/v8-reservation.patch)
last in a disposable arm64 phone overlay. Rebuild and keep the resulting
libraries, resources and snapshot separate. The normal build scripts never
apply this patch. It records aggregate reservation sizes, errors, retries,
resource limits and process roles during V8 initialization. It does not
record addresses. Use the HAP repository's
`phone/experiments/phone_fork/bench/v8-check.md` with an isolated test
profile and loopback debugging. Verify that the normal build contains
neither the test flags nor the `V8.Sandbox.OhosTrial.` prefix.

### Optional background memory experiment

Apply [`diagnostics/background-reclaim.patch`](diagnostics/background-reclaim.patch)
last in a disposable phone fork overlay. It is excluded from normal builds.
The feature is disabled by default. For an A/B trial add
`PhoneForkBackgroundMemoryReclaim` to the existing browser feature list
only for the experimental group. Preserve the existing entries and compare
both groups on the same instrumented engine.

When a main frame detaches in a hidden, backgrounded fork renderer, the
prototype schedules at most one pending 10-second timer per renderer. It
cancels on becoming visible or foregrounded. At expiry it checks both states
again and requires a surviving main frame. It calls PartitionAlloc's
`ReclaimFast()` once and records a `base` trace event. This can return free
allocator pages. It does not request V8 GC, freeze a task, or reclaim a
live worker heap. A main frame can detach for reasons other than tab discard.
Test event latency, foreground transitions, media and active workers as well
as PSS. Patch replay and arm64 compiler syntax checks passed. GN, linking
and on-device effect remain unverified.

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

The same script runs `tests/discard_rank.cc` against the standalone
selector. It checks empty input, ties, traversal order and the preference
window down to a microsecond. Frame ownership, lock notifications and
actual discards require a running browser.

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

For a sequence check on a test phone, use the isolated profile procedure
in the HAP repository's `phone/experiments/phone_fork/bench/README.md`.
Check each renderer's `MemoryPressureListenerRegistry::SetMemoryPressureLevel`
events in the `memory_pressure` trace category. Match the levels and times
to the simulated transitions. Blink's `MemoryPurgeManager` can also issue
a local critical notification after a random background delay. Counting
events alone cannot establish their source. Simulating browser notifications
does not exercise the OHOS available-memory evaluator or the system killer.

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
regular HTTP(S) tabs. By default, a tab must have spent at least 30 minutes
hidden and on its current navigation. Each scan can discard at most one
page. Active downloads schedule a retry in five minutes. No page pointer
survives a scan.

Chromium checks `PROACTIVE` eligibility again at discard time. Keep its
form, editing, audio, capture, site, notification and extension protections.
Also check for pending closes, POST, pending navigation, beforeunload,
sign-in, passkey recovery, related windows, media and locks. The UI reuses
the existing tab activation and reload path. A discarded document loses
its JS state. A renderer shared with another page may stay alive.

The selector ranks only eligible pages. Age is the shorter of the time
hidden and the time since the last navigation. The oldest page with an
exclusive main renderer gets priority if it is at most 30 seconds younger
than the oldest eligible page. Otherwise the oldest eligible page wins.
Tracking both ages separately keeps this window anchored to the oldest
page for the entire scan. Equal ages within a group keep the first match.

At the first age deadline, two pages hidden a few seconds apart may
otherwise never compete. If only shared candidates qualify, an exclusive
page still inside the age window can defer the decision until the oldest
eligible page reaches the minimum plus 30 seconds. The prospective page
must pass the other checks. A premature wakeup keeps the same deadline
while that oldest page remains eligible. The next scan starts from scratch.
No prospective page can be discarded before it qualifies.

An exclusive main renderer must host the active primary main frame, have
no workers and have a nonempty set of frames all belonging to that page.
Even a subframe from another page rules it out. The page can still have
frames in other processes. This preference uses frame and worker ownership
only. It neither estimates memory savings nor requests a process exit.

If all old tabs hold locks, a scan can finish with no timer pending. When
a hidden regular tab no longer holds any Web Lock or blocking IndexedDB
lock, the policy schedules another scan in 30 seconds, keeping an earlier
pending scan if present. This delay is independent of the ranking window.
The scan checks all protections again, including locks acquired in the
meantime. Releasing a lock never selects a specific tab for eviction.

Measure the renderer PSS sum separately from the browser's PSS and check
the actual frame placement. Chromium can keep the process count constant
when memory falls, or reload a discarded page before its memory has been
returned to the system. The lock checks use page-level notifications.

In the fork browser, DedicatedWorker feature requests are bound to the
creating document's existing frame observer. A nested worker resolves
the same ancestor. If the document has gone away at bind time, no
observer is attached. Overlapping window and dedicated worker Web Lock
requests share Chromium's first-use and last-release notifications.
This also feeds the freezing policy even when the extra proactive policy
is disabled. Pending requests can extend protection. The signal is not
an exact count of granted locks.

SharedWorker and ServiceWorker keep their upstream binders. Their locks
do not necessarily protect a client page. A worker in the main renderer
rules out the exclusive preference but does not by itself block eviction.
Blocking IndexedDB signals follow a separate document-based path.

### Urgent discards and diagnostics

OHOS uses Chromium's ten-minute recent-visibility window for urgent
discards. In the phone fork experiment the eligibility check also protects
a committed or pending top-level POST, an uncommitted primary main-frame
navigation, and the mobile UI's pending-close, hub, Chrome sign-in and
passkey recovery tabs. Renderer-initiated POST requests may still show
GET in the pending entry. The navigation check covers that transition.
This leaves Chromium's normal selection and its urgent pressure handler
in place. It does not change forced discards or the separate policy for
frozen pages with growing memory.

The experimental overlay includes the three DiscardsUI Mojo binders for
OHOS to match the existing WebUI registration. They are scoped to that
controller. The internal debug pages setting is unchanged. A per-tab
urgent discard from `chrome://discards` skips recent-visibility protection.
Check discard count, document state and requests independently. This
test cannot establish behavior under real system pressure.

Within one details provider, row IDs follow live page nodes across
refreshes. A new or replacement node receives a new ID. Actions on a
stale row are ignored, including the auto-discardable toggle. Closing
the Mojo pipe releases the provider and its weak references.

### Short proactive trials

For isolated tests, `minimum_hidden_seconds` accepts 60 to 86400.
Values under ten minutes replace the upstream recent-visibility interval
with the explicitly checked trial interval and enable aggregate diagnostic
counts. Keep that override out of normal builds. Test a form and POST
before the heavy GET page so their age alone cannot explain retention.
In short trials, `exclusive` describes the selected main renderer and
`preferred` indicates that the selection differs from the oldest eligible
page. Check the subsequent `discarded` result and the page on activation
to confirm the outcome. A short trial logs `wait_ms` when the first
eligible shared candidate is deferred for a nearby exclusive page.
