# PA_Health_Folded_2026 — Operations Runbook

**Last verified:** 2026-12-02 | **Branch:** `beta/keystonehealth` | **PR:** #18

## Quick Start

```bash
git clone git@github.com:bilbywilby/Pennsylvania_Health_Insurance_2026.git
cd Pennsylvania_Health_Insurance_2026
git checkout beta/keystonehealth
python3 reconcile_fold_manifest.py
bash scripts/check_fold_manifest.sh
sha256sum -c FOLD_MANIFEST.sha256 --quiet
pytest -q
```

## Daily Operations

### Adding a Source File

```bash
cp /path/to/new_report.pdf sources/Health_Audit_2026/
python3 reconcile_fold_manifest.py --write --refresh-sidecar
(cd .manifests && rm -f MANIFEST.sha256.part-* && split -b 3800000 -d -a 3 ../MANIFEST.sha256 MANIFEST.sha256.part- && chmod 0600 MANIFEST.sha256.part-*)
python3 reconcile_fold_manifest.py
sha256sum -c FOLD_MANIFEST.sha256 --quiet
```

### Ingesting a Folded Tree

```bash
python3 scripts/dedup_fold.py --dry-run
python3 scripts/dedup_fold.py
python3 reconcile_fold_manifest.py
bash scripts/check_fold_manifest.sh
pytest -q
```

## CI Troubleshooting

| Symptom | Likely Cause | Fix |
| --- | --- | --- |
| `manifest-gate/gate` fails on `MANIFEST.sha256` | `MANIFEST.sha256` missing or stale relative to `.manifests/` chunks | Ensure `.manifests/MANIFEST.sha256.part-*` are committed and `scripts/check_fold_manifest.sh` reconstructs `MANIFEST.sha256` |
| `python-ci/test` fails | Dependency or path change after deduplication | Inspect failed test log via `gh run view <id> --log-failed` and align test/package imports |
| `ci/verify (push)` fails | Downstream gate/test failure | Resolve underlying manifest or test check and re-push |

## PY2027 Baseline Data (November 2026)

| Metric | Value |
| --- | --- |
| Individual market approved increase | 15.97% (vs. 17.14% requested) |
| Small group approved increase | 10.28% (vs. 11.49% requested) |
| Denied requested premium increases | $94.7 million |
| Ambetter / Oscar Health / Health Partners Plans approved | 35.1% / 1.4% / 18.3% |
| Pennie enrollment (Sep 2026 vs. 2025 peak) | ~417,000 vs. ~497,000 |
| 2027 max annual cost-sharing (self / family) | $12,000 / $24,000 |

## Termux Notes

- Keep `MANIFEST.sha256` out of git staging (exceeds 5 MB limit) and maintain `.manifests/MANIFEST.sha256.part-*` at `3,800,000` bytes (`0600`).
- Use `umask 077`, single-quoted heredocs (`cat << 'EOF'`), and direct script execution (`python3 <test_file>.py -v`) on Termux.
- Clean up `$HOME/.tmp/fold_stage_*` and temporary `pytest-*` folders after runs.
