# OPT_13 priority repair portfolio — 2026-11-10

- User authorized repair, validation, launch and monitoring; build host only.
- Preserve OPT14/15 processes and all historical campaigns. Shared limit6;
  this controller uses3, four Vivado threads/job. One slot remains reserved
  while two HBM jobs and three OPT13 physical candidates run.
- Parent: hbm_network_20261107/OPT_13_NET_GPU_P2P_R06/attempt_09;
  unchanged platform cache: attempt_08. Original image SHA256:
  28dd8968dd71188e61e26b64a3f65cec28c607e443340a997dfdd45c0b6427b2.
- New functional-repair episode; retain complete previous timing history.
  The old accepted image failed board admission; no old image is overwritten.

## Qualified repair

- Block GPU and network descriptors during `start_frame`, when accounting clears.
- Explicitly gate payload ingress on the same frame-running condition; ring
  already suppressed ingress during clear. Do not reset the request arbiter.
- Preserve ABI5, app/user200MHz, network250MHz, HBM350MHz, R06 XLA + cached
  ConcreteFunction FP32, full-input HBM storage, autonomous polling, timestamps.
- Preserve model hashes, numerical semantics, capacities and existing parity gates.
- Integrated real-wrapper regression:66 frames, windows1/4, zero→nonzero,
  changing data/lengths, 64KiB boundaries, delayed request acceptance/CQs,
  independent GPU/HBM backpressure, stale mailbox reads, consecutive frames,
  successful-drain checks and idle reset/rearm. External accepted descriptors
  and payload determine acknowledgements; DUT counters never generate them.
- Negative control: same regression rejects original RTL. Original reproducer
  shows2 actual GPU requests vs1counted; repaired source shows1 vs1.

## Build queue

| Job | Work | Dependency | Extra retries |
|---|---|---|---|
| OPT13_FRONTEND | Resynthesize repaired user wrapper; relink cached shell/static | Qualification | 0 |
| OPT13_BASELINE | Accepted Auto_1 + AggressiveExplore flow | FRONTEND | 0 |
| OPT13_PHYSICAL | Auto_1 + AggressiveFanoutOpt before route | FRONTEND | 0 |
| OPT13_PLACEMENT | Explore placement + AggressiveExplore | FRONTEND | 0 |

- Keep targeted Ethernet padding-control replication in every lane.
- Source-only registered inputs; build adapters verify/copy immutable cache into
  their owned work directories, rebase project references and replace generated
  application copies. No top-level shell/HLS regeneration, no FIFO profiling.
- Three physical candidates share one newly synthesized/linked checkpoint.
  They have no independent retry trees. One further physical correction remains
  reserved after evidence review if all candidates fail; a new isolated job must
  record diagnosis and preserve the total four-attempt physical portfolio cap.
- Frontend acceptance means verified synthesis/link artifacts, **not** accepted
  hardware. Physical acceptance requires routed setup/hold closure, correct
  application/user/network/HBM clocks, bitstream generation, source identity,
  resource/timing reports and artifact hashes. Board validation remains false.
- Orchestrator checks completion every10s; reviews every30s for first5min and
  hourly thereafter. Ntfy launch/failure/acceptance;24h stage watchdog. Quiet
  logs do not justify termination. Reconcile real process identity after reboot.

## Remaining board qualification

- No FPGA programming or benchmarks here. Rerun changing-input GPU byte checks,
  numerical parity, mailbox/polling and full drain before primary measurements.
- The descriptor defect is proven; causation of observed stale GPU bytes still
  needs board validation. The separate kernel cleanup fault remains unresolved.
- Native RoCE four-byte padding for odd logical lengths remains unqualified.
- ETA: wrapper synthesis/link then3 parallel physical runs; allow4–7h after
  physical launch, subject to timing closure. Refine from actual stage progress.

## Adapter continuation at01:22 CET

- First campaign opt13_priority_repair_20261110_0115 retained unchanged.
- Vivado user synthesis completed successfully; adapter falsely matched echoed
  Tcl error-handler source. Anchor error detection to actual error lines.
- Fresh campaign opt13_priority_repair_20261110_0122 resumes from hash-verified
  repaired user DCP and source identity; no synthesis repeated, no HDL change.
- Same physical portfolio budget; zero physical attempts consumed so far.
- Extra transport tests: addressed GPU/HBM memory, poison, high48-bit pointers,
  twenty zero-length calls followed by all-255 input, page crossings,64KiB
  sender chunks,1MiB/ring wraparound. Dropped-write injection catches zero bytes.
