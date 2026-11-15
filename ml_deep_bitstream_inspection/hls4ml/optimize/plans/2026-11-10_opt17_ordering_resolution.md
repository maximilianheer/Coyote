# OPT17 ordering resolution and independent GPU validation

Continue the authorized OPT17 runtime/admission work. No new FPGA builds or
device programming on the build host. Preserve all previous preparations.

## Inputs and output

- Reuse the implemented bundle and passed tests from preparation
  `hls4ml/optimize/runs/experiment_queue/preparations/2026-11-10_105242_21adfe1e/work/`.
- Read its BLOCKERS.json, preparation_validation.json, ordering gate evidence,
  real-wrapper recovery finding and final BENCHMARK_HANDOFF.md.
- Produce a fresh self-contained bundle; same accepted OPT17_BASELINE image,
  same ABI7, clocks, model, numerical tolerances and bounded prequeue contract.
- Keep existing campaigns and their owners untouched. No repeat FIFO profiling,
  hardware synthesis, implementation or bitstream generation.

## Resolve the actual ordering gap

- Earlier checkpoint inspection stopped at RQ_FIFO/Head_reg output registers.
  Trace their input and packet assembly paths, including SOP/header selection.
  Distinguish header fields from payload bits on subsequent beats. Inspect the
  accepted static checkpoint and corresponding available IP configuration/source.
- Establish the write requester/function, traffic class and RO/IDO attributes
  for payload, metadata and marker; verify they share the ordered DMA path.
  Cross-check bit definitions against AMD documentation for this exact PCIe IP.
- A constant on a data bus, same application PID, completion counter or passing
  GPU byte test alone is insufficient. Follow the actual header construction
  logic; document any configuration-controlled assumptions for board preflight.
- Preserve commands, tool version, exact checkpoint/image/source hashes and
  evidence. Use at most four Vivado threads for read-only checkpoint inspection.
- Produce a checked ordering attestation only if supported. Keep physical GPU
  visibility and marker-acquire validation as additional board gates.
- If proof cannot be established, identify the precise unresolved logic or
  external assumption and minimal diagnostic/instrumentation needed. Do not
  fabricate an attestation or silently permit integrated board admission.

## Separate independent work

- The current adapter rejects missing PCIe evidence before HIP compilation and
  GPU-only actual-model tests. Refactor this in the new bundle: GPU compilation
  and GPU-only checks do not require FPGA write-ordering evidence. Enforce the
  ordering gate before any integrated FPGA programming/arming. Add meaningful
  tests that missing evidence still blocks integrated work.
- Prepare a separately runnable GPU-only validation entry point using the
  existing reservation/leases/deadline framework. It must not program, access
  FPGA DMA or depend on sender/NIC traffic. Never extend a booking or bypass
  ownership. GPU-only passing must not imply integrated admission passed.
- Do not auto-submit an integrated campaign until its source gates pass. If
  ordering remains blocked, retain the GPU-only entry point and an explicit
  handoff instead of submitting a falsely qualified full campaign.

## Queue and comparison

- When source gates pass, submit an accepted-image-only admission campaign with
  build ID OPT17_ACCEPTED. No FPGA source jobs. Preserve used_revisions=1 and
  max_revisions=3; retain earlier evidence and failures.
- Follow the prior admission plan, including narrow software error-drain
  prerequisites (CSR63 initially zero, poisoned marker, all GPU work joined,
  complete input/readiness drain, matching invalid recovery response). No
  teardown based solely on stable counters. Physical cleanup remains unqualified
  until tested; incomplete-input failures retain quarantine.
- After admission, the requested performance comparison is fresh matched OPT12
  NET FPGA versus OPT17, with OPT13 as an optional additional GPU control. Same
  aligned inputs, two programming rounds and NET-first-payload to FPGA-verdict
  metric. Admission controls are not performance results.
- Use durable queue notifications. User intervention must say ACTION REQUIRED;
  ordinary progress must not. Next booking is manual, after readiness is known.
