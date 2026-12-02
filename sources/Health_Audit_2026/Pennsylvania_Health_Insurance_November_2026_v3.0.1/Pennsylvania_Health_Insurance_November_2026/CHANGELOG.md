# Changelog

## 3.0.1 - 2026-11-09

- Fixed: `scripts/push_to_github.sh` failed under `sh` (dash has no `pipefail`); it now re-execs under bash. README now says `bash`.
- Added: `docs/SSOT.md` (single-source-of-truth map, checked by `validate_packet.py`), CI workflow, `.gitattributes` (LF endings).

## 3.0.0 - 2026-11-08

- Added: PID's September 18, 2026 approved 2027 rates (14 individual-market entities, statewide and small-group averages, $94.7M denied).
- Added: reproducible calculations (`scripts/calc_audit.py`) with Decimal arithmetic and unit tests.
- Added: 45-row claims ledger, conflicts register, source-reliability register, per-area summaries, consumer open-enrollment checklist, monthly audit JSON.
- Changed: report rewritten in APA 7 with evidence tiers; calculations in separate subsections.
- Corrected: PY2027 "requested 16.0%" (approved 15.97%, requested 17.14%); trend compounding 8.71% / 12.44%; ACA section 1343 (not 1340); 2027 cost-sharing limit $12,000 / $24,000 (not $9,200); open enrollment dates.
- Withdrawn: 501,459 and 417,158 enrollment figures, six-tier crosswalk hierarchy, compliance conclusions, historical rate table, demographic table.
