# Accepted NET benchmark — 15 November 2026

Measurements: **11 November 2026**, validated revision008. Report created:
**15 November 2026**. This supersedes the presentation status of the November11
report; all earlier reports and sealed observations remain preserved.

- [PDF report](net_validated_benchmarks.pdf)
- [Standalone PNG, SVG and PDF figures](standalone_figures.zip)
- [Numerical review](data/review.json), [statistics](data/statistics.csv)
- [Provenance manifest](reproducibility_manifest.json)

The user explicitly admitted the validated run as non-provisional primary evidence.
Its effective labels are `scientific_admission=standard`,
`eligible_for_primary_results=true` and `correctness=passed`. The report binds the
run's hashed `admission_decision.json`; original receipts retain their historical
labels. Revision007, where validation was skipped, is not included or admitted.

Figure names are FPGA_HLS4ML and GPU_P2P. The methodology explains finite
prequeuing, which removes per-request CPU dispatch from the timed GPU inference
path. Preparation and network submission still use host software.

The benchmark contains 9,600 measured calls across two programming rounds.
Changing-input checks passed, and the subsequent 32-case ordering audit passed.
No universal PCIe or external-DMA visibility theorem is asserted. That distinction
does not prevent admission of these experimental observations.

## Reproduction

```sh
PYTHONPATH=/tmp/net-report-deps ml_baseline/.venv/bin/python \
  hls4ml/optimize/reports/optimizations/2026-11-15_net_accepted_presentation/build_report.py
ml_baseline/.venv/bin/python \
  hls4ml/optimize/reports/optimizations/2026-11-15_net_accepted_presentation/review_report.py
```

Requires numpy, matplotlib and reportlab. The temporary reportlab installation
is separate from the project environment. `layout_support.py` extracts the
established layout methods from the archived HBM report, avoiding its obsolete
root-discovery dependency. Both sources are pinned. No device actions occur.
