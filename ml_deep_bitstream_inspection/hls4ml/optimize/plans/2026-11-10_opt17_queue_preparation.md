# Prepare two OPT17 builds after GPU feasibility passed

Authorization: user requested implementation and, after receipt of the GPU
feasibility handoff, queuing the relevant builds. Do not interrupt existing
builds, supervisors, or other agents. Do not program or benchmark an FPGA here.

## Read and preserve

- AGENTS.md and MEMORY.md at the repository root.
- hls4ml/optimize/runs/net_gpu_prequeued_20261110_0142/PLAN.md
- hls4ml/optimize/runs/net_gpu_prequeued_20261110_0142/gpu_feasibility_20261110_0150/HANDOFF.md
- The sibling runtime_identity.json, finding/evidence files and probes.
- Corrected source and manifest under
  hls4ml/optimize/runs/opt13_priority_preparation_20261110_0105/qualified_source.
- Existing real-wrapper tests and driver under
  hls4ml/optimize/build_campaign/opt13_repair/.
- Existing OPT13 portfolio, read-only:
  hls4ml/optimize/runs/opt13_priority_repair_20261110_0122/.

Before preparing, check whether another owner has already prepared/queued OPT17.
If so, preserve that work and return a precise handoff instead of duplicating it.

## Required functional preparation

- New variant OPT_17_NET_GPU_PREQUEUED, ABI7; corrected OPT13 ancestry.
- Application/user200 MHz, network250 MHz, HBM350 MHz. Full HBM storage,
  direct ring→GPU forwarding, one input slot and one request in flight.
- Implement FPGA readiness descriptor and last-marker publication, full trial
  identity, length, slot0, generation/wrap/rearm rules and matching result polling.
- Preserve PCIe requester/traffic-class ordering. Do not claim visibility from
  completion counts alone. GPU mechanism uses bounded acquire-wait on fine-grained
  exportable memory, actual R06 captured preprocessing/CNN graph and release
  publication. Existing mailbox format/tolerances/model/weights remain unchanged.
- Create actual ABI7 real-wrapper RTL regressions: changing lengths/data,
  zero/nonzero, stale markers/results, delayed acknowledgements, backpressure,
  exact descriptors/payloads, matching polling, timeout, drain and slot reuse.
- Original accounting regression remains a negative control. Keep the native
  RoCE odd-length limitation and separate unresolved driver cleanup fault explicit.
- Record exact source/probe ancestry and hashes. Do not repeat CNN HLS/FIFO profiling.

## Output for the shared coordinator

Prepare work/bundle/campaign.yaml with two physical jobs:

1. OPT17_BASELINE — qualified functional source with accepted physical directives.
2. OPT17_PLACEMENT — identical functional source; alternate placement directives.

Priority100. Four tool threads/job; no nested scheduler or detached children in
build commands. The coordinator holds shared six-slot permits. Registered
validate/verify scripts must be immutable gates. Validate reruns the actual RTL
regressions and source identity before synthesis. Verify requires unchanged
clocks, routed setup/hold closure, complete bitstream/checkpoints/resources/hashes.
Use source-only template entry scripts and verified existing HLS/static caches;
never copy an active attempt as a mutable workspace. Physical attempts are fresh.

Benchmark can be omitted from this build-only entry. It must then end as
built_pending_benchmark; do not fabricate an ABI7 benchmark adapter or measured
results. Supply a separate benchmark-handoff document identifying the remaining
GPU-host ABI7 integration/admission work and all metrics to preserve.

After actual source gates pass, write work/preparation_validation.json with:
status passed; source_hashes mapping EVERY bundle file to SHA256; evidence paths;
regression results; exact ancestry; remaining board-only qualifications.
Return prepared only after those gates pass. Missing sources/gates must produce
blocked with a concrete explanation. The coordinator queues and starts the two
builds automatically after this preparation. Do not launch them yourself.
