# OPT17 runtime implementation and integrated admission

Implement and queue the missing runtime/checks. Reuse accepted hardware. No FPGA
build, model change or acceptance relaxation is authorized by this preparation.

## Ancestry and scope

- Continue the requirements in `2026-11-10_opt17_integrated_admission.md`.
- Reuse first preparation's pinned inputs, accepted artifacts, proven GPU helper
  sources and completed RTL/source validations:
  `hls4ml/optimize/runs/experiment_queue/preparations/2026-11-10_103528_29932524/work/`.
- Reuse existing passed simulations when hashes match. Do not rerun the unchanged
  full RTL gate suite, FIFO profiling, routed-clock audit or hardware generation.
- Accepted manifest/protocol pointer:
  `hls4ml/optimize/runs/experiment_queue/opt17_review_recovery_active.json`.
- Implement ABI7 adapter, NET transport extension and bounded prequeued R06 runtime.
  Missing runtime code is the work to do, not itself a reason to return blocked.
  Use the existing actual-model capture/wait mechanism; no custom CNN backend.
- Build host has no GPU. Run meaningful device-free tests here; GPU compilation,
  numerical/capture checks and integrated admission belong to the booked worker.
  Source validation must not claim GPU or board acceptance.

## New software-only recovery candidate

- Read the real-wrapper proof and source hashes under the accepted review root:
  `mailbox_error_drain_probe/finding.json`, `mailbox_error_drain_tb.sv`,
  `mailbox_error_drain_nonzero_tb.sv`, and both passing simulation logs.
- Both zero/nonzero payload and opposite response-data/completion orderings passed.
  Control timeout alone keeps polling active. An explicitly invalid NaN CVR4
  payload carrying the matching full trial stops it through its existing fatal
  response path. Ownership stays busy/failed and no valid verdict is accepted.
- This is a candidate supervisor recovery procedure, not qualified board cleanup.
  It changes neither RTL nor inference. Do not count it as a GPU verdict, or use
  it in the successful timed input-to-verdict path.
- Preconditions: stop further sender submissions; join/drain every queued GPU
  operation; retire the batch; ensure complete NET/HBM/GPU payload/readiness drain.
  Apply this recovery only to the post-input GPU/polling fault case. An incomplete
  input/transport failure still retains mappings and quarantine.
- Supervisor then publishes the deliberately invalid full-trial CVR4 token through
  the existing mailbox visibility protocol, outside all primary measurements.
  It must observe a new CSR63 final-payload-completion tick, matching full trial,
  stable CSR61 read count, no result_seen/done, failed ownership, and all complete
  payload/write/readiness evidence. Inspect the exact unchanged poller/control
  source to justify that this means no further reads can issue for that session.
- Keep all mappings alive while establishing this proof. Never infer safety just
  from busy/failed bits or stable counters. The last payload tick must be from
  the matching recovery response, and GPU publication must remain suppressed.
- Qualify this on the actual board before using it for cleanup. If the complete
  proof does not hold, keep mappings/quarantine and emit ACTION REQUIRED.
- After a qualified drain, close contexts normally while driver state is intact,
  verify cleanup, retire the generation, then reprogram/reset for a fresh session.
  No reset-before-drain, no rearming the failed busy frame, no implicit reuse of
  graphs/control allocations, and no automatic reboot or driver-fault recovery.

## Runtime and checks

- Exact metadata/sequence/generation/readiness layouts and FPGA autonomous polling
  come from final BENCHMARK_HANDOFF.md. Preserve FP32 model, weights, tolerance,
  clocks, timestamp meanings and four-byte-aligned NET limitation.
- Prequeue complete finite batches N of acquire wait -> actual R06 graph -> GPU
  CVR4 publication before input starts. Preserve node audit/no host callbacks and
  evidence of no per-request GPU dispatch/visibility fence. Sender CPU is allowed.
- CPU/source tests must check serializers against RTL, sequence/generation and
  buffer lifetime, recovery preconditions/negative cases and source identities.
- On GPU: prove actual graph/numerical behavior first, then program accepted image
  and run exact changing-input GPU bytes, metadata ordering, real inference,
  matching result, windows1/4, zero/nonzero/aligned boundary/large cases, delayed
  delivery/GPU, stale identities, bounded timeout suppression and qualified drain.
  Instrumented validation is separate from primary timing. Trace finite prequeue
  submission and keep batch/compile/capture/queue/memory metadata.

## Queue output

- Produce a self-contained accepted-image-only campaign named
  OPT17_ABI7_ADMISSION_RECOVERY_20261110; one build ID OPT17_ACCEPTED, variant OPT17.
  Preserve repair history: used_revisions1, max_revisions3. No source FPGA jobs.
- Use the same12 aligned real/synthetic workloads, one programming round and one
  post-admission control trial per input, no warmups. These trials are qualification
  controls, not a performance result. Report that distinction prominently.
- max_session_seconds <=1800; use a smaller justified bound if practical. Honor
  worker reservation/STOP/ownership and exclusive board/GPU/NIC leases.
- Copy the terminal-aware programming helper and ACTION REQUIRED notifications.
  No placeholder adapter claiming admission passed. First real GPU/board stages
  must establish their gates before any latency/control collection.
- preparation_validation.json may pass only source/CPU gates; include source
  hashes and evidence. Coordinator then submits the actual admission task.
- If a specific external dependency or physical safety proof cannot be implemented,
  return blocked with exact evidence. Do not build another FPGA or invent a pass.
