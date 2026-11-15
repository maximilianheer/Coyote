# Validated NET benchmarks — presentation revision

Created **2026-11-11**. Measurements: **2026-11-11**, revision008.

- [Report](net_validated_benchmarks.pdf): eleven pages, eight figures.
- [Standalone PNG, SVG and PDF figures](standalone_figures.zip).
- [Statistics](data/statistics.csv), [validation receipts](data/validation_receipts.json), [review](data/review.json).
- Sources and outputs are pinned in [reproducibility_manifest.json](reproducibility_manifest.json).

This report restores the layout and plot conventions of the earlier HBM and
presentation reports. It uses the canonical validated repeat only: 9,600 measured
trials, with warmups excluded. Previous reports and measured sources are preserved.

Synthetic latency and speedup lead the comparison. Setup, reception/wait breakdown
and programming-round repeatability follow. Real-input bars, speedup and scatter
plots are in the appendix, alongside exact values and the validation scope.

Correctness checks passed within their recorded scope. The complete PCIe/GPU
visibility argument remains pending; scientific admission stays provisional.
This presentation revision neither changes the underlying measurements nor
silently promotes their scientific admission.

## Regeneration

Use the project Python environment with numpy, matplotlib and reportlab available.
On the build host, reportlab was installed separately under `/tmp/net-report-deps`
without changing the project environment:

```sh
PYTHONPATH=/tmp/net-report-deps ml_baseline/.venv/bin/python \
  hls4ml/optimize/reports/optimizations/2026-11-11_net_validated_presentation/build_report.py
ml_baseline/.venv/bin/python \
  hls4ml/optimize/reports/optimizations/2026-11-11_net_validated_presentation/review_report.py
```

The generator reuses the archived HBM report's layout methods without editing
them. Source hashes include that dependency. It performs no device operations.
