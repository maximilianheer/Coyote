# Review — 2026-11-10

- **Automated checks passed:** 36 comparison rows, 12 inputs, all completed stage counts,
  1,056 clock-calibration blocks, finite/nonnegative metrics, p95 ordering, source/image
  hashes, representative timeline ordering, 8 titled figure exports and 9 PDF pages.
- **Visual review passed:** all nine PDF pages rendered and inspected. Titles, legends,
  axis labels, bar annotations, resource percentages and table text are visible; no
  clipping or overlapping text found.
- **Measurement review:** NET and HBM origins are explicit; different clocks remain
  disclosed. Timeline lanes overlap and are not summed. p95 markers are distinguished
  from historical OPT_10 programming-state ranges. No rejected OPT_13 primary timing
  or special cutoff diagnostics entered the comparison.
- **Scope limitations retained:** historical HBM controls were not remeasured; OPT_10
  cross-program variation remains unresolved; NET odd-length production admission
  remains incomplete. OPT_16 is a separate HBM appendix, not a NET variant.

Machine-readable checks: `data/review.json`. Figure and numerical data: `data/`.
