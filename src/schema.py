import hashlib
import hmac
import json
import os
from dataclasses import dataclass, field, asdict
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
