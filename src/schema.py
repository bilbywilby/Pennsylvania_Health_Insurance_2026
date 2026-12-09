#!/usr/bin/env python3
"""Typed claim intake and salted HMAC-SHA256 PII pseudonymization.

This module is the privacy boundary for the Keystone Health forensic audit
engine.  Raw patient identifiers are accepted only long enough to validate
and tokenize them; the resulting ``ClaimRecord`` contains pseudonymous tokens
and never retains the raw values.

Design constraints
------------------
* Python 3.12 standard library only.
* No network access, no telemetry, no PII in logs or error messages.
* One HMAC key and salt per deployment.  Rotating either changes all tokens
  and join keys, so tokenized records must be regenerated.
* Tokens are deterministic for the same key, salt, domain, and normalized
  value.  This preserves cross-record joinability without exposing the input.

This module is technical tooling, not legal advice.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0"

_CLAIM_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_NPI_RE = re.compile(r"^\d{10}$")
_CPT_RE = re.compile(r"^[A-Z0-9]{5}$")
_MODIFIER_RE = re.compile(r"^[A-Z0-9]{2}$")
_TOKEN_RE = re.compile(r"^v1:[a-z0-9_]+:[0-9a-f]{64}$")
_KEY_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{16}$")
_DOMAIN_RE = re.compile(r"^[a-z0-9_]+$")
_POSTAL_RE = re.compile(r"^\d{5}(?:-\d{4})?$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

_MONEY = Decimal("0.01")
_RATE = Decimal("0.0001")
_UNITS = Decimal("0.01")

_PATIENT_RAW_FIELDS = frozenset(
    {
        "name",
        "dob",
        "ssn",
        "mrn",
        "member_id",
        "street",
        "city",
        "state",
        "postal_code",
        "phone",
        "email",
    }
)

_SUBJECT_FIELDS = frozenset(
    {
        "key_fingerprint",
        "join_key",
        "name_token",
        "dob_token",
        "ssn_token",
        "mrn_token",
        "member_id_token",
        "address_token",
        "city_token",
        "state_token",
        "postal_code_token",
        "phone_token",
        "email_token",
    }
)

_ROOT_FIELDS = frozenset(
    {
        "schema_version",
        "claim_id",
        "claim_type",
        "patient",
        "subject",
        "source_claim_number",
        "source_claim_number_token",
        "service_date",
        "statement_date",
        "first_billing_date",
        "first_post_discharge_bill_date",
        "payer_name",
        "plan_name",
        "plan_type",
        "provider_name",
        "provider_npi",
        "facility_name",
        "facility_npi",
        "facility_network",
        "provider_network",
        "emergency",
        "self_pay",
        "billing",
        "lines",
        "collection",
        "sol",
        "financial_assistance",
        "pricing",
    }
)


class ClaimSchemaError(ValueError):
    """A claim failed structural or semantic validation.

    Messages identify the field path and the expectation, never the value.
    """

    def __init__(self, path: str, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}")


class SanitizerConfigError(RuntimeError):
    """The PII sanitizer is missing or configured with weak material."""


class _StrEnum(str, Enum):
    @classmethod
    def values(cls) -> list[str]:
        return [item.value for item in cls]

    @classmethod
    def parse(cls, value: Any, path: str) -> "_StrEnum":
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise ClaimSchemaError(path, f"expected one of {cls.values()}")
        try:
            return cls(value)
        except ValueError:
            raise ClaimSchemaError(path, f"expected one of {cls.values()}") from None


class ClaimType(_StrEnum):
    EOB = "eob"
    ITEMIZED_BILL = "itemized_bill"
    COLLECTION_LETTER = "collection_letter"


class PlanType(_StrEnum):
    COMMERCIAL_FULLY_INSURED = "commercial_fully_insured"
    SELF_FUNDED_ERISA = "self_funded_erisa"
    GOVERNMENT = "government"
    SELF_PAY = "self_pay"
    UNKNOWN = "unknown"


class NetworkStatus(_StrEnum):
    IN_NETWORK = "in_network"
    OUT_OF_NETWORK = "out_of_network"
    UNKNOWN = "unknown"


class CollectorType(_StrEnum):
    THIRD_PARTY = "third_party"
    CREDITOR = "creditor"
    NONE = "none"


class EcaType(_StrEnum):
    LIEN = "lien"
    JUDGMENT = "judgment"
    GARNISHMENT = "garnishment"
    CREDIT_REPORT = "credit_report"
    OTHER = "other"


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _expect_mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ClaimSchemaError(path, "expected an object")
    return value


def _reject_unknown(value: Mapping[str, Any], allowed: frozenset[str], path: str) -> None:
    if set(value) - allowed:
        # Do not echo field names: a malformed record could use a value as a key.
        raise ClaimSchemaError(path, "contains unsupported field(s)")


def _require(value: Mapping[str, Any], key: str, path: str) -> Any:
    if key not in value:
        raise ClaimSchemaError(f"{path}.{key}", "required")
    return value[key]


def _clean_text(value: Any, path: str, *, max_length: int = 200) -> str:
    if not isinstance(value, str):
        raise ClaimSchemaError(path, "expected text")
    text = value.strip()
    if not text:
        raise ClaimSchemaError(path, "must not be blank")
    if len(text) > max_length:
        raise ClaimSchemaError(path, f"must be at most {max_length} characters")
    return text


def _optional_text(
    value: Mapping[str, Any], key: str, path: str, *, max_length: int = 200
) -> str | None:
    raw = value.get(key)
    if raw is None:
        return None
    return _clean_text(raw, f"{path}.{key}", max_length=max_length)


def _parse_date(value: Any, path: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ClaimSchemaError(path, "expected an ISO date (YYYY-MM-DD)")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ClaimSchemaError(path, "expected an ISO date (YYYY-MM-DD)") from None


def _required_date(value: Any, path: str) -> date:
    parsed = _parse_date(value, path)
    if parsed is None:
        raise ClaimSchemaError(path, "required")
    return parsed


def _parse_datetime(value: Any, path: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ClaimSchemaError(path, "expected an ISO 8601 timestamp with timezone")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ClaimSchemaError(path, "expected an ISO 8601 timestamp with timezone") from None
    if parsed.tzinfo is None:
        raise ClaimSchemaError(path, "timezone offset is required")
    return parsed.astimezone(timezone.utc)


def _parse_decimal(
    value: Any, path: str, quantum: Decimal, *, places: int
) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ClaimSchemaError(path, "expected a non-negative decimal")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ClaimSchemaError(path, "expected a non-negative decimal") from None
    if not parsed.is_finite() or parsed < 0:
        raise ClaimSchemaError(path, "expected a non-negative decimal")
    try:
        quantized = parsed.quantize(quantum, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise ClaimSchemaError(path, "decimal is outside the supported range") from None
    if quantized != parsed:
        raise ClaimSchemaError(path, f"expected at most {places} decimal places")
    return quantized


def _parse_int(value: Any, path: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ClaimSchemaError(path, "expected a non-negative integer")
    if value < 0:
        raise ClaimSchemaError(path, "expected a non-negative integer")
    return value


def _required_int(value: Any, path: str) -> int:
    parsed = _parse_int(value, path)
    if parsed is None:
        raise ClaimSchemaError(path, "required")
    return parsed


def _required_decimal(
    value: Any, path: str, quantum: Decimal, *, places: int
) -> Decimal:
    parsed = _parse_decimal(value, path, quantum, places=places)
    if parsed is None:
        raise ClaimSchemaError(path, "required")
    return parsed


def _parse_bool(value: Any, path: str, *, default: bool = False) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ClaimSchemaError(path, "expected a boolean")
    return value


def _parse_enum(enum_type: type[_StrEnum], value: Any, path: str) -> Any:
    if value is None:
        return None
    return enum_type.parse(value, path)


def _parse_sequence(value: Any, path: str) -> Sequence[Any]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ClaimSchemaError(path, "expected an array")
    return value


def _parse_token(value: Any, path: str, *, domain: str | None = None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _TOKEN_RE.match(value):
        raise ClaimSchemaError(path, "invalid pseudonymous token")
    if domain is not None and not value.startswith(f"v1:{domain}:"):
        raise ClaimSchemaError(path, "token domain mismatch")
    return value


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------


def _norm_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _norm_name(value: str) -> str:
    return _norm_text(value)


def _norm_identifier(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKC", value).casefold())
    if not normalized:
        raise ValueError("identifier has no usable characters")
    return normalized


def _norm_phone(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        raise ValueError("phone must contain 10 digits")
    return digits


def _norm_state(value: str) -> str:
    state = value.strip().upper()
    if not re.fullmatch(r"[A-Z]{2}", state):
        raise ValueError("state must be a two-letter code")
    return state


def _norm_postal(value: str) -> str:
    postal = value.strip().upper()
    if not _POSTAL_RE.match(postal):
        raise ValueError("postal code must be ZIP or ZIP+4")
    return postal


def _norm_email(value: str) -> str:
    email = unicodedata.normalize("NFKC", value).strip().casefold()
    if not _EMAIL_RE.match(email):
        raise ValueError("email address is not valid")
    return email


def _norm_ssn(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) != 9:
        raise ValueError("SSN must contain 9 digits")
    return digits


def _normalize_patient(patient: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and canonicalize a raw patient block without retaining it."""

    patient = _expect_mapping(patient, "patient")
    _reject_unknown(patient, _PATIENT_RAW_FIELDS, "patient")

    name = _optional_text(patient, "name", "patient", max_length=200)
    dob = _parse_date(patient.get("dob"), "patient.dob")
    if dob is not None:
        if dob > date.today():
            raise ClaimSchemaError("patient.dob", "must not be in the future")
        if dob < date(1900, 1, 1):
            raise ClaimSchemaError("patient.dob", "must be on or after 1900-01-01")

    def normalized(extractor: Any, key: str) -> str | None:
        raw = _optional_text(patient, key, "patient", max_length=200)
        if raw is None:
            return None
        try:
            return extractor(raw)
        except ValueError as exc:
            raise ClaimSchemaError(f"patient.{key}", str(exc)) from None

    ssn = normalized(_norm_ssn, "ssn")
    mrn = normalized(_norm_identifier, "mrn")
    member_id = normalized(_norm_identifier, "member_id")
    street = _optional_text(patient, "street", "patient", max_length=200)
    city = _optional_text(patient, "city", "patient", max_length=100)
    state = normalized(_norm_state, "state")
    postal_code = normalized(_norm_postal, "postal_code")
    phone = normalized(_norm_phone, "phone")
    email = normalized(_norm_email, "email")

    if not any((name, ssn, mrn, member_id)):
        raise ClaimSchemaError(
            "patient",
            "at least one of name, ssn, mrn, or member_id is required",
        )

    return {
        "name": name,
        "dob": dob,
        "ssn": ssn,
        "mrn": mrn,
        "member_id": member_id,
        "street": street,
        "city": city,
        "state": state,
        "postal_code": postal_code,
        "phone": phone,
        "email": email,
    }


def _join_seed(patient: Mapping[str, Any]) -> str:
    if patient["member_id"]:
        return f"member_id:{patient['member_id']}"
    if patient["mrn"]:
        return f"mrn:{patient['mrn']}"
    if patient["ssn"]:
        return f"ssn:{patient['ssn']}"
    if patient["name"] and patient["dob"]:
        return f"name:{_norm_name(patient['name'])}|dob:{patient['dob'].isoformat()}"
    if patient["name"]:
        return f"name:{_norm_name(patient['name'])}"
    raise ClaimSchemaError("patient", "no stable identifier available for a join key")


# ---------------------------------------------------------------------------
# PII sanitizer
# ---------------------------------------------------------------------------


class PiiSanitizer:
    """Salted HMAC-SHA256 tokenizer with domain separation.

    ``key`` must be at least 32 bytes and ``salt`` at least 16 bytes.  The
    sanitizer is intentionally constructed from explicit material rather than
    a built-in default, so a missing deployment secret fails closed.
    """

    MIN_KEY_BYTES = 32
    MIN_SALT_BYTES = 16

    __slots__ = ("_key", "_salt", "_fingerprint")

    def __init__(self, key: str | bytes, salt: str | bytes) -> None:
        key_bytes = key.encode("utf-8") if isinstance(key, str) else key
        salt_bytes = salt.encode("utf-8") if isinstance(salt, str) else salt
        if not isinstance(key_bytes, bytes) or len(key_bytes) < self.MIN_KEY_BYTES:
            raise SanitizerConfigError(
                f"PII HMAC key must be at least {self.MIN_KEY_BYTES} bytes"
            )
        if not isinstance(salt_bytes, bytes) or len(salt_bytes) < self.MIN_SALT_BYTES:
            raise SanitizerConfigError(
                f"PII HMAC salt must be at least {self.MIN_SALT_BYTES} bytes"
            )
        self._key = key_bytes
        self._salt = salt_bytes
        digest = hmac.new(
            self._key,
            b"keystone:pii:v1:fingerprint\x00" + self._salt,
            hashlib.sha256,
        ).hexdigest()
        self._fingerprint = digest[:16]

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        key_var: str = "KEYSTONE_PII_HMAC_KEY",
        salt_var: str = "KEYSTONE_PII_HMAC_SALT",
    ) -> "PiiSanitizer":
        environ = os.environ if env is None else env
        key = environ.get(key_var)
        salt = environ.get(salt_var)
        if not key or not salt:
            raise SanitizerConfigError(
                f"set {key_var} and {salt_var}; no default key is provided"
            )
        return cls(key, salt)

    @property
    def key_fingerprint(self) -> str:
        return self._fingerprint

    def __repr__(self) -> str:
        return f"PiiSanitizer(key_fingerprint={self._fingerprint!r})"

    def token(self, domain: str, canonical_value: str) -> str:
        """Return a domain-separated token for an already canonical value."""

        if not isinstance(domain, str) or not _DOMAIN_RE.match(domain):
            raise ValueError("token domain must contain only lowercase letters, digits, and underscores")
        if not isinstance(canonical_value, str) or not canonical_value:
            raise ValueError("token value must be non-empty text")
        message = (
            b"keystone:pii:v1:token\x00"
            + self._salt
            + b"\x00"
            + domain.encode("ascii")
            + b"\x00"
            + canonical_value.encode("utf-8")
        )
        digest = hmac.new(self._key, message, hashlib.sha256).hexdigest()
        return f"v1:{domain}:{digest}"

    def sanitize_patient(self, patient: Mapping[str, Any]) -> "SubjectTokens":
        canonical = _normalize_patient(patient)
        return SubjectTokens(
            key_fingerprint=self.key_fingerprint,
            join_key=self.token("join_key", _join_seed(canonical)),
            name_token=(
                self.token("patient_name", _norm_name(canonical["name"]))
                if canonical["name"]
                else None
            ),
            dob_token=(
                self.token("patient_dob", canonical["dob"].isoformat())
                if canonical["dob"]
                else None
            ),
            ssn_token=self.token("ssn", canonical["ssn"]) if canonical["ssn"] else None,
            mrn_token=self.token("mrn", canonical["mrn"]) if canonical["mrn"] else None,
            member_id_token=(
                self.token("member_id", canonical["member_id"])
                if canonical["member_id"]
                else None
            ),
            address_token=(
                self.token("patient_address", _norm_text(canonical["street"]))
                if canonical["street"]
                else None
            ),
            city_token=(
                self.token("patient_city", _norm_text(canonical["city"]))
                if canonical["city"]
                else None
            ),
            state_token=(
                self.token("patient_state", canonical["state"])
                if canonical["state"]
                else None
            ),
            postal_code_token=(
                self.token("patient_postal_code", canonical["postal_code"])
                if canonical["postal_code"]
                else None
            ),
            phone_token=(
                self.token("patient_phone", canonical["phone"])
                if canonical["phone"]
                else None
            ),
            email_token=(
                self.token("patient_email", canonical["email"])
                if canonical["email"]
                else None
            ),
        )


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SubjectTokens:
    key_fingerprint: str
    join_key: str
    name_token: str | None = None
    dob_token: str | None = None
    ssn_token: str | None = None
    mrn_token: str | None = None
    member_id_token: str | None = None
    address_token: str | None = None
    city_token: str | None = None
    state_token: str | None = None
    postal_code_token: str | None = None
    phone_token: str | None = None
    email_token: str | None = None

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "SubjectTokens":
        value = _expect_mapping(value, "subject")
        _reject_unknown(value, _SUBJECT_FIELDS, "subject")
        fingerprint = _require(value, "key_fingerprint", "subject")
        if not isinstance(fingerprint, str) or not _KEY_FINGERPRINT_RE.match(fingerprint):
            raise ClaimSchemaError("subject.key_fingerprint", "invalid key fingerprint")
        join_key = _parse_token(
            _require(value, "join_key", "subject"), "subject.join_key", domain="join_key"
        )
        if join_key is None:
            raise ClaimSchemaError("subject.join_key", "required")
        domains = {
            "name_token": "patient_name",
            "dob_token": "patient_dob",
            "ssn_token": "ssn",
            "mrn_token": "mrn",
            "member_id_token": "member_id",
            "address_token": "patient_address",
            "city_token": "patient_city",
            "state_token": "patient_state",
            "postal_code_token": "patient_postal_code",
            "phone_token": "patient_phone",
            "email_token": "patient_email",
        }
        parsed = {
            key: _parse_token(value.get(key), f"subject.{key}", domain=domain)
            for key, domain in domains.items()
        }
        if not any(parsed[key] for key in ("name_token", "ssn_token", "mrn_token", "member_id_token")):
            raise ClaimSchemaError(
                "subject", "at least one identifier token is required"
            )
        return cls(key_fingerprint=fingerprint, join_key=join_key, **parsed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key_fingerprint": self.key_fingerprint,
            "join_key": self.join_key,
            "name_token": self.name_token,
            "dob_token": self.dob_token,
            "ssn_token": self.ssn_token,
            "mrn_token": self.mrn_token,
            "member_id_token": self.member_id_token,
            "address_token": self.address_token,
            "city_token": self.city_token,
            "state_token": self.state_token,
            "postal_code_token": self.postal_code_token,
            "phone_token": self.phone_token,
            "email_token": self.email_token,
        }


@dataclass(frozen=True, slots=True)
class ClaimLine:
    cpt_code: str
    charge: Decimal
    description: str | None = None
    modifiers: tuple[str, ...] = ()
    units: Decimal = Decimal("1.00")
    allowed: Decimal | None = None
    qpa: Decimal | None = None
    patient_responsibility: Decimal | None = None
    in_network_cost_sharing: Decimal | None = None
    rvu_work: Decimal | None = None
    rvu_pe: Decimal | None = None
    rvu_mp: Decimal | None = None
    gpci_work: Decimal | None = None
    gpci_pe: Decimal | None = None
    gpci_mp: Decimal | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "cpt_code": self.cpt_code,
            "description": self.description,
            "modifiers": list(self.modifiers),
            "units": _decimal_text(self.units),
            "charge": _decimal_text(self.charge),
            "allowed": _optional_decimal_text(self.allowed),
            "qpa": _optional_decimal_text(self.qpa),
            "patient_responsibility": _optional_decimal_text(self.patient_responsibility),
            "in_network_cost_sharing": _optional_decimal_text(self.in_network_cost_sharing),
            "rvu_work": _optional_decimal_text(self.rvu_work),
            "rvu_pe": _optional_decimal_text(self.rvu_pe),
            "rvu_mp": _optional_decimal_text(self.rvu_mp),
            "gpci_work": _optional_decimal_text(self.gpci_work),
            "gpci_pe": _optional_decimal_text(self.gpci_pe),
            "gpci_mp": _optional_decimal_text(self.gpci_mp),
        }


@dataclass(frozen=True, slots=True)
class BillingSummary:
    total_charge: Decimal
    allowed_amount: Decimal | None = None
    insurance_paid: Decimal | None = None
    patient_responsibility: Decimal | None = None
    in_network_cost_sharing: Decimal | None = None
    balance_billed: Decimal | None = None
    qpa: Decimal | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_charge": _decimal_text(self.total_charge),
            "allowed_amount": _optional_decimal_text(self.allowed_amount),
            "insurance_paid": _optional_decimal_text(self.insurance_paid),
            "patient_responsibility": _optional_decimal_text(self.patient_responsibility),
            "in_network_cost_sharing": _optional_decimal_text(self.in_network_cost_sharing),
            "balance_billed": _optional_decimal_text(self.balance_billed),
            "qpa": _optional_decimal_text(self.qpa),
        }


@dataclass(frozen=True, slots=True)
class CollectionProfile:
    collector_type: CollectorType = CollectorType.NONE
    first_contact_at: datetime | None = None
    last_activity_date: date | None = None
    validation_notice_sent_at: datetime | None = None
    validation_notice_compliant: bool | None = None
    cease_request_date: date | None = None
    contacts_last_7_days: int | None = None
    contact_timestamps: tuple[datetime, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "collector_type": self.collector_type.value,
            "first_contact_at": _optional_datetime_text(self.first_contact_at),
            "last_activity_date": _optional_date_text(self.last_activity_date),
            "validation_notice_sent_at": _optional_datetime_text(self.validation_notice_sent_at),
            "validation_notice_compliant": self.validation_notice_compliant,
            "cease_request_date": _optional_date_text(self.cease_request_date),
            "contacts_last_7_days": self.contacts_last_7_days,
            "contact_timestamps": [
                _datetime_text(item) for item in self.contact_timestamps
            ],
        }


@dataclass(frozen=True, slots=True)
class TollingEvent:
    date: date
    days: int
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date.isoformat(),
            "days": self.days,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class RevivalEvent:
    date: date
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"date": self.date.isoformat(), "reason": self.reason}


@dataclass(frozen=True, slots=True)
class SolProfile:
    contract_date: date | None = None
    breach_date: date | None = None
    accrual_date: date | None = None
    tolling_events: tuple[TollingEvent, ...] = ()
    revival_events: tuple[RevivalEvent, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_date": _optional_date_text(self.contract_date),
            "breach_date": _optional_date_text(self.breach_date),
            "accrual_date": _optional_date_text(self.accrual_date),
            "tolling_events": [item.to_dict() for item in self.tolling_events],
            "revival_events": [item.to_dict() for item in self.revival_events],
        }


@dataclass(frozen=True, slots=True)
class FinancialAssistanceProfile:
    nonprofit_hospital: bool = False
    fap_available: bool | None = None
    fap_screening_date: date | None = None
    fap_application_date: date | None = None
    fap_determination_date: date | None = None
    eca_notice_date: date | None = None
    eca_start_date: date | None = None
    eca_type: EcaType | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "nonprofit_hospital": self.nonprofit_hospital,
            "fap_available": self.fap_available,
            "fap_screening_date": _optional_date_text(self.fap_screening_date),
            "fap_application_date": _optional_date_text(self.fap_application_date),
            "fap_determination_date": _optional_date_text(self.fap_determination_date),
            "eca_notice_date": _optional_date_text(self.eca_notice_date),
            "eca_start_date": _optional_date_text(self.eca_start_date),
            "eca_type": self.eca_type.value if self.eca_type else None,
        }


@dataclass(frozen=True, slots=True)
class PricingContext:
    benchmark_vintage: str | None = None
    conversion_factor: Decimal | None = None
    locality_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "benchmark_vintage": self.benchmark_vintage,
            "conversion_factor": _optional_decimal_text(self.conversion_factor),
            "locality_id": self.locality_id,
        }


@dataclass(frozen=True, slots=True)
class ClaimRecord:
    """A validated claim whose patient identifiers are already tokenized."""

    claim_id: str
    claim_type: ClaimType
    subject: SubjectTokens
    service_date: date
    billing: BillingSummary
    schema_version: str = SCHEMA_VERSION
    source_claim_number_token: str | None = None
    statement_date: date | None = None
    first_billing_date: date | None = None
    first_post_discharge_bill_date: date | None = None
    payer_name: str | None = None
    plan_name: str | None = None
    plan_type: PlanType = PlanType.UNKNOWN
    provider_name: str | None = None
    provider_npi: str | None = None
    facility_name: str | None = None
    facility_npi: str | None = None
    facility_network: NetworkStatus = NetworkStatus.UNKNOWN
    provider_network: NetworkStatus = NetworkStatus.UNKNOWN
    emergency: bool = False
    self_pay: bool = False
    lines: tuple[ClaimLine, ...] = ()
    collection: CollectionProfile = field(default_factory=CollectionProfile)
    sol: SolProfile = field(default_factory=SolProfile)
    financial_assistance: FinancialAssistanceProfile = field(
        default_factory=FinancialAssistanceProfile
    )
    pricing: PricingContext = field(default_factory=PricingContext)

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Any],
        sanitizer: PiiSanitizer | None = None,
    ) -> "ClaimRecord":
        data = _expect_mapping(data, "$")
        kwargs = _parse_non_pii(data)

        has_patient = data.get("patient") is not None
        has_subject = data.get("subject") is not None
        if has_patient == has_subject:
            raise ClaimSchemaError(
                "$", "provide exactly one of 'patient' (raw) or 'subject' (tokenized)"
            )
        if has_subject:
            kwargs["subject"] = SubjectTokens.from_dict(data["subject"])
        else:
            if sanitizer is None:
                raise SanitizerConfigError(
                    "raw patient data requires a PII sanitizer; set the key and salt or use tokenized input"
                )
            kwargs["subject"] = sanitizer.sanitize_patient(data["patient"])

        kwargs["source_claim_number_token"] = _source_claim_number(
            data, sanitizer, require_sanitizer=True
        )
        return cls(**kwargs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "claim_id": self.claim_id,
            "claim_type": self.claim_type.value,
            "subject": self.subject.to_dict(),
            "source_claim_number_token": self.source_claim_number_token,
            "service_date": self.service_date.isoformat(),
            "statement_date": _optional_date_text(self.statement_date),
            "first_billing_date": _optional_date_text(self.first_billing_date),
            "first_post_discharge_bill_date": _optional_date_text(
                self.first_post_discharge_bill_date
            ),
            "payer_name": self.payer_name,
            "plan_name": self.plan_name,
            "plan_type": self.plan_type.value,
            "provider_name": self.provider_name,
            "provider_npi": self.provider_npi,
            "facility_name": self.facility_name,
            "facility_npi": self.facility_npi,
            "facility_network": self.facility_network.value,
            "provider_network": self.provider_network.value,
            "emergency": self.emergency,
            "self_pay": self.self_pay,
            "billing": self.billing.to_dict(),
            "lines": [line.to_dict() for line in self.lines],
            "collection": self.collection.to_dict(),
            "sol": self.sol.to_dict(),
            "financial_assistance": self.financial_assistance.to_dict(),
            "pricing": self.pricing.to_dict(),
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        text = json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)
        return text + ("\n" if indent is not None else "")


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _parse_non_pii(data: Mapping[str, Any]) -> dict[str, Any]:
    _reject_unknown(data, _ROOT_FIELDS, "$")

    schema_version = data.get("schema_version", SCHEMA_VERSION)
    if schema_version != SCHEMA_VERSION:
        raise ClaimSchemaError("schema_version", f"must be {SCHEMA_VERSION!r}")

    claim_id = _clean_text(
        _require(data, "claim_id", "$"), "claim_id", max_length=64
    )
    if not _CLAIM_ID_RE.match(claim_id):
        raise ClaimSchemaError(
            "claim_id", "must be an internal non-PII identifier (letters, digits, . _ : -)"
        )
    if re.fullmatch(r"\d{3}-?\d{2}-?\d{4}", claim_id):
        raise ClaimSchemaError("claim_id", "must not contain an SSN-like identifier")

    claim_type = ClaimType.parse(_require(data, "claim_type", "$"), "claim_type")

    service_date = _required_date(_require(data, "service_date", "$"), "service_date")

    billing = _parse_billing(_require(data, "billing", "$"))

    def npi(key: str) -> str | None:
        raw = _optional_text(data, key, "$", max_length=10)
        if raw is not None and not _NPI_RE.match(raw):
            raise ClaimSchemaError(key, "must be a 10-digit NPI")
        return raw

    return {
        "schema_version": schema_version,
        "claim_id": claim_id,
        "claim_type": claim_type,
        "service_date": service_date,
        "statement_date": _parse_date(data.get("statement_date"), "statement_date"),
        "first_billing_date": _parse_date(data.get("first_billing_date"), "first_billing_date"),
        "first_post_discharge_bill_date": _parse_date(
            data.get("first_post_discharge_bill_date"), "first_post_discharge_bill_date"
        ),
        "payer_name": _optional_text(data, "payer_name", "$"),
        "plan_name": _optional_text(data, "plan_name", "$"),
        "plan_type": _parse_enum(PlanType, data.get("plan_type"), "plan_type")
        or PlanType.UNKNOWN,
        "provider_name": _optional_text(data, "provider_name", "$"),
        "provider_npi": npi("provider_npi"),
        "facility_name": _optional_text(data, "facility_name", "$"),
        "facility_npi": npi("facility_npi"),
        "facility_network": _parse_enum(
            NetworkStatus, data.get("facility_network"), "facility_network"
        )
        or NetworkStatus.UNKNOWN,
        "provider_network": _parse_enum(
            NetworkStatus, data.get("provider_network"), "provider_network"
        )
        or NetworkStatus.UNKNOWN,
        "emergency": _parse_bool(data.get("emergency"), "emergency"),
        "self_pay": _parse_bool(data.get("self_pay"), "self_pay"),
        "billing": billing,
        "lines": _parse_lines(data.get("lines")),
        "collection": _parse_collection(data.get("collection")),
        "sol": _parse_sol(data.get("sol")),
        "financial_assistance": _parse_financial_assistance(
            data.get("financial_assistance")
        ),
        "pricing": _parse_pricing(data.get("pricing")),
    }


def _source_claim_number(
    data: Mapping[str, Any],
    sanitizer: PiiSanitizer | None,
    *,
    require_sanitizer: bool,
) -> str | None:
    raw = data.get("source_claim_number")
    token = data.get("source_claim_number_token")
    if raw is not None and token is not None:
        raise ClaimSchemaError(
            "$", "provide either source_claim_number or source_claim_number_token, not both"
        )
    if token is not None:
        return _parse_token(token, "source_claim_number_token", domain="claim_number")
    if raw is None:
        return None
    raw = _clean_text(raw, "source_claim_number", max_length=100)
    try:
        canonical = _norm_identifier(raw)
    except ValueError:
        raise ClaimSchemaError(
            "source_claim_number", "must contain at least one letter or digit"
        ) from None
    if sanitizer is None:
        if require_sanitizer:
            raise SanitizerConfigError(
                "source_claim_number requires a PII sanitizer; set the key and salt"
            )
        return None
    return sanitizer.token("claim_number", canonical)


def _parse_billing(value: Any) -> BillingSummary:
    value = _expect_mapping(value, "billing")
    allowed = frozenset(
        {
            "total_charge",
            "allowed_amount",
            "insurance_paid",
            "patient_responsibility",
            "in_network_cost_sharing",
            "balance_billed",
            "qpa",
        }
    )
    _reject_unknown(value, allowed, "billing")

    def money(key: str) -> Decimal | None:
        return _parse_decimal(value.get(key), f"billing.{key}", _MONEY, places=2)

    total_charge = _required_decimal(
        value.get("total_charge"), "billing.total_charge", _MONEY, places=2
    )
    return BillingSummary(
        total_charge=total_charge,
        allowed_amount=money("allowed_amount"),
        insurance_paid=money("insurance_paid"),
        patient_responsibility=money("patient_responsibility"),
        in_network_cost_sharing=money("in_network_cost_sharing"),
        balance_billed=money("balance_billed"),
        qpa=money("qpa"),
    )


def _parse_lines(value: Any) -> tuple[ClaimLine, ...]:
    return tuple(
        _parse_line(item, f"lines[{index}]")
        for index, item in enumerate(_parse_sequence(value, "lines"))
    )


def _parse_line(value: Any, path: str) -> ClaimLine:
    value = _expect_mapping(value, path)
    allowed = frozenset(
        {
            "cpt_code",
            "description",
            "modifiers",
            "units",
            "charge",
            "allowed",
            "qpa",
            "patient_responsibility",
            "in_network_cost_sharing",
            "rvu_work",
            "rvu_pe",
            "rvu_mp",
            "gpci_work",
            "gpci_pe",
            "gpci_mp",
        }
    )
    _reject_unknown(value, allowed, path)

    cpt_code = _clean_text(_require(value, "cpt_code", path), f"{path}.cpt_code", max_length=5)
    if not _CPT_RE.match(cpt_code):
        raise ClaimSchemaError(f"{path}.cpt_code", "must be a 5-character CPT/HCPCS code")

    modifiers: list[str] = []
    for index, item in enumerate(_parse_sequence(value.get("modifiers"), f"{path}.modifiers")):
        modifier = _clean_text(item, f"{path}.modifiers[{index}]", max_length=2)
        if not _MODIFIER_RE.match(modifier):
            raise ClaimSchemaError(
                f"{path}.modifiers[{index}]", "must be a 2-character modifier"
            )
        modifiers.append(modifier)

    def money(key: str, *, required: bool = False) -> Decimal | None:
        raw = value.get(key)
        if required and raw is None:
            raise ClaimSchemaError(f"{path}.{key}", "required")
        return _parse_decimal(raw, f"{path}.{key}", _MONEY, places=2)

    def rate(key: str) -> Decimal | None:
        return _parse_decimal(value.get(key), f"{path}.{key}", _RATE, places=4)

    charge = _required_decimal(value.get("charge"), f"{path}.charge", _MONEY, places=2)
    units = _parse_decimal(value.get("units"), f"{path}.units", _UNITS, places=2)
    return ClaimLine(
        cpt_code=cpt_code,
        charge=charge,
        description=_optional_text(value, "description", path, max_length=300),
        modifiers=tuple(modifiers),
        units=units if units is not None else Decimal("1.00"),
        allowed=money("allowed"),
        qpa=money("qpa"),
        patient_responsibility=money("patient_responsibility"),
        in_network_cost_sharing=money("in_network_cost_sharing"),
        rvu_work=rate("rvu_work"),
        rvu_pe=rate("rvu_pe"),
        rvu_mp=rate("rvu_mp"),
        gpci_work=rate("gpci_work"),
        gpci_pe=rate("gpci_pe"),
        gpci_mp=rate("gpci_mp"),
    )


def _parse_collection(value: Any) -> CollectionProfile:
    if value is None:
        return CollectionProfile()
    value = _expect_mapping(value, "collection")
    allowed = frozenset(
        {
            "collector_type",
            "first_contact_at",
            "last_activity_date",
            "validation_notice_sent_at",
            "validation_notice_compliant",
            "cease_request_date",
            "contacts_last_7_days",
            "contact_timestamps",
        }
    )
    _reject_unknown(value, allowed, "collection")

    timestamps = tuple(
        _parse_datetime(item, f"collection.contact_timestamps[{index}]")
        for index, item in enumerate(
            _parse_sequence(value.get("contact_timestamps"), "collection.contact_timestamps")
        )
    )
    if any(item is None for item in timestamps):
        raise ClaimSchemaError("collection.contact_timestamps", "must not contain null")
    compliant = value.get("validation_notice_compliant")
    if compliant is not None and not isinstance(compliant, bool):
        raise ClaimSchemaError(
            "collection.validation_notice_compliant", "expected a boolean"
        )

    return CollectionProfile(
        collector_type=_parse_enum(
            CollectorType, value.get("collector_type"), "collection.collector_type"
        )
        or CollectorType.NONE,
        first_contact_at=_parse_datetime(
            value.get("first_contact_at"), "collection.first_contact_at"
        ),
        last_activity_date=_parse_date(
            value.get("last_activity_date"), "collection.last_activity_date"
        ),
        validation_notice_sent_at=_parse_datetime(
            value.get("validation_notice_sent_at"),
            "collection.validation_notice_sent_at",
        ),
        validation_notice_compliant=compliant,
        cease_request_date=_parse_date(
            value.get("cease_request_date"), "collection.cease_request_date"
        ),
        contacts_last_7_days=_parse_int(
            value.get("contacts_last_7_days"), "collection.contacts_last_7_days"
        ),
        contact_timestamps=timestamps,  # type: ignore[arg-type]
    )


def _parse_sol(value: Any) -> SolProfile:
    if value is None:
        return SolProfile()
    value = _expect_mapping(value, "sol")
    allowed = frozenset(
        {"contract_date", "breach_date", "accrual_date", "tolling_events", "revival_events"}
    )
    _reject_unknown(value, allowed, "sol")

    tolling: list[TollingEvent] = []
    for index, item in enumerate(_parse_sequence(value.get("tolling_events"), "sol.tolling_events")):
        path = f"sol.tolling_events[{index}]"
        item = _expect_mapping(item, path)
        _reject_unknown(item, frozenset({"date", "days", "reason"}), path)
        event_date = _required_date(_require(item, "date", path), f"{path}.date")
        days = _required_int(_require(item, "days", path), f"{path}.days")
        tolling.append(
            TollingEvent(
                date=event_date,
                days=days,
                reason=_optional_text(item, "reason", path, max_length=200),
            )
        )

    revival: list[RevivalEvent] = []
    for index, item in enumerate(
        _parse_sequence(value.get("revival_events"), "sol.revival_events")
    ):
        path = f"sol.revival_events[{index}]"
        item = _expect_mapping(item, path)
        _reject_unknown(item, frozenset({"date", "reason"}), path)
        event_date = _required_date(_require(item, "date", path), f"{path}.date")
        revival.append(
            RevivalEvent(
                date=event_date,
                reason=_optional_text(item, "reason", path, max_length=200),
            )
        )

    return SolProfile(
        contract_date=_parse_date(value.get("contract_date"), "sol.contract_date"),
        breach_date=_parse_date(value.get("breach_date"), "sol.breach_date"),
        accrual_date=_parse_date(value.get("accrual_date"), "sol.accrual_date"),
        tolling_events=tuple(tolling),
        revival_events=tuple(revival),
    )


def _parse_financial_assistance(value: Any) -> FinancialAssistanceProfile:
    if value is None:
        return FinancialAssistanceProfile()
    value = _expect_mapping(value, "financial_assistance")
    allowed = frozenset(
        {
            "nonprofit_hospital",
            "fap_available",
            "fap_screening_date",
            "fap_application_date",
            "fap_determination_date",
            "eca_notice_date",
            "eca_start_date",
            "eca_type",
        }
    )
    _reject_unknown(value, allowed, "financial_assistance")

    fap_available = value.get("fap_available")
    if fap_available is not None and not isinstance(fap_available, bool):
        raise ClaimSchemaError("financial_assistance.fap_available", "expected a boolean")

    fap_application = _parse_date(
        value.get("fap_application_date"), "financial_assistance.fap_application_date"
    )
    fap_determination = _parse_date(
        value.get("fap_determination_date"), "financial_assistance.fap_determination_date"
    )
    if (
        fap_application is not None
        and fap_determination is not None
        and fap_determination < fap_application
    ):
        raise ClaimSchemaError(
            "financial_assistance.fap_determination_date",
            "must not precede fap_application_date",
        )

    return FinancialAssistanceProfile(
        nonprofit_hospital=_parse_bool(
            value.get("nonprofit_hospital"),
            "financial_assistance.nonprofit_hospital",
        ),
        fap_available=fap_available,
        fap_screening_date=_parse_date(
            value.get("fap_screening_date"), "financial_assistance.fap_screening_date"
        ),
        fap_application_date=fap_application,
        fap_determination_date=fap_determination,
        eca_notice_date=_parse_date(
            value.get("eca_notice_date"), "financial_assistance.eca_notice_date"
        ),
        eca_start_date=_parse_date(
            value.get("eca_start_date"), "financial_assistance.eca_start_date"
        ),
        eca_type=_parse_enum(
            EcaType, value.get("eca_type"), "financial_assistance.eca_type"
        ),
    )


def _parse_pricing(value: Any) -> PricingContext:
    if value is None:
        return PricingContext()
    value = _expect_mapping(value, "pricing")
    _reject_unknown(
        value, frozenset({"benchmark_vintage", "conversion_factor", "locality_id"}), "pricing"
    )
    return PricingContext(
        benchmark_vintage=_optional_text(
            value, "benchmark_vintage", "pricing", max_length=100
        ),
        conversion_factor=_parse_decimal(
            value.get("conversion_factor"),
            "pricing.conversion_factor",
            _RATE,
            places=4,
        ),
        locality_id=_optional_text(value, "locality_id", "pricing", max_length=20),
    )


def validate_claim_data(data: Mapping[str, Any]) -> tuple[str, ClaimType]:
    """Validate a raw or tokenized claim without retaining raw PII.

    Returns ``(claim_id, claim_type)``.  This is intended for preflight checks
    where no HMAC key is available; use :meth:`ClaimRecord.from_dict` to build
    a tokenized record.
    """

    data = _expect_mapping(data, "$")
    parsed = _parse_non_pii(data)

    has_patient = data.get("patient") is not None
    has_subject = data.get("subject") is not None
    if has_patient == has_subject:
        raise ClaimSchemaError(
            "$", "provide exactly one of 'patient' (raw) or 'subject' (tokenized)"
        )
    if has_patient:
        _normalize_patient(data["patient"])
    else:
        SubjectTokens.from_dict(data["subject"])

    _source_claim_number(data, None, require_sanitizer=False)
    return parsed["claim_id"], parsed["claim_type"]


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _decimal_text(value: Decimal) -> str:
    return format(value, "f")


def _optional_decimal_text(value: Decimal | None) -> str | None:
    return _decimal_text(value) if value is not None else None


def _optional_date_text(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _datetime_text(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _optional_datetime_text(value: datetime | None) -> str | None:
    return _datetime_text(value) if value is not None else None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _load_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError:
        raise ClaimSchemaError("$", "could not read the input file") from None
    except json.JSONDecodeError:
        raise ClaimSchemaError("$", "input is not valid JSON") from None


def _sanitizer_from_args(args: argparse.Namespace) -> PiiSanitizer | None:
    key = os.environ.get(args.key_env)
    salt = os.environ.get(args.salt_env)
    if not key and not salt:
        return None
    if not key or not salt:
        raise SanitizerConfigError(
            f"both {args.key_env} and {args.salt_env} must be set"
        )
    return PiiSanitizer(key, salt)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.schema",
        description="Validate and pseudonymize Keystone Health claim intake records.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    for name, help_text in (
        ("validate", "validate a claim without writing PII"),
        ("sanitize", "emit a tokenized claim as JSON"),
    ):
        command = subparsers.add_parser(name, help=help_text)
        command.add_argument("--input", required=True, type=Path, help="claim JSON file")
        command.add_argument(
            "--key-env",
            default="KEYSTONE_PII_HMAC_KEY",
            help="environment variable holding the HMAC key",
        )
        command.add_argument(
            "--salt-env",
            default="KEYSTONE_PII_HMAC_SALT",
            help="environment variable holding the HMAC salt",
        )
        if name == "sanitize":
            command.add_argument("--output", type=Path, help="write JSON here instead of stdout")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        payload = _load_json(args.input)
        sanitizer = _sanitizer_from_args(args)

        if args.command == "validate":
            _, claim_type = validate_claim_data(payload)
            print(f"OK claim_type={claim_type.value}")
            return 0

        claim = ClaimRecord.from_dict(payload, sanitizer)
        text = claim.to_json()
        if args.output is not None:
            args.output.write_text(text, encoding="utf-8")
            print(f"OK sanitized claim_type={claim.claim_type.value}")
        else:
            sys.stdout.write(text)
        return 0
    except (ClaimSchemaError, SanitizerConfigError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
