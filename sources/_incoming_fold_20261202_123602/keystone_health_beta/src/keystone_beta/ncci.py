"""CMS NCCI Procedure-to-Procedure (PTP) pair and modifier validator."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

ALLOWED_OVERRIDE_MODIFIERS = {"59", "XE", "XS", "XP", "XU"}


@dataclass(frozen=True)
class NCCIPTPPair:
    """Represents an NCCI PTP edit between comprehensive and component CPT/HCPCS codes."""

    col1_code: str
    col2_code: str
    modifier_indicator: str  # "0" = disallowed, "1" = modifier allowed, "9" = N/A
    effective_date: date | None = None
    deletion_date: date | None = None

    def is_active(self, on_date: date) -> bool:
        if self.effective_date is not None and on_date < self.effective_date:
            return False
        if self.deletion_date is not None and on_date > self.deletion_date:
            return False
        return True


@dataclass(frozen=True)
class NCCIEditFinding:
    """Result of evaluating an NCCI PTP pair against claim codes and modifiers."""

    col1_code: str
    col2_code: str
    modifier_indicator: str
    provided_modifiers: list[str]
    status: str  # "OK", "MODIFIER_REQUIRED", "BUNDLING_VIOLATION"
    reason: str


class NCCIPTPChecker:
    """Loads NCCI PTP edit pairs and checks claim procedure bundles and modifiers."""

    def __init__(self, pairs: list[NCCIPTPPair] | None = None) -> None:
        self.pairs: list[NCCIPTPPair] = list(pairs or [])

    @classmethod
    def from_json_file(cls, path: Path) -> "NCCIPTPChecker":
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = raw.get("pairs", raw) if isinstance(raw, dict) else raw
        parsed: list[NCCIPTPPair] = []
        for item in items:
            eff = date.fromisoformat(item["effective_date"]) if item.get("effective_date") else None
            dele = date.fromisoformat(item["deletion_date"]) if item.get("deletion_date") else None
            parsed.append(
                NCCIPTPPair(
                    col1_code=str(item["col1_code"]).strip(),
                    col2_code=str(item["col2_code"]).strip(),
                    modifier_indicator=str(item.get("modifier_indicator", "0")).strip(),
                    effective_date=eff,
                    deletion_date=dele,
                )
            )
        return cls(parsed)

    @classmethod
    def from_delimited_file(cls, path: Path, delimiter: str = "\t") -> "NCCIPTPChecker":
        parsed: list[NCCIPTPPair] = []
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle, delimiter=delimiter)
            for row in reader:
                col1 = (row.get("col1_code") or "").strip()
                col2 = (row.get("col2_code") or "").strip()
                if not col1 or not col2:
                    continue
                eff_raw = (row.get("effective_date") or "").strip()
                del_raw = (row.get("deletion_date") or "").strip()
                parsed.append(
                    NCCIPTPPair(
                        col1_code=col1,
                        col2_code=col2,
                        modifier_indicator=(row.get("modifier_indicator") or "0").strip(),
                        effective_date=date.fromisoformat(eff_raw) if eff_raw else None,
                        deletion_date=date.fromisoformat(del_raw) if del_raw else None,
                    )
                )
        return cls(parsed)

    def evaluate_claim(self, claim: dict[str, Any], on_date: date) -> list[NCCIEditFinding]:
        primary_cpt = str(claim.get("cpt_code", "")).strip()
        secondary_codes = [str(c).strip() for c in claim.get("secondary_cpt_codes", []) if str(c).strip()]
        all_codes = [c for c in [primary_cpt, *secondary_codes] if c]
        code_set = set(all_codes)

        modifiers = {
            m.strip().upper()
            for m in claim.get("modifiers", [])
            if isinstance(m, str) and m.strip()
        }
        single_mod = str(claim.get("modifier", "")).strip().upper()
        if single_mod:
            modifiers.add(single_mod)

        findings: list[NCCIEditFinding] = []
        for pair in self.pairs:
            if not pair.is_active(on_date):
                continue
            if pair.col1_code in code_set and pair.col2_code in code_set:
                ind = pair.modifier_indicator
                if ind == "9":
                    findings.append(
                        NCCIEditFinding(
                            col1_code=pair.col1_code,
                            col2_code=pair.col2_code,
                            modifier_indicator=ind,
                            provided_modifiers=sorted(modifiers),
                            status="OK",
                            reason=f"NCCI PTP pair ({pair.col1_code}, {pair.col2_code}) indicator 9 (not applicable)",
                        )
                    )
                elif ind == "1":
                    if modifiers.intersection(ALLOWED_OVERRIDE_MODIFIERS):
                        findings.append(
                            NCCIEditFinding(
                                col1_code=pair.col1_code,
                                col2_code=pair.col2_code,
                                modifier_indicator=ind,
                                provided_modifiers=sorted(modifiers),
                                status="OK",
                                reason=f"NCCI PTP pair ({pair.col1_code}, {pair.col2_code}) allowed with valid modifier",
                            )
                        )
                    else:
                        findings.append(
                            NCCIEditFinding(
                                col1_code=pair.col1_code,
                                col2_code=pair.col2_code,
                                modifier_indicator=ind,
                                provided_modifiers=sorted(modifiers),
                                status="MODIFIER_REQUIRED",
                                reason=(
                                    f"NCCI PTP pair ({pair.col1_code}, {pair.col2_code}) requires an allowed "
                                    f"modifier ({', '.join(sorted(ALLOWED_OVERRIDE_MODIFIERS))})"
                                ),
                            )
                        )
                else:
                    findings.append(
                        NCCIEditFinding(
                            col1_code=pair.col1_code,
                            col2_code=pair.col2_code,
                            modifier_indicator=ind,
                            provided_modifiers=sorted(modifiers),
                            status="BUNDLING_VIOLATION",
                            reason=(
                                f"NCCI PTP bundling violation for ({pair.col1_code}, {pair.col2_code}) "
                                f"with modifier indicator {ind or '0'}"
                            ),
                        )
                    )
        return findings
