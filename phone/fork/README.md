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
`phone/build-engine.sh` applies these patches to mobile browser builds
starting with 1.1.4. The phone switch in Developer options defaults to off
and requires confirmation and a restart. Tablets automatically use native
children when supported and never request the fork service. Standalone probes
use `--probe-engine` to build without the fork patches.
Do not apply the patches to the desktop checkout.

On the same-UID path, the browser requests one early server before ChromeMain. The server is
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

On the 70 RS, six same-origin loopback documents used four renderers
overall in each trial. With the process diagnostics tab opened first,
both variants placed the six test documents in groups of 3, 2 and 1.
With diagnostics opened afterwards, the two control runs gave 2/2/1/1
and 3/2/1, and the two trial runs gave 2/2/1/1. The limited choice
selected the minimum in 10 of 10 decisions versus 7 of 10 in control.
Each of the five hidden documents did a bounded 620 ms task once in
each run. The front page had a frame gap over 50 ms in 3 of 15 tasks
in each variant. No default allocation change is justified by this sample.

### Host tests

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
resource limits and process roles during V8 initialization. The paired
histograms compare each actual request in bytes with the data limit at
both ends of initialization. They do not record addresses or establish
which mappings count toward that limit. Use the HAP repository's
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
as PSS. The arm64 experiment compiled and linked together with the V8
diagnostics. `Memory.OhosTrial.ReclaimEvent` distinguishes scheduling (1),
cancellation on visibility or foregrounding (2), a failed final check (3)
and a completed call (4). `Memory.OhosTrial.ReclaimUs` times only the call.
An invocation alone cannot establish whether any pages were returned.

### Optional background spare experiment

Apply [background-spare.patch](diagnostics/background-spare.patch) only
in a disposable phone fork overlay. For the experimental arm append
`PhoneForkReleaseSpareOnBackground` to the existing feature list. The
comparison arm uses the same build without the feature.

The browser records the spare IDs when it receives the background event
and checks once 500 ms later. Each window must have reported that it is
in the background, be minimized and inactive, and have only hidden tabs
without picture-in-picture. A visible renderer client, a known service
disconnect, a change in the spares or an ambiguous window cancels release.
Only the spare manager can release the unused hosts. Adoption, foreground
warm-up, extension workers and the existing 60-second timeout are unchanged.

Compare the process tree before hiding, while hidden and after a cross-site
navigation. Use the HAP repository's `spare.py --background-spare` on the
three cumulative snapshots. Treat an observed release and a later cold
navigation as separate events. Measure both memory and first paint.

### Extension worker idle checks

The phone fork overlay enables `PhoneForkRecheckWorkerIdle` by default.
It only applies to running extension workers in the fork browser when
installation or activation is the last outstanding request. A queued
external request, startup or warm-up callback, pending immediate termination,
or attached debugger excludes this extra check.

Blink can finish an install or activation event before the browser receives
the response. During this interval an extension keepalive may cancel the
idle timer. If the last external request finishes first, the browser still
sees the install or activation in flight. In this specific overlap the
phone browser asks Blink to check its queue again through the existing
`ClearKeepAlive` message. The event queue, keepalive sequence and browser
termination checks still decide when the worker stops.

For measurements apply [worker-idle.patch](diagnostics/worker-idle.patch)
after the standard phone fork overlays in a disposable build only. Use
separate fresh profiles with the same local MV3 fixtures in both arms. Add
`PhoneForkRecheckWorkerIdle` to `--disable-features` in the control arm.
Keep DevTools detached from the workers. Compare quiet installation and
acknowledged events, then sample the process tree after the idle deadline.

Only the diagnostic build records `Memory.OhosTrial.Worker.` and schedules
the delayed sample. Its counters cover extension workers only.

| Suffix | Buckets |
| --- | --- |
| `Started` | One per observed start |
| `LastExternal` | 1 normal clear, 2 installation, 3 activation, 4 other work |
| `Recheck` | 0 control, 1 experiment, recorded only for buckets 2 and 3 above |
| `StopCheck` | 1 stale sequence, 2 DevTools, 3 external request, 4 other work, 5 idle |
| `At45s` | 0 stopped or replaced, 1 DevTools, 2 external request, 3 queued external request, 4 other work, 5 renderer reported idle, 6 no browser work and no idle report |

The delayed sample uses a weak reference and compares the start token locally.
These are aggregate counts. A shared renderer can outlive one worker. Check
the fixture's event acknowledgements separately before interpreting a drop
in process count or PSS.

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

The phone fork overlay preserves the caller's `is_isolated_process` flag.
Both `LaunchProcess` overloads and the adapter entry reject such requests
before any fork, native, GPU, native-message or legacy dispatch. A build
with `ENABLE_ISOLATED_CHILD_PROCESS` and this experiment is rejected at
compile time. Ordinary system launches retain the default non-isolated
mode. The phone overlay also removes child command lines from launch logs.

On the phone fork path, RendererMain checks the renderer policy, rejects
switches that would disable the sandbox or its filter, and requires both
successful initialization and a running Chromium seccomp filter before
the renderer thread starts. This checks actual installation separately
from platform support. It cannot assign an independent application UID.
Before preloading the engine, the single-threaded server sets and reads
back [no_new_privs](https://docs.kernel.org/userspace-api/no_new_privs.html).
Failure aborts the handshake. Children inherit this restriction on gaining
privileges at exec. The browser is unchanged. This does not revoke existing
file permissions, change a process identity or filter system calls by itself.

The launch server must finish closing inherited application descriptors
before accepting requests. It validates the descriptors received over
the private socket before forking, rejecting directories, path-only
handles, invalid ID mappings and incomplete metadata. A rejected request
closes the received copies and leaves the browser and server connected.
The descriptor checks do not grant access to the browser profile or
prove that every regular file is safe to share.

The phone adapter also checks the channel mappings before dispatch and
again before registering the received descriptors. Both roles require one
Mojo stream endpoint. Only renderers receive the sandbox IPC endpoint,
which uses a sequenced-packet socket. Both ends must have unnamed local
addresses, matching `PlatformChannel` and `SandboxHostLinux`. The check
uses the keys from `content_descriptors.h` and leaves shared resource
keys alone.

Before choosing the launcher, the adapter tests both socket types for
[SO_PEERCRED](https://man7.org/linux/man-pages/man7/unix.7.html) support.
For each real channel, both ends of launch check the PID, effective UID
and effective GID recorded when the browser created the pair. The server
passes the browser PID captured before its own fork to each child.
The PID is independent of launch arguments and the child's immediate
parent PID. Unknown or mismatched credentials reject that launch. A
socket can change hands after creation, so this check cannot establish
who currently holds the other endpoint or isolate application permissions.

Desktop and non-experimental builds do not apply this overlay. Their 158
adapter can turn an isolated request into an ordinary one when isolation
is disabled at build time. Its named configuration path can continue
after a failed mode setter and does not request a distinct UID. A future
system launcher must require both settings to succeed and verify the child
identity before providing browser capabilities.

In 158 the OHOS renderer passes default `SandboxLinux::Options` to
`Sandbox::Initialize`. The default for `engage_namespace_sandbox` is false
and the phone service does not create a Chromium namespace sandbox.
An extra seccomp filter and NoNewPrivs on renderer main threads give
no evidence of a separate UID or an independent OHOS access token.

### Optional Data Decoder service test

Apply [decoder-smoke.patch](diagnostics/decoder-smoke.patch) in a disposable
phone fork overlay after the regular patches. Use a temporary profile with
`--ohos-phone-decoder-smoke`. The test also requires the phone UI and a
running fork server. Normal builds omit this patch. It leaves the service's
launch policy and permissions intact.

The browser creates one Data Decoder instance, observes only its process,
and queries each interface before sending the test payload. `CrForkDecoder`
reports stage names and bit masks for XML (1) and PNG (2). A successful
run has `launch=1 bound=3 reply=3 pass=3 lost=0` and no abnormal exit. It
checks the XML root and the single green pixel of a local image. The test
closes both remotes after completion or an eight-second deadline. An
isolated profile without the switch should produce no markers.

On a 70 RS the original process configuration passed both payloads and
the service exited normally. This checks transport and decoding only.
Test each proposed isolation change with the same fixture before adopting
it. A successful launch alone cannot establish that either interface works.

### Optional renderer thread observations

For a diagnostic build on the filter-mode test phone, apply
[renderer-thread-status.patch](diagnostics/renderer-thread-status.patch)
after the phone overlays in the disposable source tree. The default build
omits this patch. It leaves the filter policy unchanged. It makes no thread
enumeration request and creates no extra threads.

The process initialization counter
`Sandbox.OhosTrial.RendererMultithreadedStart` records whether the successful
renderer filter installation used the multithreaded path. Each existing
renderer startup hook reads only its calling thread's
[NoNewPrivs](https://man7.org/linux/man-pages/man2/PR_GET_NO_NEW_PRIVS.2const.html)
and [seccomp mode](https://man7.org/linux/man-pages/man2/PR_GET_SECCOMP.2const.html).
Use this diagnostic only where both getters are supported and allowed by
the platform and the renderer policy. Do not use it under strict seccomp.

Open a local document that starts a dedicated worker. Include subprocess
samples in `chrome://histograms/Sandbox.OhosTrial.` and check the suffixes
`Thread.Main`, `Thread.IO` and `Thread.BlinkWorker`. Bucket zero records
an unavailable result. Other buckets encode `1 + 2 * mode + NoNewPrivs`.
For example, six means filter mode and NoNewPrivs set on the calling
thread. A missing series gives no evidence. These are cumulative startup
samples. A worker thread may serve multiple tasks, and the counters do
not correlate threads to process IDs, cover all worker pools, or establish
UID isolation. The original getter pair does not report filter counts.

For each thread role, `.Getters` indicates which queries returned usable
values. Bit zero marks NoNewPrivs and bit one marks seccomp mode.
`.Status` uses the same combined encoding as the original histogram,
requiring all three fields in the calling thread's
[status](https://man7.org/linux/man-pages/man5/proc_pid_status.5.html)
via [thread-self](https://man7.org/linux/man-pages/man5/proc_thread-self.5.html).
`.Layers` records one plus the number of filters, capped at nine. Missing,
duplicate or inconsistent fields give zero in both file-based histograms.
This check is for diagnostic builds only. It adds a synchronous read on
the sampled threads, so keep those runs separate from startup benchmarks.

### Optional renderer distribution trial

Apply [renderer-balance.patch](diagnostics/renderer-balance.patch) after
`renderer.patch` in a disposable overlay. The default build omits the
patch. In the diagnostic build add `PhoneForkBalanceRendererFrames` to
`--enable-features` for the experiment only. The control and treatment
use the same process limit, spare handling and suitability checks.

The trial considers the fallback after reaching the process limit for a
root created before its site is known, or an ordinary HTTP(S) outermost
navigation. It skips guest, PDF, service-worker and off-the-record cases,
and allocations requiring a new process for COOP. Only sets of at least
two suitable, live hosts are measured. With the flag enabled, random
selection is limited to hosts with the fewest RenderFrameHosts. Subframes
and cached documents count, so this does not measure script cost.
Existing tabs stay in their current processes.

Capture the deltas in `Memory.OhosTrial.ReuseChoices` (candidate count),
`ReuseSpread` (largest minus smallest frame count) and
`ReuseAboveMinimum` (selected minus smallest). Both differences saturate
at 32. Missing histograms do not confirm a change in selection. Compare
the resulting frame trees and whole-process-tree PSS, keeping the number
and order of test pages and open diagnostic tabs fixed.

Run `bash phone/fork/tests/host.sh` from the port root with the prepared
source tree on Linux. It checks descriptor transfer, child identity,
ordinary exits, signal exits, polling, rejection of unrelated PIDs and
one-shot shutdown. It also checks pressure acknowledgements, preservation
of terminal errors, invalid descriptor handling, the child's signal mask
and reaping a burst of exits while the browser is idle. A fixture records
the PID running its constructor, checking both server preload and independent
child loading. Separate runs reject a missing library and a constructor
that starts a thread. `launch_isolation.py` replays the overlay against the
prepared tree and runs the launch decisions against inert backends.
`launch_adapter.cc` links the phone adapter and fork server on Linux. A
test entry library forwards received handles to the adapter. It checks
role-specific rejection on both sides, then launches a renderer and a
utility using the same server and checks delivery through the remapped
channels. Each successful child also reads a separate resource handle.
The test stops at the handoff to Chromium.
`server_failure.cc` exercises short replies, disconnects, interrupted waits
and deadline expiry. A disconnected server is unavailable even before
the next launch. The browser keeps its original process model. These
tests do not start Chromium or call phone services.

The same script runs `tests/discard_rank.cc` against the standalone
selector. It checks empty input, ties, traversal order and the preference
window down to a microsecond. Frame ownership, lock notifications and
actual discards require a running browser.

Only the server blocks SIGCHLD. It waits for a message or a child exit with
`ppoll` and reaps its own children. The browser does not install a handler.
A rejected descriptor list on a local launch can leave the control channel
usable. A lost reply still invalidates the channel because the server may
have started the child already.

When the channel fails, the browser checks ownership of its direct server
child before signalling it once. It gives cleanup a 10 ms polling budget.
Future calls only check the pending exit with `WNOHANG`. If there are no
more calls, a late exit may remain unreaped until the browser exits.
This budget is separate from the RPC timeout and graceful shutdown.
`tests/server_reap.cc` uses simulated system calls for late or failed
termination. The process fixtures also check that normal exits are reaped.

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
counts extensions in component locations. `extworker_no_frame` and
`extworker_with_frame` partition `extworker` by the presence of any frame
host, including cached frames and subframes. Frame presence can differ from
visibility. `held` counts hosts with a ProcessManager keepalive matching
the active worker process, version and start token. `heldinferred` counts
other hosts where the keepalive lacks a token but a currently tracked
worker matches by thread and instance. Event acknowledgement uses a
separate mechanism. Both counts can be zero during ongoing work.
No extension names, identifiers,
site keys or URLs are emitted. `CrForkReuse` reports cumulative non-worker
allocations made through GetProcessHostForSiteInstance. An unassigned
allocation can later host a committed page. Assignment counts do not
measure the number of live processes.

The experimental browser gives an otherwise unlimited spare renderer the
upstream Android spare timeout (60 seconds by default). The existing
spare manager handles adoption and removal. The timeout cannot discard
a live tab and does not change extension worker lifetimes.

On the default phone pressure path a critical notification can reclaim
the spare sooner. The manager requires a connected fork server and ready,
unused hosts with no visible clients or shutting-down contexts. Moderate
pressure leaves the spare alone. Explicit Chromium feature overrides and
the stateful memory pressure path keep their upstream behavior.

The experimental HAP also forwards an OHOS UIAbility critical warning
to the spare manager for the current live window. The callback is a
one-shot hint. It does not set a persistent pressure level, broadcast a
second Chromium pressure event or change tab eviction thresholds. Both
the native pressure path and the window callback check the same spare
list on the UI sequence. Unless Chromium keeps one spare, the callback
also cancels outstanding deferred warm-up and its elapsed timer. A later
navigation can still request a fresh warm-up.

If a spare is still starting, the manager uses its existing ready
notification. It posts one non-nestable UI task after the entire pool
is ready. This keeps a ready observer from synchronously destroying the
host it is reporting. The task checks the original ordered list of process
IDs and repeats the ownership, readiness and feature checks. A new
warm-up, adoption attempt, removal or pool change cancels the request.
An unused spare then remains subject to the usual timeout. Repeated
warnings while the same request is pending do not queue another task.

After a main renderer failure, a hidden, inactive regular HTTP(S) tab can
request a reload on activation, as in Android TabWebContentsObserver.
The guard excludes pending navigations, POST entries, error documents,
virtual URLs, sign-in and passkey recovery tabs. Foreground errors retain
Chromium's reload UI. A failed primary renderer launch in an already
running phone fork browser also uses the manual reload UI. This case
never queues an automatic retry. A hidden page retains only the eligible
committed entry ID. When visible again, the observer rechecks the entry,
activation, navigation and launcher before allowing Chromium's normal
`SetActive` path to reload it. A known launcher disconnect during the
hidden interval leads to the error surface without a network retry.
The UI reads the last known connection state without
waiting for an RPC. A new error surface for a disconnected service uses
Chromium's localized restart instruction and hides the two actions that
need a renderer. It never restarts the browser on the user's behalf.
Memory eviction uses the separate discard path below.

The phone shell clears the old document's gesture and continuation state.
On a renderer crash it also invalidates the affected restore key and
releases only that page's player. The error surface can hide the selected
WebContents before the observer runs. Publish the terminal state to ArkUI
even then, keeping the normal visibility refresh. Other hidden pages defer
their updates as usual. A still-loading restored document can
legitimately have no live frame yet. Before publishing a newly captured
preview, check that the original document is still primary, its frame
is live and the committed entry remains eligible. A replacement document
can have the same URL.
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
page. An active download blocks proactive eviction. The policy observes
one such item until it finishes or is removed, then schedules a fresh scan
that checks for other downloads. If a discard fails with no pending age
deadline, retry once after 30 seconds. A new page event or a successful
discard can rearm that retry. No page pointer survives a scan.

For regular pages the policy observes the same live-state notifications
as Chromium's Android process ranking. Releasing a capture, mirror, USB,
Bluetooth, pin, active-tab or DevTools protection, losing granted site
notification permission, or re-enabling automatic discard can wake a
dormant scan. It rechecks the full graph after 30
seconds, preserving any earlier deadline. Disabling Memory Saver resumes
this scan even when no page event follows. If the launch service has
disconnected, the browser stops scheduling these automatic discards and
checks the connection again before asking Chromium to discard a page.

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

An otherwise eligible old page may still have an opener or share a browsing
instance with another active document. In that case the next page removal,
main document change or severed opener schedules one coalesced 30-second
rescan. Use the live opener and SiteInstance counts at the new scan. These
graph events are hints and grant no eligibility. A relationship change
outside the observed graph still needs another scheduling event.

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

SharedWorker and ServiceWorker keep their upstream Web Lock binders. Their locks
do not necessarily protect a client page. A worker in the main renderer
rules out the exclusive preference but does not by itself block eviction.
Blocking IndexedDB signals follow a separate document-based path.

The additional phone policy also defers proactive discard while a dedicated
or shared worker is sending a request with a non-safe HTTP method. The
in-process network service matches the factory ID supplied by the worker
host to its worker token. The outer CORS loader holds the count across
redirects until completion, cancellation or factory destruction. Only tokens,
counts and a monotonic completion time are retained. The tracker never needs
the URL, headers or body.

For a worker controlled by a Service Worker with a fetch handler, the
network factory can belong to the handler instead. The original dedicated
or shared worker keeps a lifetime pipe on its loader for a non-safe
HTTP(S) request. The browser resolves the host from that worker's broker.
It accepts no caller-supplied identity. Loader teardown closes the pipe.
Worker teardown drops the broker's remaining receivers. A fallback to
the network can hold both references, which must end independently.

The scan follows the performance manager's worker clients back to active
documents, including nested workers and subframes. It checks again before
requesting discard. A write keeps those pages out of the candidate list
until one 30-second interval after the last request ended. An idle worker
or a different page in the same process can still be reclaimed. This
does not delay critical memory handling. A Service Worker's independent
jobs, work after an early response, safe-method streams and arbitrary
JavaScript are outside this rule. Completion does not prove the script
processed the reply. An asynchronous registration can still race with
the final eligibility check.

With 45-second per-tab timers on the 70 RS, a SharedWorker's forwarded
POST kept both background clients alive. Both documents confirmed the
reply through their own ports and were discarded after the grace period.
In a separate run the Service Worker returned 202 and used `waitUntil`
for a new POST with its own timeout. The original page was discarded
before the Service Worker confirmed the 204 response. The latter case
relies on event lifetime and does not extend the page guard.

The user-selected Memory Saver has its own per-tab timers. Once its
normal background interval has elapsed, it uses the same phone tab guards
and worker snapshot. For temporary phone protections such as Web Locks,
blocking IndexedDB locks, active video or related windows, an otherwise
eligible tab waits another full interval (2, 4 or 6 hours). A worker
write alone uses a shorter 30-second recheck, so the protected period
can extend to nearly 60 seconds after completion. Making a tab visible, removing it
or disabling Memory Saver cancels the timer through Chromium's existing
code. These checks leave manual and urgent discards unchanged.

### Urgent discards and diagnostics

OHOS uses Chromium's ten-minute recent-visibility window for urgent
discards. In the phone fork experiment the shared eligibility check for
urgent discards, Memory Saver and the phone's proactive policy protects
a committed or pending top-level POST, an uncommitted primary main-frame
navigation, and the mobile UI's pending-close, hub, Chrome sign-in and
passkey recovery tabs. Renderer-initiated POST requests may still show
GET in the pending entry. The navigation check covers that transition.
While saving a page as HTML or MHTML, a token on the source document
covers path selection and the subsequent save. Independent saves each hold
one token. A different document in the same tab does not inherit that
protection. If a scan skips a page that is still saving, release of its
last token schedules a fresh eligibility check after 30 seconds. Replacing
the document, rescanning the graph or detaching the policy invalidates
the affected callbacks. Ordinary attachment downloads retain their
existing rules.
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
