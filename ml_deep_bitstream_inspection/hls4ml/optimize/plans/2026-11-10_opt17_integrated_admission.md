# OPT17 integrated ABI7 admission

Authorized scope: finish OPT17 preparation and run missing checks. No FPGA rebuild.

- [ ] Reuse accepted OPT17 image and all matching RTL/GPU-feasibility evidence.
- [ ] Prepare a self-contained ABI7 runtime and admission adapter on the build host.
- [ ] Queue actual integrated checks for the booked GPU worker. Build-host work
      must never claim FPGA/GPU validation.

## Inputs

- Accepted image/review pointer:
  `hls4ml/optimize/runs/experiment_queue/opt17_review_recovery_active.json`.
  Use its root/artifact_manifest.json, job OPT17_BASELINE, with exact hashes.
- Final protocol: original OPT17 experiment's
  `revisions/000/bundle/BENCHMARK_HANDOFF.md` and its template RTL/tests.
- Reuse proven GPU implementation and pinned model:
  `hls4ml/optimize/runs/net_gpu_prequeued_20261110_0142/gpu_feasibility_20261110_0150/`.
- Reuse qualified NET transport sources:
  `hls4ml/optimize/runs/net_benchmark_20261109_235616/software/`.
- Reuse maintained NET adapter's terminal-aware programming helper, resource
  leases, ownership token, deadline checks and safe-drain behavior.

## Frozen requirements

- OPT17 ABI7; application/user 200 MHz, NET 250 MHz, HBM 350 MHz.
- R06 original FP32 weights, XLA + cached ConcreteFunction, captured actual
  computation. No custom CNN or changed numerical tolerance/sign checks.
- Full input HBM storage, ring-to-GPU forwarding, full-trial FPGA polling.
- Finite batch N complete wait -> inference -> CVR4 publication sequences queued
  before input. No host callbacks, per-request inference dispatch, visibility
  fence or host publication after FPGA readiness. Sender/NIC CPU work is allowed.
- Exact metadata/marker/CVR4 layouts from the final ABI7 handoff, one live slot,
  persistent full generation+sequence identity and safe drain before reuse.
- No repeat FIFO profiling or synthesis. Preserve four-byte-aligned RoCE limit.

## Source work and validation

- Produce work/bundle/campaign.yaml with a benchmark and one accepted-image build
  ID OPT17_ACCEPTED. Bind benchmark variant OPT17 to it. No source FPGA builds.
- Pin all scripts, compiled dependency identities, weights, inputs and image.
  GPU-host compilation is untimed setup; preserve exact compiler/source receipts.
- Run meaningful device-free protocol/source regressions and source checks here.
  Save preparation_validation.json with passed source gates and complete bundle
  hashes. State explicitly that board qualification remains pending.
- Run GPU-only correctness tests on the GPU host before programming/arming:
  real captured inference, byte changes, full descriptor validation, generations,
  stale markers, timeout suppression, graph/node audit and finite queue behavior.
- Integrated board admission: actual NET input -> GPU bytes -> readiness acquire
  -> original model -> GPU CVR4 publication -> matching autonomous FPGA verdict.
  Cover zero/nonzero, repeated/changing aligned lengths, boundaries, large real
  inputs, request windows 1/4, stale full identities, backpressure/delayed GPU,
  full drain, reset/rearm and safe reuse. Retain exact bytes and CPU FP32 parity.
- Expected timeout/reset tests require a qualified quiescence procedure. If it
  cannot establish GPU queue + FPGA/DMA drain, retain mappings/quarantine and
  report ACTION REQUIRED. Never declare safety from control status alone.

## Queue and measurement scope

- Initial admission-only campaign: one programming round, the same 12 aligned
  real/synthetic workloads as the accepted OPT12/13 campaign, one post-admission
  control trial/input, no warmups. No performance claim from these control trials.
- Primary metric remains NET first accepted application payload -> FPGA verdict.
  Keep receipt/storage/forward/readiness/poll/drain counters, GPU clock-domain
  intervals and N/startup/compile/capture/queue-preparation/memory metadata.
- Source plan should fit worker max_session_seconds <= 1800 and stop checks.
  Start only within an existing booked worker reservation; never extend it.
- Native source failures must be visible before measurement. Preserve raw logs,
  exact GPU bytes and numerical checks. Missing hardware evidence blocks promotion.
- On successful admission, hand off the qualified adapter for fresh matched
  OPT12/OPT13/OPT17 benchmarks; do not silently pool earlier measurement rounds.
