# OPT17 packet-conditioned ordering proof

- User authorizes autonomous diagnostics, missing validation and bounded repairs.
  Run the checks needed to resolve this task; do not stop just because a check
  has not yet been implemented. No new FPGA builds or programming on build host.
- Previous detailed work is in preparation
  `hls4ml/optimize/runs/experiment_queue/preparations/2026-11-10_113201_fbb9ac53/work/`.
  Reuse it and its exact source/checkpoint hashes. Its GPU-only runtime is now
  independently queued as OPT17_GPU_ONLY_VALIDATION_20261110_1306; do not duplicate
  that task or change its frozen inputs. Prior preparations remain preserved.
- Resolve the specific packet-conditioned gaps in bundle/BLOCKERS.json, rather
  than rerunning its 35 CPU tests, 11 RTL gates or repeating raw FIFO inspection.
  Trace SOP/straddle lane selection, write request type, header assembly and
  rreq_rro_ff gating across reqdtlpSm512/reqdtlpSm and RQ_FIFO state.
- Use exact available generated source when possible. Otherwise extract a bounded
  logic cone with LUT equations/CE/reset and independently check the write-header
  properties with symbolic truth evaluation, a targeted simulator or formal
  assertions. Derive and verify assumptions; don't merely assert header bits
  constant across payload beats. Both permitted SOP positions must be covered.
- Bind evidence to the accepted image/static checkpoint. Prove requester/function,
  matching TC, RO=0 and IDO=0 for relevant accepted writes, and ordered use of the
  shared C2H path. Check original primitive definitions/tool compatibility where
  reading the 2022.1.2 checkpoint with 2024.2 alters the in-memory netlist.
- Record relevant configuration assumptions for GPU-host preflight. Physical GPU
  marker-acquire and byte/numerical validation remain necessary after this proof.
- You may prepare a concrete read-only GPU-host diagnostic if configuration data
  is missing; describe exact commands and required lease/device state for queueing.
  Do not guess host access or use a board test as proof of a universal invariant.
- Preserve ABI7, clocks, R06 model/weights, tolerance, finite prequeue and all narrow
  timeout/recovery conditions. No ILA build, custom CNN, profiling or clock changes.
- If proof succeeds, prepare the accepted-image-only integrated admission campaign
  with OPT17_ACCEPTED, source hashes and tested checks. Preserve repair history
  used1/max3. Cross-reference GPU-only results if completed; numerical success
  there alone does not prove integrated board acceptance.
- If genuinely blocked after these concrete investigations, return exact evidence
  and the smallest external dependency or separately authorized instrumentation
  required. No vague 'needs validation' outcome; no fabricated attestation.
- Fresh matched performance comparison remains OPT12 NET FPGA versus OPT17, two
  programming rounds, same inputs and NET-first-payload-to-FPGA-verdict metric.
