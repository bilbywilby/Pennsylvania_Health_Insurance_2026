"""Append-only ledger for audit findings."""
from __future__ import annotations
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


class Ledger:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self._path.parent, 0o700)

    def append(self, rec: dict[str, Any]) -> dict[str, Any]:
        """Append a finding. Auto-assigns seq + audited_at."""
        import os
        rec = dict(rec)
        rec["seq"] = self._next_seq()
        rec["audited_at"] = datetime.now(timezone.utc).isoformat()
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
        return rec

    def _next_seq(self) -> int:
        if not self._path.exists():
            return 0
        n = 0
        for line in self._path.read_text().splitlines():
            if line.strip():
                n += 1
        return n

    def read_all(self) -> list[dict[str, Any]]:
        if not self._path.exists():
            return []
        return [
            json.loads(l)
            for l in self._path.read_text().splitlines()
            if l.strip()
        ]

    def read_by_risk(self, risk: str) -> list[dict[str, Any]]:
        target = risk.strip().upper()
        return [r for r in self.read_all()
                if str(r.get("risk_level","")).upper() == target]

    def __len__(self) -> int:
        return len(self.read_all())


def _as_record(finding: Any) -> dict[str, Any]:
    if isinstance(finding, dict):
        return dict(finding)
    return dict(finding.to_record())


def write_jsonl_ledger(findings: Iterable[Any], path: Path | str) -> int:
    """Append findings to a 0600 JSONL ledger; return rows written."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    os.close(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600))
    ledger = Ledger(target)
    n = 0
    for finding in findings:
        ledger.append(_as_record(finding))
        n += 1
    return n
