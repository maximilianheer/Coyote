# Shared build and benchmark queue

Implemented 2026-11-10. Hardware admission remains separate from build acceptance.
Existing build controllers and historical benchmark programs are not migrated.

## Iterative execution (2026-11-11)

New campaign and benchmark definitions default to `execution_policy: iterative`.
Use `strict` explicitly to retain the earlier full qualification/review workflow.
Old sealed definitions without the field retain strict behavior.

1. Build: source checks → synthesis/place/route → timing and artifact verification.
2. Benchmark: booking/identity checks → short changing-input correctness smoke →
   measurements with existing per-trial output and completion checks.
3. Failure: preserve evidence → diagnose the concrete failure → bounded repair →
   retry. Prefer authorized full accepted-image reprogramming after failed cleanup.
4. Report: generate directly from validated observations. Keep provisional labels;
   deferred audits are not passed checks and do not grant scientific promotion.

Separate GPU-only qualification, exhaustive admission, trace/protocol audits,
postcollection qualification and agent success reviews do not block iterative
measurements. Relevant diagnostics remain available after an observed failure.
Booking deadlines, device ownership, numerical tolerances and repair budgets stay.

For the idle current OPT12/OPT17 campaign, `campaign_policy.py CAMPAIGN_PATH`
creates a fresh policy revision with an updated engine and short-smoke adapters.
It preserves the scientific contract, original seals, accepted images, failed-task
recovery identity and consumed repair count. Do not edit snapshots or interrupt
active device tasks to migrate. Restart only the persistent coordinator at an idle
boundary to load maintained code; GPU workers and running builds stay intact.

## Phone workflow

### Two-host reasoning agents (2026-11-11)

New worker reservations start a GPU reasoning agent automatically when
`host_agents_enabled` is enabled. For an already-running worker with an older
immutable engine, attach once on the GPU host:

```sh
bench agents start
bench logs --agent gpu --follow
bench tell --agent gpu 'Investigate the current failure and resume after qualified recovery'
```

Attachment preserves the current booking and device owner. `bench renew --for 2h`
still requires a real manual booking. No SSH credential or automatic reservation
extension is introduced. The build host runs its own persistent reasoning agent.

GPU-local agents own benchmark startup, diagnostics, runtime/host compilation,
repairs and acceptance checks. Only an FPGA-image change is forwarded to the build
agent. Runtime repair promotion uses the existing immutable scientific contract;
`campaign_agents.py repair-begin` reserves a correction, and `repair-publish`
requires matching source hashes and regression evidence. Neither command proves
device cleanup. Existing active legacy repairs must finish before another owner
edits their candidate. Six is the maximum supported explicit correction limit;
existing campaign limits and consumed counts are preserved.

The authenticated dashboard now has build/GPU conversations and an instruction
box. Orders are durably queued and acknowledged, not executed as shell strings.
They are processed at agent-turn boundaries, with user orders ahead of automatic
investigations. Existing controls, CSRF protection and booking/device gates apply.
The CLI and dashboard expose public messages and tool results, not model reasoning.

Agent inboxes/events are under `agents/{build,gpu}` in the shared queue. Runtime
SQLite and log databases are host-local under `/tmp/coyote-agents-UID/`. Bounded
ephemeral Codex turns reconstruct conversation context from the durable NFS
record. Interrupted actions must be reconciled, never blindly replayed.

Cleanup failures enqueue local investigation automatically. A successful old
receipt cannot release a different failed attempt. Recovery may run while the
control worker remains alive, but only after the failed task's processes retire,
exclusive device leases are held and the qualified receipt proves quiescence.
Unknown/inaccessible owned processes still block recovery. Hardware admission
remains distinct from source tests and from scientific admission.

The GPU agent shares the reservation watchdog, including its cleanup margin and
hard deadline. Diagnosis does not consume corrective revisions; each investigation
has a 10-minute turn and at most two automatic follow-ups until new evidence arrives.
Missing bookings/access, exhausted budgets or a required reboot may still need a
specific user action. Cleanup failure alone does not.

Book the GPU host manually, SSH to `hacc-gpu-u55c-01.inf.ethz.ch`, then run:

```sh
bench start
bench status
bench stop
```

`bench start` declares that you have booked the next five hours. If less time
remains, use `bench start --for 3h` or `--for 90m`. The command detaches and needs
no campaign argument or current directory. Repeating it does not extend a live
reservation. Waiting for builds counts against the limit.

After manually extending or replacing your booking, declare the time remaining:

```sh
bench renew --for 5h
```

`renew` requests cooperative cleanup of the current worker and waits for its
watchdog and owned processes to exit. Keep the SSH command open until it prints
`Worker detached`. An idle worker normally stops within a few seconds; active
work may require up to the existing cleanup allowance. The replacement then
runs detached and picks up eligible pending work. No automatic website booking
is performed. Use `--for 3h` or `--for 90m` if that is the time you booked.

The new deadline is measured from invocation, including cleanup time, with a
maximum of five hours. The old worker's deadline, watchdog and records are never
extended or overwritten. A new reservation records its predecessor. Missing or
forced cleanup, surviving owned processes, unresolved device tasks or quarantine
block renewal and produce an `ACTION REQUIRED:` notification. No unsafe marker
is cleared. If the command is interrupted during cleanup, the old worker keeps
stopping; check `bench status` and retry with the time actually left in your
booking. `bench stop` followed by ordinary `bench start` still retains an
unexpired previous deadline; use `renew` to declare a new booking explicitly.

The last 15 minutes are reserved for cleanup. An independent watchdog copied to
local `/tmp` sends TERM, then KILL at the earlier deadline to this worker's owned
processes, including detached collectors and guardians. It uses a random inherited
ownership token and PID start identities; unrelated jobs are not targeted. A
process stuck in uninterruptible kernel sleep may not disappear immediately even
after SIGKILL: do not mistake signal delivery for successful hardware recovery.
An unresolved device retains its quarantine marker. Reboot/driver recovery is not
automatic. A new booking does not bypass quarantine.

The build server and reports continue after the worker ends. Pending sessions are
picked up during the next reservation. `bench start` is refused on the build host.
There is no automatic booking, SSH, or password storage.

## Diagnostic and recovery channel

Notification policy: passive-diagnostic queue/completion records remain in the
activity log but do not produce ntfy pushes. Recovery outcomes, failures, benchmark
milestones and required user actions remain enabled. The user-owned build-host
dispatcher (`campaign_notifications.py --queue QUEUE supervise`) holds notify.lock
and delivers the shared outbox in occurrence order, including records from old
immutable engines. Do not start a second dispatcher or bypass it with direct curl
for routine progress. Health and restart records are under
`QUEUE/notification_dispatcher/`; stopping it does not stop hardware work.

Preferred FPGA recovery (user-authorized 2026-11-11): when ordinary cleanup fails,
qualify and execute full reprogramming of the accepted image before pursuing
open-ended in-place reset analysis. This is a controlled cancellation/reinitialization
path, not a claim that outstanding requests completed normally.

1. Preserve the failure and authorization; identify the exact device and accepted
   full image. Stop submissions and reconcile owned processes, GPU activity,
   mappings and driver readiness under the affected leases.
2. Use a tested, sealed recovery command under the active booking. Inspect and
   reuse the established programming lifecycle (driver teardown, full programming,
   PCIe rediscovery and driver initialization). Do not substitute partial
   reconfiguration or a VIO reset: those may leave XDMA untouched.
3. Record evidence for cancellation and any external transaction/ownership
   retirement. Check image hash, device enumeration, driver/kernel health and
   initialized hardware state. Programming success alone cannot release quarantine.
4. Issue the matching recovery receipt, then run fresh changing-input transport,
   numerical and full-drain admission before measurements. For current OPT17,
   reuse revision004's IP/MAC restoration and readback repair.

Normal counters need not balance for requests demonstrably cancelled by full
reconfiguration, but GPU/OS/external PCIe state must still be reconciled. If the
driver cannot be safely detached or the endpoint cannot be restored, report that
specific fallback dependency. This preference does not authorize forced module
unload, unsafe unmapping, reboot/power cycle, unrelated work or a new FPGA build.

Control lifecycle update (2026-11-11): a task timeout requests cleanup of that task
only; it does not write the booking-wide `STOP`. An unexpected worker exit permits
up to three automatic control-process restarts within the same deadline. Restarts
begin in control-only mode: diagnostics remain available, while new measurements
wait for matching task safety/recovery receipts. The restart count survives a
recovery handoff within the same booking. Explicit `bench stop` and booking expiry
still stop owned workers, agents and guardians.

`bench recover` now also works while a legacy watchdog is retiring: it detaches a
device-free, deadline-bounded waiter and resumes maintained control after terminal
evidence appears. There is no need to wait until a particular minute or retry by
hand. The waiter never clears `STOP`, leases or quarantine and never extends the
booking. It cannot remotely start itself on a host whose entire control channel
has already stopped; that initial bootstrap still requires running the command
on that host.

If you have also renewed the actual booking, combine its declaration with recovery:

```bash
bench recover --for 2h
```

Use the time actually booked from now (maximum five hours). Waiting for the old
watchdog counts against that duration. The replacement starts in control-only
mode and retains unresolved predecessor tasks and quarantine. This command does
not book the server. Without `--for`, recovery retains the existing deadline.
For a healthy active worker, use `bench renew --for 2h` instead.

The booked worker polls `recovery_tasks/` independently of benchmark eligibility.
An unsafe cleanup pauses device experiments while the worker remains available
for read-only inspection. Source repair may proceed in parallel. An active session
can only run inspections through this channel; recovery commands wait until old
owned processes are gone and the affected leases are available. Booking and cleanup
deadlines apply to both task types. No new task starts in the cleanup window.

For source-tested passive hardware diagnostics while an unsafe guardian retains
leases, `campaign_recovery.enqueue_diagnostic` seals a reviewed Python command
and its `source_validation.json` evidence. The maintained `poll` API executes it
under the existing booking, including with `allow_recovery=False`. Its separate
`queued_diagnostic` state is ignored by immutable legacy workers. Each affected
quarantine must match the failed task. Results always retain `safe=false` and
cannot issue a recovery receipt or release ownership. A corrected diagnostic
uses the `predecessor` argument to preserve the previous execution. This is an
inspection path; actual recovery still requires its separate receipt gates.

For a stopped worker from before this channel existed, run on the GPU host:

```sh
bench recover
```

This requires an existing, unexpired booking and the previous local watchdog's
termination record. It resumes within the original absolute/monotonic deadlines,
without clearing quarantine. If the previous watchdog is still completing its
bounded cleanup, wait for it to finish and retry. A new booking still requires
explicit `bench renew` or the documented booking workflow.

The coordinator automatically queues read-only inspection after an unsafe session.
A repair agent may supply `candidate/recovery/plan.json` with `argv` (a relative
Python entrypoint first) and `timeout` (at most600seconds). Its directory must
include `source_validation.json` with `status: passed` and `evidence_hashes`.
The coordinator seals that directory before queueing it. Commands receive a JSON
request path as their final argument; the request includes the attempt, original
reservation, device identity, and output receipt path. A successful receipt must
establish matching attempt identity, device quiescence, original ownership
retirement, and concrete evidence. It does not accept benchmark results.

Recovery executes under the booked supervisor and exclusive affected leases.
Only markers belonging to the exact failed attempt may be released. Failed
attempts and missing cleanup receipts are preserved; a separate recovery receipt
records what happened. Source or plan changes, incomplete receipts, another
owner, live original processes, or ambiguous interrupted recovery block release.
There is no automatic reboot, driver reload, or arbitrary process termination.
The first qualified handler addresses only OPT17's recorded device-open failure:
it verifies pinned sources/binaries, driver and board identity, no old owner,
and three pristine FPGA CSR snapshots before retiring the matching generation.

Future guardian notifications request a human only if no diagnostic dispatcher
exists, a recovery remains unresolved, or booking/access/approval is actually
needed. Older immutable campaign snapshots may retain their original notification
wording; restarting the worker does not rewrite those historical engines.

NET programming runs inside a controlled pseudo-terminal because this host's
passwordless sudo policy still requires a terminal. The programming helper's
exit status and watchdog ownership environment are preserved. Failed historical
attempts and their quarantines require evidence-based reconciliation; they are
never removed just because a worker restarts. Notifications that require user
intervention use `[BUILD AGENT] ACTION REQUIRED:` or
`[BENCHMARK AGENT] ACTION REQUIRED:`. Routine messages use the same agent label
without the action-required marker.

## Persistent build-side supervision

The coordinator on the build host polls every ten seconds, including while no
GPU host is booked. It consumes benchmark task results, preserves failed attempts,
and dispatches source repairs within the existing campaign repair budget. A tested
repair can trigger a replacement build through the approved build recipe; required
device checks return to the booked worker. It never extends a booking or clears
quarantine to make a retry possible.

New preparations receive up to two automatic follow-up investigations when an
agent stops blocked. Each gets the original scope, predecessor evidence, and
current experiment/worker status. The old attempt stays unchanged. An integrity
failure or interrupted follow-up launch requires reconciliation; it cannot spawn
duplicate work. Follow-ups do not reset the hardware repair budget. After the
bound is exhausted, explicit review is required. Existing historical preparations
are not automatically adopted; the current OPT17 investigation was opted in.

Preparation/repair agents are authorized to implement and run missing source
validation and diagnose recoverable environment failures. Physical validation
belongs on the booked device host. Source evidence, GPU-only success and integrated
board acceptance remain separate gates. A request for an unapproved hardware
change remains a scope decision, not an automatic way around a correctness check.

When the user explicitly authorizes collecting before a scientific prerequisite
is resolved, set `report.scientific_admission: provisional` and a nonempty
`report.waiver_reason` in the benchmark definition. This never disables lease,
deadline or cleanup checks. The adapter must implement the narrow authorized
waiver and preserve correctness evidence. Reports and standalone figures are
marked provisional; session primary eligibility is false and successful report
review ends the campaign as `complete_provisional`. There is no automatic
scientific promotion. Historical definitions and results remain unchanged.

## Build-agent interface

Use the compatible environment:

```sh
PY=ml_baseline/.venv/bin/python
CTL=hls4ml/optimize/orchestration/campaignctl.py
$PY $CTL init
$PY $CTL submit /absolute/source-bundle/campaign.yaml
$PY $CTL start
$PY $CTL status
```

Only explicitly submitted bundles enter the queue. Make each source bundle small,
self-contained and separate from run outputs. It is copied and sealed, including
adapter and build source. The coordinator uses six shared implementation permits
and four threads must be set by the registered build recipe. Independent ready
experiments proceed while another waits. Priority descends, then submission time.

A campaign example:

```yaml
schema: 1
name: reader_comparison
purpose: Compare a fixed checker and runtime with matched workloads.
priority: 10
benchmark:
  spec: benchmark.yaml
  max_session_seconds: 3600
repair:
  max_revisions: 3
  used_revisions: 0
builds:
  - id: candidate
    source: hardware
    validate: [python3, validate.py]
    build: [bash, build.sh]
    verify: [python3, verify.py]
    artifacts: [build/bitstreams/cyt_top.bit, verification.json]
    invariants: [model.sha256, clocks.xdc]
bindings:
  candidate: candidate
```

`benchmark.yaml` uses the existing BENCHMARKS.md schema. Set admission, trial
counts, metrics and adapters explicitly. One experiment is one matched comparison
group. Its complete programming session must fit before cleanup. Adapter collectors
must check `COYOTE_BENCH_STOP` between drained trials. All descendants must remain
foreground and inherit `COYOTE_BENCH_OWNER`; do not erase the environment or
spawn privileged/detached services outside supervision.

Instead of `source` and commands, an existing-image build can specify an ordered
`accepted` list with `manifest`, `job`, and optional `owner` (buildctl root).
An owned external campaign must finish before import. Files are hash-checked;
existing monitors are never changed. The manifest is copied into the experiment,
so later external manifest additions do not invalidate a measurement.

The frozen runner handles validation/build/verification. Managed builds have zero
internal repairs; the experiment coordinator owns the correction budget across
build and board failures. Automatic repair protects the benchmark contract,
registered invariants, validation and verification scripts. Each correction uses
a new source revision and fresh matched measurements. An imported image with no
editable source recipe can be diagnosed, but a required HDL change blocks until
a qualified source recipe is supplied; the agent must not improvise ancestry.

For source preparation that is still needed before FPGA builds:

```sh
$PY $CTL prepare-builds /absolute/approved-preparation-plan.md
```

This starts a bounded build-host agent, without taking a hardware-build permit.
It must produce `work/bundle/campaign.yaml` and `preparation_validation.json`
with `status: passed`, `source_hashes` for every file in the bundle, and evidence.
Every expensive build reruns its registered source/RTL gates. Missing source,
ordering, model or parity gates block submission. No FPGA programming is allowed
in preparation. It does not adopt or replace another agent's running work.

## State and recovery

Default shared root: `hls4ml/optimize/runs/experiment_queue/`.

- `experiments/*`: immutable revisions, engine, contracts, build manifests,
  task claims, guardian results, measurement sessions and agent transcripts.
- `preparations/*`: approved source-preparation plans and bounded agent results.
- `reservations/*`: per-booking deadline, worker engine and task status.
- `notifications/*`: durable ntfy outbox, retry history and delivery status.

`pause` stops dispatch; `resume` unpauses. Neither kills existing jobs. After a
coordinator exit, `start` reopens durable state. An interrupted spawn without a
confirmed identity stops for reconciliation instead of guessing. A worker crash
with active claims requires device/process reconciliation. Restart does not
extend the saved reservation, and expired unverified tasks need attention.

The controller currently uses detached sessions, not a reboot-persistent service.
After reboot, explicitly restart and inspect unfinished identities. Report review
uses a separate read-only agent that must render pages and inspect both plots and
numerical evidence. Failed review remains `needs_attention`; it is never silently
accepted. ntfy delivery can be retried with `notify` independently of work.

## Validation

```sh
ml_baseline/.venv/bin/python -m unittest discover \
  -s hls4ml/optimize/orchestration -p 'test_*.py' -v
```

Tests use synthetic devices and local temporary queues. A passing software test
is not NET hardware qualification. The first NET pilot must pass the adapter's
actual device, exact-byte, numerical, timestamp and full-drain admission gates.

### Failed recovery commands

The build coordinator automatically investigates failed recovery commands in a
separate `recovery_followups/` history. Each recovery episode permits two source
corrections, independent of (and never resetting) hardware/benchmark repair budgets.
Corrections require pinned source validation, test evidence and a separate review
before a fresh sealed command is submitted to the booked worker. Interrupted agent
execution consumes its attempt; it does not silently reset the budget.

The GPU worker retains responsibility for device leases, booking deadlines,
quiescence and matching ownership receipts. A build-side agent cannot release
quarantine or claim hardware success. Routine investigation sends ordinary ntfy
progress; exhausted recovery limits or a concrete credential/booking dependency
send `[BUILD AGENT] ACTION REQUIRED:` with the evidence and necessary action.

Recovery installation is user-only. The earlier `bench install-inspector`
proposal is withdrawn: no new root helper or sudoers rule is required or authorized.
The historical reviewed candidate remains preserved and superseded. Recovery must
use the benchmark's owned-process identities, leases and device lifecycle evidence.
A qualified failure before device acquisition is distinct from an armed device
with outstanding DMA; neither may be inferred solely from a generic exception.
Unknown ownership remains unresolved, rather than being ignored or treated as a
reason to scan every process belonging to the user.

### Granular live status

Run `bench status` on the GPU host, or `watch -n 5 bench status` to refresh.
The status command reads the active attempt without changing the running worker:
completed stages, GPU/byte qualification, trace audit, reset/rearm, validated
measurement checkpoints and targets, latest trial event, and log activity times.
Native failure reasons appear prominently even when the supervisor still has a
fresh heartbeat. Begun/drained trials and log activity are not counted as validated
measurements. Files not yet visible on NFS do not imply completion. Historical
campaign errors are not displayed as current blockers while a new attempt runs.

## User dashboard

On the build host, run:

```sh
bench ui
```

It starts (or finds) a user-owned dashboard on `127.0.0.1:8765` and prints a
private URL. On your laptop, keep this tunnel open, then open that URL:

```sh
ssh -N -L 8765:127.0.0.1:8765 sdeheredia@hacc-build-03
```

The same arrangement works with an SSH client that supports local forwarding on
a phone. Keep the URL token private. The browser removes the token from its URL
and uses an HttpOnly, SameSite session cookie. No public listener, root helper,
additional account, Node service or frontend build is required.

- **Builds / Benchmarks:** active work, history, search, original source paths.
- **Overview:** controller state, actual worker stage, deadline/cleanup times,
  stale heartbeat warning, explicit blocking reason, retry usage and admission.
  A running guardian or heartbeat does not mean measurements are progressing.
- **Attempts:** source revisions, failed and successful attempts, cleanup evidence.
- **Agent activity:** original prompt, public messages, commands/output and
  recorded decisions. View-only; private reasoning events are filtered out.
- **Results:** original PDF reports, figures, statistics with round/unit/count,
  logs and downloadable data. Unrecognized historical controllers stay read-only.

Supported active controllers expose **pause/resume dispatch**. Campaigns also
expose **authorize retry** and **increase total retry limit**. Every action needs
an explicit reason, checks the displayed state version and writes an intent and
completion receipt under `experiment_queue/ui_actions/`. Retry enters the existing
repair workflow; it never passes a gate, clears quarantine, resets used attempts,
extends a booking or kills a process. Raising the limit does not itself retry.
Standalone build limits remain owned by their running controller; change those
through the established build workflow, not a competing state-file writer.

```sh
bench ui --stop       # stops only this user's dashboard
bench ui --read-only  # starts with every write control disabled
```

Stop the dashboard before changing its mode or port. `--port PORT` is supported;
use the same local port for SSH forwarding. The private token, process identity
and log live in `/tmp/coyote-dashboard-UID/` with user-only directory permissions.
After reboot, rerun `bench ui`; this is not a system service. Restart only the UI
after updating its Python source. Existing build/benchmark workers are unaffected.

Live metadata refreshes every five seconds; bounded historical discovery runs
every minute. Generated work trees are excluded. The last complete snapshot is
served while NFS discovery runs, and partial JSON retains its last good value
with a warning. Details show at most 600 artifacts and 200 statistics rows; agent
logs are paged in chunks no larger than 256 KiB. Dates use the browser's timezone.
Historical report discovery lists report PDFs; figure PDFs remain in the report's
Results view. An archive is not automatically scientifically admitted.

Dashboard tests use temporary queues and loopback sockets:

```sh
ml_baseline/.venv/bin/python -m unittest discover \
  -s hls4ml/optimize/orchestration -p test_dashboard.py -v
```

The production dashboard uses only Python's standard library. Browser regression
checks may use a separately installed, temporary Playwright environment; it is
not a runtime dependency.

### Queued messages to the build and GPU agents

Open **Message the agents**, choose **Build agent** or **GPU agent**, and send an
instruction. Campaign context is optional. The panel shows public messages,
commands/results, the agent's current state and its last progress timestamp.
GPU status may include the booking deadline. Do not put credentials in messages.

A receipt means the message is durably queued, not that work has run. The agent
controller decides what can execute within existing experiment authorization,
leases, deadlines and validation gates. GPU instructions wait for the booked
worker when necessary. Messaging does not provide a shell endpoint or override
quarantine, scientific admission, booking limits or build concurrency.

Messages require dashboard authentication, same-origin/CSRF validation and
controls enabled. `bench ui --read-only` permits reading conversations but blocks
submission. The browser retains drafts and reuses its request ID after an ambiguous
connection failure. Conversations are paged by cursor; the UI retains the latest
300 events. Historical per-attempt **Agent activity** remains a separate read-only
view. The queue/controller API is implemented in `campaign_agents.py`.

## Explicit admission of completed observations

A user can admit a completed, validated provisional campaign without rerunning
hardware or rewriting sealed observations:

```sh
python3 hls4ml/optimize/orchestration/campaign_admission.py CAMPAIGN_PATH \
  --reason 'The explicit user decision and supporting validation evidence'
```

The command requires all selected sessions, beginning admission, collection and
cleanup to have passed. It refuses skipped validation and active recovery. It
pins the run, definition, seal, selected attempts, receipts and canonical trial
files in `admission_decision.json`. The coordinator and run status become
`complete`, with standard admission and primary-result eligibility. Prior state
is archived under the campaign's `admissions/` directory. Repeating the same
operation is idempotent; a different decision is not silently substituted.

Maintained `bench_common.validation_labels(run)` resolves the effective labels
and verifies the admission evidence. Reports and dashboard entries honor this
record. An explicit admission does not claim that a deferred technical proof
passed. Historical trial/receipt labels remain untouched, and the decision never
applies to a different run. Maintained report rendering selects the current
renderer when a decision is present, because older frozen renderers cannot
interpret this later decision.
