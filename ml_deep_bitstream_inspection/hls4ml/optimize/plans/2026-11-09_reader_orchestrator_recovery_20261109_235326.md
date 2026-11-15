# Reader recovery through buildctl

- Build host: hacc-build-03. Build-only; no FPGA programming or benchmarks.
- Six concurrent job limit; four Vivado threads per job. Stage watchdog24h.
- Networking phase accepted OPT12/13 at200/350MHz, fallback diagnostic and native stock RDMA. Native application-HBM control remains timing-failed; preserve that evidence. Reader repairs are now released.
- Recover OPT14 and OPT15 from interrupted attempt_04 inputs. All old attempts and accepted images remain read-only.
- OPT14: same-source physical timing retry from its original routed checkpoint. Editable repair_timing.tcl may change placement/routing directives; never timing constraints or exceptions.
- OPT15: bounded credit/peak arithmetic in hw/src/hdl/reader_window.sv. Only that RTL source is editable. Preserve all64-bit telemetry and exact valid-traffic handshake behavior. Cycle-exact comparison to original RTL is mandatory, including wraparound, independent data/CQ and backpressure at4/32/128 tracking.
- Both: frozen OPT6 CNN, weights, reuse factors, FIFO depths, first-pixel guard, preprocessing semantics, ABI6,250MHz application,450MHz HBM, one card stream and cache orders10/9. No repeat FIFO profiling or HLS export.
- Reuse source-matched original HLS exports and component checkpoints by copying them into each owned workdir. Original cache paths are read-only. All generated outputs must stay in the owned attempt.
- validate: science/source/cache hashes, full original pixel/score/control/RTL/wiring gates, strengthened differential gate for OPT15, migrated project dependency probe.
- build: OPT14 physical continuation; OPT15 user synthesis then linking/routing, bitgen only after routed timing and clocks pass.
- verify: original verify.py with native capacities/cache, routed timing/resources, complete images and source identity; independent artifact hashes and terminal agent acceptance. Board validation remains pending.
- Original attempt_03 was the initial hardware failure. These templates encode corrective opportunity1; register used-repairs1, leaving TWO further corrections within the original three-correction budget. Validation interruptions did not spend another hardware opportunity. Do not reset this history.
- For OPT14, try a different plausible physical correction after a failure within that budget. For OPT15, repair only reader_window.sv; acceptance scripts, golden tests and scientific invariants cannot be weakened.
- Observe startup every30s through5min, completion every10s and progress hourly. Use orchestrator agent reviews and ntfy coyote-build-sdeheredia. Notification retries never restart successful hardware work.
- Stop on success; after the remaining budget is exhausted disclose needs_attention with evidence. Never claim an interrupted status is live without matching process identity.
