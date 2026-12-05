from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.plugin_loader import (
    ConfigValidationError,
    ExtendedSolRule,
    Registry,
    YAMLPluginLoader,
)


def test_registry_handles_falsy_values_and_overwrite() -> None:
    reg: Registry[str, object] = Registry()
    reg.register("zero", 0)
    reg.register("empty_str", "")
    reg.register("disabled_bool", False)
    reg.register("none_val", None)

    assert reg.get("zero") == 0
    assert reg.get("empty_str") == ""
    assert reg.get("disabled_bool") is False
    assert reg.get("none_val") is None

    with pytest.raises(ValueError, match="already registered"):
        reg.register("zero", 1)

    reg.register("zero", 1, overwrite=True)
    assert reg.get("zero") == 1

    with pytest.raises(KeyError, match="not found"):
        reg.get("missing")


def test_loader_accepts_valid_config_and_preserves_disabled_rule(tmp_path: Path) -> None:
    payload = {
        "version": "1.0",
        "rules": {
            "pa_sol_check": {
                "enabled": False,
                "sol_years": 4,
                "moratorium_days": 120,
                "pass_band_max": 15.0,
                "audit_band_max": 40.0,
            }
        },
    }
    cfg_file = tmp_path / "rules.json"
    cfg_file.write_text(json.dumps(payload), encoding="utf-8")

    reg = YAMLPluginLoader.load_from_file(cfg_file)
    rule = reg.get("PA_SOL_CHECK")
    assert isinstance(rule, ExtendedSolRule)
    assert rule.enabled is False


def test_loader_rejects_unknown_keys_and_bad_bands_with_context() -> None:
    with pytest.raises(ConfigValidationError, match="unknown rule key 'pa_sol_chech'"):
        YAMLPluginLoader.load_from_dict({"rules": {"pa_sol_chech": {"enabled": True}}})

    with pytest.raises(ConfigValidationError, match="rule 'pa_sol_check': unknown parameter keys \\['sol_yeras'\\]"):
        YAMLPluginLoader.load_from_dict({"rules": {"pa_sol_check": {"sol_yeras": 4}}})

    with pytest.raises(ConfigValidationError, match="audit_band_max.*must be >= pass_band_max"):
        YAMLPluginLoader.load_from_dict(
            {
                "rules": {
                    "pa_sol_check": {
                        "pass_band_max": 45.0,
                        "audit_band_max": 15.0,
                    }
                }
            }
        )


def test_loader_reports_duplicate_rule_id_with_config_key() -> None:
    dup_map = {
        "rule_one": ExtendedSolRule,
        "rule_two": ExtendedSolRule,
    }
    with pytest.raises(ConfigValidationError, match="rule 'rule_two' duplicate rule_id 'PA_SOL_CHECK'"):
        YAMLPluginLoader.load_from_dict(
            {
                "rules": {
                    "rule_one": {"enabled": True},
                    "rule_two": {"enabled": True},
                }
            },
            rule_class_map=dup_map,
        )


@pytest.mark.parametrize(
    ("field_name", "bad_value"),
    [
        ("sol_years", "4"),
        ("sol_years", True),
        ("sol_years", False),
        ("moratorium_days", "120"),
        ("moratorium_days", True),
        ("moratorium_days", False),
        ("pass_band_max", "15.0"),
        ("pass_band_max", True),
        ("pass_band_max", False),
        ("audit_band_max", "40.0"),
        ("audit_band_max", True),
        ("audit_band_max", False),
    ],
)
def test_loader_rejects_string_and_bool_band_and_sol_types(
    field_name: str, bad_value: object
) -> None:
    payload = {
        "rules": {
            "pa_sol_check": {
                field_name: bad_value,
            }
        }
    }
    with pytest.raises(ConfigValidationError, match=field_name):
        YAMLPluginLoader.load_from_dict(payload)
