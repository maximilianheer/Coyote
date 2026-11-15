# Repeatable experiments

`benchctl.py` handles future experiments from accepted artifacts to reports.
It shares the build orchestrator's detached command runner, process identities
and atomic state records. It does not launch FPGA builds, migrate historical
campaigns or schedule work remotely. Use `buildctl.py` to produce accepted images.

## Quick start without hardware

Use the existing `ml_baseline/.venv/bin/python` environment (PyYAML, NumPy and
Matplotlib). No ReportLab dependency is needed. Edit the example's required host
if running elsewhere. Its adapter explicitly rejects non-simulation execution.

```bash
ml_baseline/.venv/bin/python hls4ml/optimize/orchestration/benchctl.py prepare \
  hls4ml/optimize/orchestration/examples/simulated.yaml --output /tmp/experiments

# Substitute the printed run directory for RUN below.
ml_baseline/.venv/bin/python hls4ml/optimize/orchestration/benchctl.py run RUN
ml_baseline/.venv/bin/python hls4ml/optimize/orchestration/benchctl.py status RUN
ml_baseline/.venv/bin/python hls4ml/optimize/orchestration/benchctl.py repeat RUN \
  --output /tmp/experiments
```

`repeat` prepares a new run; it does not start measurement. The new run uses the
original frozen adapter, protocol and framework snapshot. To change anything
scientific, increment the experiment revision and use:

```bash
ml_baseline/.venv/bin/python hls4ml/optimize/orchestration/benchctl.py derive RUN \
  --spec revised.yaml --output hls4ml/optimize/runs
```

For real experiments use a booked benchmark host, the same device lease as all
other users of that board, and a foreground `run` inside tmux. Notifications
default to `coyote-build-sdeheredia`; only the simulated example disables them.
The controller is not a reboot-persistent service. Explicit `resume RUN`
reconciles existing process identities, never blindly repeats a launch.

## Specification

Start from `examples/simulated.yaml`. Paths resolve relative to the YAML file.
Unknown top-level, environment and protocol keys are rejected.

- `schema: 1`, `name`, `revision`, `purpose`: stable scientific identity.
- `adapter.root`, `adapter.entry`: self-contained source directory and Python
  entrypoint relative to it. All files are snapshotted; symlinks are rejected.
  Include imported local helper code in this tree. Do not reference mutable
  repository helpers outside the snapshot.
- `assets`: external immutable files (`path`, optional expected `sha256`), such
  as model weights, shared libraries or environment lock files. Assets remain
  external and must be accessible on the declared host; no implicit SSH/copy.
- `environment.require`: required host and optional exact `python`, `kernel`
  or `machine` values. `packages` maps distributions to exact required versions.
  Declare all numerical/runtime dependencies affecting measurements. `affinity`
  optionally pins guardian and collector processes to a list of CPU IDs.
- `environment.device`: expected device identity, string or JSON-compatible
  object. The adapter must verify and return this actual identity in preflight.
  Include serial/BDF, GPU, link and clock requirements appropriate to the experiment.
- `environment.lease`: absolute/shared board lock, also respected by other board
  users. `simulation` explicitly distinguishes simulated from real measurements.
- `inputs`: unique ID, path, optional expected hash, group and arbitrary reference
  metadata. Length and hash are resolved before execution. Admission-only inputs
  may be declared as assets and used by the adapter; measured inputs belong here.
- `variants`: unique ID, label, runtime `settings`, optional accepted `image`.
  Each variant is a programming session; encode multiple runtime configurations
  as separate variant IDs. CPU/GPU-only variants need not specify an FPGA image.
- `protocol`: rounds (default 2), alternate-round reversal (true), warmups (20),
  measured repetitions (200), per-stage timeout in seconds (7200). Counts apply
  per input and session. Adapter-specific admission lives in adapter code/settings.
- `metrics`: unit, start/end boundaries, input residency, optional `required`
  and `nonnegative` flags. Primary metric is always required. All variants in a
  report must implement the same declared primary scope. Use separate experiments
  for incompatible timing boundaries; labels are not a conversion mechanism.
- `report`: primary metric, optional baseline variant, optional plot recipes.

An image selection consumes the new buildctl acceptance manifest:

```yaml
image:
  manifest: /absolute/campaign/artifact_manifest.json
  job: NEW_VARIANT
  artifact: build/bitstreams/cyt_top.bit
```

Preparation requires passed build verification and verifies the selected image
hash. The manifest and image become pinned assets. Board admission remains
mandatory. Changing clocks, models, inputs, settings, source or runtime requires
a derived experiment revision; no automatic runtime repair is performed.

## Adapter protocol

The adapter is invoked with **one positional request JSON path**, using the same
Python interpreter as benchctl. It stays in the foreground and must not spawn
detached work. The request supplies `stage`, `run`, `attempt_dir`, `attempt`,
`round`, `variant`, ordered `inputs`, `protocol`, `metrics`, `environment`, and
an `output` JSON path. `assets` supplies resolved external paths and hashes.
All mutable outputs go into the owned attempt directory.

| Stage | Required behavior and evidence |
| --- | --- |
| `preflight` | Check actual device/environment identity, runtime dependencies and ABI prerequisites; return `device_identity` equal to the declared requirement. |
| `setup` | Program/configure the selected image and runtime, preserve programming identity/logs. |
| `admit` | Perform experiment-specific correctness, reset, transport and numerical checks; return a nonempty `checks` list and save detailed evidence. |
| `collect` | Preload/compile outside the declared interval, calibrate, warm up and measure. Write `trials.jsonl` next to the stage output. |
| `validate` | Independently check collected native evidence, scores, counters and timestamp validity; reject invalid trials. |
| `cleanup` | Establish full drain/reset safety and release allocations; return `safe: true` only when established. Must tolerate partial setup and explicit recovery. |

All stages write `{"status": "passed", ...}` only on success and exit nonzero
on failure. The framework checks counts, finite values, identities and hashes;
it cannot replace the adapter's scientific validation.

Each trial records:

```json
{
  "trial_id": "unique-within-session",
  "variant": "candidate",
  "input": "R1",
  "input_sha256": "...",
  "round": 1,
  "attempt": "attempt_01",
  "warmup": false,
  "valid": true,
  "captured_wall_time_ns": 0,
  "metrics": {"verdict_ns": 1234},
  "raw": {"native_start_tick": 0, "native_verdict_tick": 0},
  "calibration": {"ns_per_tick": 4, "uncertainty_ns": 0}
}
```

Store actual timestamps, not the placeholder zeros above. Native events and
clock calibration/brackets belong in `raw`/`calibration` or additional hashed
evidence files. The adapter derives normalized metrics and validates the mapping;
there is no generic assumption that FPGA ticks are always 4 ns. Missing optional
metrics are null; they are never fabricated. Warmups are explicit and excluded.

## Interruption and recovery

The controller journals each session before launching a detached guardian. The
guardian owns the device lease and supervises each stage using `runner.py`.
Controller termination does not kill the guardian. `resume` waits for an existing
guardian, verifies completed sessions and resumes the remaining schedule.

Any stage failure stops subsequent measurement/reporting and queues ntfy. Only
bounded safety cleanup runs automatically. A safe failed session is retained and
ineligible; explicit resume starts that programming session in a fresh attempt
with fresh admission. Earlier completed sessions remain hash-checked and intact.
Do not pool partial failed sessions with successful retries.

If cleanup fails, the guardian keeps the lease and waits for explicit `resume`
to request another cleanup. A quarantine marker persists beside the lease even
if the guardian or machine dies. Another benchctl run refuses that device. Other
legacy tools do not understand this marker: operators must respect the retained
lease/quarantine. Never delete it to bypass an unresolved hardware state.

An ambiguous launch with no durable process identity stops for investigation.
New collectors cannot run while old stage descendants remain alive. No code
repairs, silent retries, statistical outlier deletion or drift-driven resampling
are automatic. Firmware changes return through buildctl and a new experiment.

Notifications have a durable outbox and bounded backoff. Pending delivery can
be retried with `benchctl notify RUN`, without restarting measurement. While
the controller/guardian is alive it drains the outbox; after exit an explicit
notify invocation is needed for any still-undelivered messages.

## Reports

Automatic reports live under `RUN/reports/YYYY-MM-DD_...`. Export a fresh report
revision into the project's usual folder with:

```bash
ml_baseline/.venv/bin/python hls4ml/optimize/orchestration/benchctl.py report RUN \
  --output hls4ml/optimize/reports/optimizations
```

Standard output includes definition/scope, admission summary, latency medians
and p95, optional baseline/candidate speedup, per-session medians, distributions,
CSV/JSON data, evidence hashes and titled PNG/SVG/PDF figures. Reports are always
new revisions and never overwrite earlier output. Automated review and visual
review have separate statuses; visual review stays pending until externally reviewed.

Optional recipes use `kind: metric_bars` (metric/title), `resources`
(metric/title/capacity, adds device-% axis), or `timeline`
(variant/input/title/unit). Timeline adapters provide `raw.intervals` with
label/start/end and `raw.interval_unit` matching the recipe unit, relative to
the declared measurement origin.
The report selects a measured trial nearest the pooled median, labels its round,
records its full identity in `data/representative_trials.json`, and never sums
overlapping lanes. Throughput can be an adapter-defined metric
plotted with `metric_bars`; define its traffic numerator and interval explicitly.

`report RUN --recipe plots.yaml` overrides only the recipe list for a new report
revision, recording the supplied YAML. It never changes measurements or invokes
an adapter. New plot types require a future renderer revision; existing runs keep
their frozen renderer for reproducibility.

## Validation

```bash
ml_baseline/.venv/bin/python -m unittest discover \
  -s hls4ml/optimize/orchestration -p 'test_benchctl.py' -v
```

Tests use only simulated devices, temporary leases and temporary run roots.
They test repeat/derive, evidence integrity, known statistics, controller death,
exclusive access, stop/resume, unsafe cleanup and notification delivery failures.
Real hardware adapters require their own admission tests and live integration
validation before results can be claimed.
