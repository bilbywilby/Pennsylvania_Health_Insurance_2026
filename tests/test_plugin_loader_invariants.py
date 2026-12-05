from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional
import pytest

from src.engine import ConfigValidationError
from src.plugin_loader import YAMLPluginLoader
from src.sol_rule import AuditFinding, BaseAuditRule


@dataclass
class _NoValidatorRule(BaseAuditRule):
    rule_id: str = "NO_VALIDATOR_RULE"
    threshold: int = 5

    def evaluate(self, record: Any) -> Optional[AuditFinding]:
        return None


def test_loader_rejects_negative_min_demand_amount() -> None:
    loader = YAMLPluginLoader()
    cfg = {
        "rules": {
            "no_surprises_act_check": {
                "enabled": True,
                "min_demand_amount": -0.01,
            }
        }
    }

    with pytest.raises(ConfigValidationError, match="min_demand_amount"):
        loader.load_from_dict(cfg, source_label="test_negative_nsa")


def test_loader_rejects_non_positive_moratorium_days() -> None:
    loader = YAMLPluginLoader()
    cfg = {
        "rules": {
            "charity_care_501r_check": {
                "enabled": True,
                "moratorium_days": -5,
            }
        }
    }

    with pytest.raises(ConfigValidationError, match="moratorium_days"):
        loader.load_from_dict(cfg, source_label="test_negative_moratorium")


def test_loader_rejects_fap_window_shorter_than_moratorium() -> None:
    loader = YAMLPluginLoader()
    cfg = {
        "rules": {
            "charity_care_501r_check": {
                "enabled": True,
                "moratorium_days": 120,
                "fap_application_window_days": 60,
            }
        }
    }

    with pytest.raises(ConfigValidationError, match="fap_application_window_days"):
        loader.load_from_dict(cfg, source_label="test_inverted_window")


def test_loader_rejects_unknown_parameter_and_inline_secret_key() -> None:
    loader = YAMLPluginLoader()

    with pytest.raises(ConfigValidationError, match="unknown parameter"):
        loader.load_from_dict(
            {
                "rules": {
                    "no_surprises_act_check": {
                        "bogus_param": 123,
                    }
                }
            },
            source_label="test_unknown_key",
        )

    with pytest.raises(ConfigValidationError, match="PA_AUDIT_HMAC_SECRET"):
        loader.load_from_dict(
            {
                "audit_engine": {"secret_key": "leaked-key"},
                "rules": {},
            },
            source_label="test_secret_in_yaml",
        )


def test_loader_handles_rule_without_validate_invariants_and_valid_overrides() -> None:
    loader = YAMLPluginLoader(rule_class_map={"custom_rule": _NoValidatorRule})
    rules = loader.load_from_dict(
        {
            "rules": {
                "custom_rule": {"enabled": True, "threshold": 10},
            }
        },
        source_label="test_custom_rule",
    )

    assert len(rules) == 1
    assert rules[0].rule_id == "NO_VALIDATOR_RULE"
    assert getattr(rules[0], "threshold") == 10
