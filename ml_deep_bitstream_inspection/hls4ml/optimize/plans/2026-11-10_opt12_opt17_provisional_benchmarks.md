# Authorized provisional OPT12 versus OPT17 NET benchmarks

## User override — 2026-11-10 13:37 CET

The user explicitly authorized running the two NET variants now, with scientific
admission decided later using correctness evidence. The unresolved PCIe requester,
TC/RO/IDO/packet-ordering proof is NOT a prerequisite for this provisional campaign.
This supersedes that prerequisite in previous plans, source gates and handoffs.
Do not claim the proof passed or manufacture an ordering attestation.

- Comparison: OPT12 NET FPGA checker versus OPT17 prequeued NET GPU.
- Existing accepted images only; no FPGA synthesis/build/profiling.
- Preserve clocks, preprocessing/model/weights, ABI, timestamps, tolerances,
  finite prequeue, autonomous FPGA verdict polling and aligned-length limitation.
- Keep transport ownership, full-drain evidence, reservation deadline and cleanup.
  No automatic reboot, unsafe unmapping, driver recovery or quarantine deletion.
- Implementation/validation/queueing are authorized without further approval.
  The booked GPU worker is available until16:50 CET; use it promptly.

## Sources

- OPT17 qualified GPU-only runtime: experiment
  `hls4ml/optimize/runs/experiment_queue/experiments/2026-11-10_120703_OPT17_GPU_ONLY_VALIDATION_20261110_1306_de6005/`.
  Actual GPU validation passed two21-request batches plus11 negative cases.
  Runtime ancestry is preparation `2026-11-10_113201_fbb9ac53/work/bundle/adapter`.
  Preserve those sources. Work on a new copy. The later active packet-proof
  preparation `2026-11-10_120809_163ad8ba` is research, not a dependency.
- OPT17 accepted image/review manifest:
  `hls4ml/optimize/runs/opt17_review_recovery_2026-11-10_103043/artifact_manifest.json`,
  job OPT17_BASELINE, SHA bc117a2c0afa8beac9c429584c97047c91c43a787ec0137cb23d0302ccbe199f.
- Qualified OPT12 adapter, accepted image selection, inputs and measurement scope:
  `hls4ml/optimize/runs/experiment_queue/experiments/2026-11-10_095716_net_gpu_repair_tty_20261110_026e02/revisions/000/`.
  Reuse OPT12 unchanged behavior; do not substitute OPT13 or HBM controls.

## Implement the measurement campaign

- Existing OPT17 adapter only collects twelve qualification controls; extend the
  new copy to actual repeated measurements. A dispatcher may select the unchanged
  OPT12 adapter or new OPT17 adapter according to variant ID.
- Same12 aligned real/synthetic inputs,2 independent programming rounds per
  variant,20 warmups and200 measurements per input per round. Reverse workload
  order in round2 as in previous campaign. Preserve separate variant sessions.
- OPT17 prequeues complete finite batches before measurement. Respect tested
  maximum batch size64; split repetitions into bounded batches with correct
  full-trial generations, drained slot reuse and persistent allocation lifetimes.
  Do not create a4800-request graph queue or a host-dispatched replacement.
- Compilation/warmup/batch preparation stay outside NET first-payload to FPGA
  verdict. No per-request CPU GPU launch/fence/result publication in timed path.
  Keep instrumental tracing and deliberate fault tests separate from timing.
- Keep byte, numerical, sequence and counter checks; retain per-trial raw evidence
  and explicit validity. Do not discard bad trials silently or treat counts as
  proof of GPU bytes. Stop on unproven drain; keep mappings/leases quarantined.
- For the ordering requirement, implement an explicit narrow waiver record in
  every integrated entry path, bound to campaign/image/scope and this user
  instruction. Never label it a passed attestation. Default path still requires
  proof; only this provisional campaign may use the waiver. Test both branches.
- User allows later admission of measured results. Do not require completing the
  exhaustive ordering proof or unrelated fault-injection suite before collecting
  provisional observations. Run minimal changing-input/score/full-drain checks
  needed for safe iteration. Collect correctness evidence alongside observations
  and perform postcollection checks. Keep destructive fault qualification separate.

## Provisional status and orchestration

- Use maintained campaignctl.py and its schema. Fresh campaign named
  OPT12_OPT17_NET_PROVISIONAL_20261110, priority200. Two accepted-image build IDs
  OPT12_ACCEPTED and OPT17_ACCEPTED, no source FPGA jobs. Preserve used1/max3 repair
  history. Session bound<=2700s, adjusted to a justified bound after source review.
- In benchmark.yaml set report.scientific_admission=provisional and waiver_reason
  to the exact outstanding ordering qualification and explicit user authorization.
  The maintained framework now marks session primary eligibility false, labels
  reports/figures provisional and ends in complete_provisional, not admitted.
- Also put scientific_admission=provisional in every trial's raw evidence and
  stage outputs. No automatic scientific promotion after operational success.
- Source tests must cover waiver isolation, variant routing, repeated/batched
  scheduling, warmup counts, full-trial uniqueness and cleanup failure handling.
  Reuse previously passed unchanged RTL evidence; no repeat full RTL/FIFO suite.
- Produce work/bundle/campaign.yaml and preparation_validation.json with complete
  hashes and genuine source-test evidence. Coordinator will submit it, then the
  existing booked worker will compile/program/run. No user restart is required.
- All runtime numerical/hardware checks still belong on the GPU host. If a new
  runtime issue occurs, diagnose and repair within the current budget; do not
  return blocked merely because validation must be executed there.
