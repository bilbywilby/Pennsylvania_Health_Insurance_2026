# Keystone Health

Offline-first FOSS medical-bill and explanation-of-benefits (EOB)
reconciliation and dispute-letter tool built with Kotlin on Android and an
embedded Python engine (Chaquopy), targeting F-Droid distribution.

> **Status:** Phase 0 in progress: Android scaffold, Gradle 8.9 wrapper, and Ed25519 boundary are committed; APK build and full state_processors.py cryptography removal remain.
> See `HANDOVER.json` for live git status, toolchain pins, and next actions.

## Ed25519 Verification Boundary

All signature verification routes through `verify_ed25519()` in `src/crypto_boundary.py`. Android signature verification uses `Ed25519Verifier` in
Kotlin (platform provider on SDK 33+, explicit BouncyCastle fallback on
earlier API levels), while bundle integrity hashing remains explicit and
separate from signature verification.

## Workflow & Verification

- **Tests:** `pytest -q tests` (prefer `.venv-ci/bin/pytest` if present).
- **Manifest:** `python3 scripts/repo_verify.py manifest-write && python3 scripts/repo_verify.py manifest-check` before committing.
- **Gradle wrapper:** Use `./gradlew` rather than invoking a newer system `gradle` binary directly in-project.
- **Generated docs:** Regenerate `HANDOVER.json` and `README.md` via `KHGEN_DOCS` after repository landings.
