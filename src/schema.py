import hashlib
import hmac
import json
import os
from dataclasses import dataclass, field, asdict, fields as dataclass_fields
from datetime import date
from enum import Enum, auto
from typing import Optional, Dict, Any


class ProviderType(Enum):
    NONPROFIT = auto()
    FORPROFIT = auto()
    GOVERNMENT = auto()
    UNKNOWN = auto()


class CollectorRole(Enum):
    ORIGINAL_CREDITOR = auto()
    THIRD_PARTY_COLLECTOR = auto()


class ClaimStatus(Enum):
    PENDING = auto()
    TIME_BARRED = auto()
    VIOLATION_FOUND = auto()
    COMPLIANT = auto()


class ReviewStatus(Enum):
    UNREVIEWED = auto()
    CONFIRMED_VIOLATION = auto()
    FALSE_POSITIVE = auto()
    ESCALATED_TO_COUNSEL = auto()


@dataclass(frozen=True)
class ClaimRecord:
    claim_id: str
    patient_token: str
    provider_id: str
    provider_type: ProviderType
    date_of_service: date
    billed_amount: float
    paid_amount: float
    is_emergency: bool
    is_out_of_network: bool
    has_financial_assistance_applied: bool
    collector_role: CollectorRole = CollectorRole.ORIGINAL_CREDITOR
    last_payment_date: Optional[date] = None
    written_ack_date: Optional[date] = None
    collection_fee_added: float = 0.0
    contract_authorizes_fee: bool = False
    threatened_unlawful_action: bool = False
    disputed_in_writing: bool = False
    verification_provided: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)

    consumer_cost_share_demanded: Optional[float] = None
    is_emergency_service: Optional[bool] = None
    is_oon_ancillary_at_in_network_facility: Optional[bool] = None
    is_nonprofit_501r_hospital: Optional[bool] = None
    fap_screened_or_120_days_elapsed: Optional[bool] = None
    eca_initiated: Optional[bool] = None

    @classmethod
    def from_rule_payload(cls, payload: Dict[str, Any]) -> "ClaimRecord":
        """Build a ClaimRecord preserving explicit v2 rule fields without silent coercion."""
        dos_raw = payload.get("date_of_service")
        if isinstance(dos_raw, date):
            dos = dos_raw
        elif isinstance(dos_raw, str) and dos_raw:
            dos = date.fromisoformat(dos_raw)
        else:
            dos = date(1970, 1, 1)

        def _opt_date(val: Any) -> Optional[date]:
            if val is None:
                return None
            if isinstance(val, date):
                return val
            if isinstance(val, str) and val:
                return date.fromisoformat(val)
            return None

        def _opt_bool(key: str) -> Optional[bool]:
            if key not in payload or payload[key] is None:
                return None
            if isinstance(payload[key], bool):
                return payload[key]
            raise ValueError(f"Field '{key}' must be a boolean or null")

        def _opt_float(key: str) -> Optional[float]:
            if key not in payload or payload[key] is None:
                return None
            if isinstance(payload[key], bool):
                raise ValueError(f"Field '{key}' must be numeric or null")
            return float(payload[key])

        ptype_raw = payload.get("provider_type", ProviderType.UNKNOWN)
        if isinstance(ptype_raw, ProviderType):
            ptype = ptype_raw
        elif isinstance(ptype_raw, str) and hasattr(ProviderType, ptype_raw.upper()):
            ptype = ProviderType[ptype_raw.upper()]
        else:
            ptype = ProviderType.UNKNOWN

        crole_raw = payload.get("collector_role", CollectorRole.ORIGINAL_CREDITOR)
        if isinstance(crole_raw, CollectorRole):
            crole = crole_raw
        elif isinstance(crole_raw, str) and hasattr(CollectorRole, crole_raw.upper()):
            crole = CollectorRole[crole_raw.upper()]
        else:
            crole = CollectorRole.ORIGINAL_CREDITOR

        known_keys = {f.name for f in dataclass_fields(cls)}
        extra_meta = {k: v for k, v in payload.items() if k not in known_keys}
        if payload.get("metadata") and isinstance(payload["metadata"], dict):
            extra_meta = {**payload["metadata"], **extra_meta}

        billed = float(payload["billed_amount"]) if payload.get("billed_amount") is not None else 0.0
        paid = float(payload["paid_amount"]) if payload.get("paid_amount") is not None else 0.0
        is_emerg = bool(payload["is_emergency"]) if payload.get("is_emergency") is not None else False
        is_oon = bool(payload["is_out_of_network"]) if payload.get("is_out_of_network") is not None else False
        has_fap = bool(payload["has_financial_assistance_applied"]) if payload.get("has_financial_assistance_applied") is not None else False

        return cls(
            claim_id=str(payload.get("claim_id") or ""),
            patient_token=str(payload.get("patient_token") or ""),
            provider_id=str(payload.get("provider_id") or ""),
            provider_type=ptype,
            date_of_service=dos,
            billed_amount=billed,
            paid_amount=paid,
            is_emergency=is_emerg,
            is_out_of_network=is_oon,
            has_financial_assistance_applied=has_fap,
            collector_role=crole,
            last_payment_date=_opt_date(payload.get("last_payment_date")),
            written_ack_date=_opt_date(payload.get("written_ack_date")),
            collection_fee_added=float(payload["collection_fee_added"]) if payload.get("collection_fee_added") is not None else 0.0,
            contract_authorizes_fee=bool(payload["contract_authorizes_fee"]) if payload.get("contract_authorizes_fee") is not None else False,
            threatened_unlawful_action=bool(payload["threatened_unlawful_action"]) if payload.get("threatened_unlawful_action") is not None else False,
            disputed_in_writing=bool(payload["disputed_in_writing"]) if payload.get("disputed_in_writing") is not None else False,
            verification_provided=bool(payload["verification_provided"]) if payload.get("verification_provided") is not None else True,
            metadata=extra_meta,
            consumer_cost_share_demanded=_opt_float("consumer_cost_share_demanded"),
            is_emergency_service=_opt_bool("is_emergency_service"),
            is_oon_ancillary_at_in_network_facility=_opt_bool("is_oon_ancillary_at_in_network_facility"),
            is_nonprofit_501r_hospital=_opt_bool("is_nonprofit_501r_hospital"),
            fap_screened_or_120_days_elapsed=_opt_bool("fap_screened_or_120_days_elapsed"),
            eca_initiated=_opt_bool("eca_initiated"),
        )

    def to_json(self) -> str:
        data = asdict(self)
        data["date_of_service"] = self.date_of_service.isoformat()
        data["last_payment_date"] = self.last_payment_date.isoformat() if self.last_payment_date else None
        data["written_ack_date"] = self.written_ack_date.isoformat() if self.written_ack_date else None
        data["provider_type"] = self.provider_type.name
        data["collector_role"] = self.collector_role.name
        return json.dumps(data)


class PIISanitizer:
    def __init__(self, salt: Optional[bytes] = None):
        resolved_salt = salt or os.environ.get("KEYSTONE_HMAC_SALT", "").encode("utf-8")
        if len(resolved_salt) < 16:
            raise ValueError("KEYSTONE_HMAC_SALT must be at least 16 bytes.")
        self._salt = resolved_salt

    def sanitize(self, value: str) -> str:
        if not value:
            return "NULL_TOKEN"
        return hmac.new(
            self._salt,
            msg=value.strip().lower().encode("utf-8"),
            digestmod=hashlib.sha256,
        ).hexdigest()
