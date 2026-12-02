"""Fixture and schedule loader helpers for pa_health_audits."""

from pathlib import Path

def resolve_fixture_path(base_dir: Path, filename: str) -> Path:
    return base_dir / filename
