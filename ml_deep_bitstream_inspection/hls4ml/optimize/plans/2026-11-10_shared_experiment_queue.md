# Shared experiment queue — approved implementation plan

Date: 2026-11-10. Manual booking; no currently running build may be interrupted.

- [x] Add a shared coordinator around buildctl and benchctl, immutable campaign
  definitions, source snapshots, evidence, accepted-image handoffs and ntfy outbox.
- [x] Provide host-wide `bench start`, `bench status`, `bench stop`; optional
  `bench start --for 3h`. One worker, priority then age, no campaign path needed.
- [x] Count all waiting/compilation/measurement time in a maximum five-hour
  reservation. Cleanup starts 15 minutes early. Independent local watchdog
  terminates all owned benchmarking processes at expiry, including guardians.
  Keep quarantine when safe hardware drain is unproven. No automatic reboot.
- [x] Keep six shared build slots, four tool threads per recipe, independent
  non-build work, existing owners and processes untouched.
- [x] Permit three corrective revisions per candidate across build/board failures;
  source/clock/model/metric/acceptance invariants and ancestry are preserved.
- [x] First pilot: corrected OPT13 against fresh OPT12, two reversed rounds,
  20 warmups, 200 measured calls, existing NET metrics and odd-length limitation.
- [ ] Complete hardware admission on the booked GPU host. Device-free tests and
  replayed evidence do not qualify physical execution.
- [ ] Complete NET/OPT17 source and RTL gates before the two new physical builds.
- [ ] Publish/review the pilot report after accepted board measurements.

Implementation/commands: `hls4ml/optimize/orchestration/CAMPAIGNS.md`.
This plan supersedes manual cross-host handoff for newly submitted experiments;
legacy campaigns remain under their existing owners.
