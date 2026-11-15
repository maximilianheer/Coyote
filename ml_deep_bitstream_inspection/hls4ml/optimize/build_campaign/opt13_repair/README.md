# OPT13 frame-start repair and transfer qualification

This adapter repairs the accepted OPT13 attempt09 in a fresh source snapshot.
It does not edit archived campaigns or the common OPT12 source.
`frame_start.patch` records the complete RTL change. The patch gates GPU and
network requests while frame accounting clears; it does not reset the arbiter.

Use the new `orchestration/buildctl.py` to run `driver.py validate`, `build`,
then `verify`. Its frozen JSON inputs identify source/cache/qualification hashes,
clocks, model, dependency manifest and physical strategy. Shared synthesis/link
is a dependency of three physical jobs. A frontend pass is not a board image.

Current campaign and continuation rationale are recorded in repository MEMORY.md.
The driver checks unchanged app/user200MHz, network250MHz, HBM350MHz, ABI5 and
R06 FP32 XLA + ConcreteFunction. It preserves the accepted padding-control
replication and requires routed timing closure before bitstream generation.

## Transfer simulations

Run each test with the actual repaired source snapshot and generated Coyote
package, using `simulate.py SOURCE PACKAGE TESTBENCH FRESH_OUTPUT --expected MARKER`.
The runner uses Vivado/XSim2024.2, requires the expected result and rejects tool
errors. XSim needs its normal local process/socket permissions.

| Testbench | Coverage | Expected marker |
|---|---|---|
| frame_boundary_tb.sv |66frames; initialization, counters, independent stalls, drain, reset/rearm |PASS integrated frame-boundary regression frames=66|
| dma_memory_tb.sv |93frames; addressed GPU/HBM memory, poison,20empty→all255,1MiB/ring wrap |PASS addressed DMA memory regression frames=93 images=93|
| dma_address_tb.sv |Same93frames with high48-bit pointers and page crossings |PASS high-address DMA memory regression frames=93 images=93|
| dma_native_chunk_tb.sv |Same93frames with64KiB sender request geometry |PASS native-chunk DMA memory regression frames=93 images=93|
| dma_large_tb.sv |60MiB,128MiB-minus64B,small-frame rearm |PASS large-input DMA memory regression frames=4 images=4|

The addressed-memory tests derive writes and acknowledgements from accepted
external descriptors and payload, never from DUT accounting. GPU publication
requires verified memory bytes. GPU and HBM each have independent backpressure.
The default regression uses the real wrapper, control, arbiter, ring and poller;
only the debug ILA is stubbed.

Negative controls:

- Original wrapper fails the boundary regression.
- GPU-only frame guard still fails on the network request boundary.
- Run the compiled dma_memory snapshot with `-testplusarg DROP_GPU_WORD`:
  it must reject frame21 byte0 as00 instead offf. This is an expected test
  failure, not a passing hardware frame.

These testbench files are intentionally retained as separate experiment source
snapshots. Simulation evidence pins and archives the exact files used.

## What these checks cannot prove

This is application-level RTL with native Coyote interfaces and an external
memory model. It is not a physical PCIe, RoCE, AMD GPU cache or driver simulation.
The memory model commits accepted payload before acknowledging the DMA request.
Actual external-write visibility must pass GPU D2H byte verification on the
board before inference, followed by numerical, mailbox and full-drain admission.
No TensorFlow numerical execution is claimed by the fixed simulation verdict.
Native RoCE odd-length padding and the separate kernel cleanup fault remain
unresolved. Do not collect primary timings or release live mappings on the
strength of simulation or build acceptance alone.
