from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Callable, Optional, Type

from src.sol_rule import BaseAuditRule, StatuteOfLimitationsRule

_MISSING = object()


class ConfigValidationError(ValueError):
    """Raised when YAML/JSON plugin configuration violates schema or range invariants."""


class Registry[Key, Value]:
    """Generic hash-map registry with sentinel lookup and optional overwrite."""

    def __init__(self) -> None:
        self._store: dict[Key, Value] = {}

    def register(self, key: Key, value: Value, overwrite: bool = False) -> None:
        if key in self._store and not overwrite:
            raise ValueError(f"Key '{key}' is already registered in registry.")
        self._store[key] = value

    def get(self, key: Key) -> Value:
        value = self._store.get(key, _MISSING)
        if value is _MISSING:
            raise KeyError(f"Key '{key}' not found in registry.")
        return value

    def unregister(self, key: Key) -> None:
        if key not in self._store:
            raise KeyError(f"Key '{key}' not found in registry.")
        del self._store[key]

    def __contains__(self, key: Key) -> bool:
        return key in self._store

    def values(self) -> list[Value]:
        return list(self._store.values())

    def keys(self) -> list[Key]:
        return list(self._store.keys())


@dataclass
class ExtendedSolRule(StatuteOfLimitationsRule):
    """SOL rule extended with optional moratorium and variance-band parameters."""

    moratorium_days: int = 120
    pass_band_max: float = 15.0
    audit_band_max: float = 40.0

    def validate_invariants(self, config_key: str, source_label: str) -> None:
        if isinstance(self.sol_years, bool) or not isinstance(self.sol_years, int):
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): sol_years must be an int, got {type(self.sol_years).__name__}"
            )
        if isinstance(self.moratorium_days, bool) or not isinstance(self.moratorium_days, int):
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): moratorium_days must be an int, got {type(self.moratorium_days).__name__}"
            )
        if isinstance(self.pass_band_max, bool) or not isinstance(self.pass_band_max, (int, float)):
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): pass_band_max must be a number, got {type(self.pass_band_max).__name__}"
            )
        if isinstance(self.audit_band_max, bool) or not isinstance(self.audit_band_max, (int, float)):
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): audit_band_max must be a number, got {type(self.audit_band_max).__name__}"
            )
        if self.sol_years < 1:
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): sol_years must be >= 1, got {self.sol_years}"
            )
        if self.moratorium_days < 0:
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): moratorium_days must be >= 0, got {self.moratorium_days}"
            )
        if self.pass_band_max < 0.0:
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): pass_band_max must be >= 0.0, got {self.pass_band_max}"
            )
        if self.audit_band_max < self.pass_band_max:
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): audit_band_max ({self.audit_band_max}) "
                f"must be >= pass_band_max ({self.pass_band_max})"
            )


RULE_CLASS_MAP: dict[str, Type[BaseAuditRule]] = {
    "pa_sol_check": ExtendedSolRule,
}

ALLOWED_TOP_LEVEL_KEYS = {"version", "audit_engine", "rules"}


def _parse_config_text(raw_text: str, source_label: str) -> dict[str, Any]:
    """Parses YAML if PyYAML is installed, or JSON/YAML-subset dicts with clear errors."""
    try:
        import yaml  # type: ignore[import-not-found]

        loaded = yaml.safe_load(raw_text)
    except ImportError:
        try:
            loaded = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise ConfigValidationError(
                f"[{source_label}] PyYAML unavailable and payload is not valid JSON: {exc}"
            ) from exc
    except Exception as exc:
        raise ConfigValidationError(f"[{source_label}] failed to parse config: {exc}") from exc

    if not isinstance(loaded, dict):
        raise ConfigValidationError(f"[{source_label}] top-level config must be a mapping")
    return loaded


class YAMLPluginLoader:
    """Loads rule configuration into a validated Registry with explicit error context."""

    @classmethod
    def load_from_file(
        cls,
        config_path: str | Path,
        rule_class_map: Optional[dict[str, Type[BaseAuditRule]]] = None,
        on_register: Optional[Callable[[str, BaseAuditRule], None]] = None,
    ) -> Registry[str, BaseAuditRule]:
        path = Path(config_path).expanduser()
        if not path.exists():
            raise ConfigValidationError(f"[{path}] config file does not exist")
        raw_text = path.read_text(encoding="utf-8")
        data = _parse_config_text(raw_text, str(path))
        return cls.load_from_dict(data, rule_class_map=rule_class_map, source_label=str(path), on_register=on_register)

    @classmethod
    def load_from_dict(
        cls,
        config_data: dict[str, Any],
        rule_class_map: Optional[dict[str, Type[BaseAuditRule]]] = None,
        source_label: str = "<dict>",
        on_register: Optional[Callable[[str, BaseAuditRule], None]] = None,
    ) -> Registry[str, BaseAuditRule]:
        if not isinstance(config_data, dict):
            raise ConfigValidationError(f"[{source_label}] config_data must be a dict")

        unknown_top = sorted(set(config_data.keys()) - ALLOWED_TOP_LEVEL_KEYS)
        if unknown_top:
            raise ConfigValidationError(f"[{source_label}] unknown top-level config keys {unknown_top}")

        rules_section = config_data.get("rules")
        if not isinstance(rules_section, dict):
            raise ConfigValidationError(f"[{source_label}] 'rules' section must be a mapping")

        class_map = rule_class_map if rule_class_map is not None else RULE_CLASS_MAP
        registry = Registry[str, BaseAuditRule]()

        for config_key, params in rules_section.items():
            if config_key not in class_map:
                raise ConfigValidationError(
                    f"[{source_label}] unknown rule key '{config_key}' (allowed: {sorted(class_map.keys())})"
                )
            if not isinstance(params, dict):
                raise ConfigValidationError(
                    f"[{source_label}] rule '{config_key}' config must be a mapping"
                )

            rule_cls = class_map[config_key]
            allowed_params = {f.name for f in fields(rule_cls)}
            unknown_params = sorted(set(params.keys()) - allowed_params)
            if unknown_params:
                raise ConfigValidationError(
                    f"[{source_label}] rule '{config_key}': unknown parameter keys {unknown_params}"
                )

            instance = rule_cls()
            try:
                instance.configure(params)
            except Exception as exc:
                raise ConfigValidationError(
                    f"[{source_label}] rule '{config_key}' failed configure(): {exc}"
                ) from exc

            if isinstance(instance, ExtendedSolRule):
                instance.validate_invariants(config_key=config_key, source_label=source_label)

            try:
                registry.register(instance.rule_id, instance)
            except ValueError as exc:
                raise ConfigValidationError(
                    f"[{source_label}] rule '{config_key}' duplicate rule_id '{instance.rule_id}': {exc}"
                ) from exc

            if on_register is not None:
                on_register(config_key, instance)

        return registry
