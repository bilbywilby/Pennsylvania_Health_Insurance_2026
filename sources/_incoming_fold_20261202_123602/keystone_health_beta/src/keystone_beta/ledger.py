"""Atomic JSONL audit ledger writer."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Iterable

from keystone_beta.auditor import AuditFinding


def write_jsonl_ledger(findings: Iterable[AuditFinding], output_path: Path) -> Path:
    """Atomically write findings as newline-delimited JSON with 0600 permissions."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(output_path.parent, 0o700)

    lines = [json.dumps(item.to_dict(), sort_keys=True) for item in findings]
    payload = ("\n".join(lines) + "\n") if lines else ""

    fd, tmp_name = tempfile.mkstemp(prefix=f".{output_path.name}.", dir=str(output_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, output_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise

    return output_path
