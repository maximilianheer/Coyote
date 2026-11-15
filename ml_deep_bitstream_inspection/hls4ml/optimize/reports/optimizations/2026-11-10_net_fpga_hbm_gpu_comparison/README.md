# NET FPGA, HBM FPGA and HBM GPU_P2P

Created **2026-11-10**. New benchmark campaign: **2026-11-09/10**; historical HBM measurements: **2026-11-08**.

- [Nine-page PDF](net_fpga_hbm_gpu_comparison.pdf).
- [Eight standalone figures](standalone_figures.zip), each with an embedded title, in PNG/SVG/PDF.
- [Comparison values](data/comparison.csv), [evidence hashes](data/evidence_manifest.json), [review](REVIEW.md).

## Measurements

| Path | Variant | Primary interval | Primary measured trials |
| --- | --- | --- | ---: |
| NET FPGA | OPT_12 | First accepted application payload → FPGA verdict | 4,800 across two programs |
| HBM FPGA | OPT_10 | Accepted arm, full input already in HBM → FPGA verdict | 2,400 historical |
| HBM GPU_P2P | OPT_11, R06 | Accepted arm, full input already in HBM → FPGA verdict | 2,400 historical |
| HBM outstanding-window appendix | OPT_16, windows 32/64/128 | Accepted arm, full input already in HBM → FPGA verdict | 14,400 across two programs |

The comparison uses identical SHA-256 input identities. NET includes payload reception;
HBM preload is excluded from HBM intervals. Ratios describe these deployment paths,
not inference-only performance or equal-start network delivery. NET clocks are
200/350 MHz application/HBM; HBM clocks are 250/450 MHz.

## Results and qualifications

- NET real-input medians: **1.392–5.924 ms**; faster than historical HBM GPU_P2P for R2–R8.
- HBM FPGA becomes faster than NET FPGA from R4 onward; it selectively requests 4 MiB for each real input.
- OPT_16 reached windows 32/64/128 but did not materially improve verdict latency.
- NET maximum program-round median drift: **0.01655%**. OPT_16: **2.19275%**.
- Historical OPT_10 program-state variation reaches **9.825%**, preserved in figures.
- NET production admission covers 19 aligned cases; seven odd-length cases remain unqualified.
- Rejected NET GPU OPT_13 measurements are excluded. Historical HBM GPU OPT_11 is distinct.
- The prior HBM report and all original measurements remain unchanged.

## Regenerate

From the repository root:

```bash
ml_baseline/.venv/bin/python hls4ml/optimize/reports/optimizations/2026-11-10_net_fpga_hbm_gpu_comparison/build_report.py
ml_baseline/.venv/bin/python hls4ml/optimize/reports/optimizations/2026-11-10_net_fpga_hbm_gpu_comparison/review_report.py
```

The generator reuses the archived HBM report's layout/export helpers. Dependencies,
source identities and raw-trial paths are recorded in `data/evidence_manifest.json`.
