from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path
from typing import Any, Callable, Dict, Generic, Optional, Type, TypeVar

from src.engine import ConfigValidationError, reject_yaml_secret_key
from src.rules_ns501r import CharityCare501rRule, NoSurprisesActRule
from src.sol_rule import BaseAuditRule, ExtendedSolRule

K = TypeVar("K")
V = TypeVar("V")
_MISSING = object()


class Registry(Generic[K, V]):
    """Generic hash-map registry with sentinel lookup and optional overwrite."""

    def __init__(self) -> None:
        self._store: dict[K, V] = {}

    def register(self, key: K, value: V, overwrite: bool = False) -> None:
        if key in self._store and not overwrite:
            raise ValueError(f"Key '{key}' is already registered in registry.")
        self._store[key] = value

    def get(self, key: K) -> V:
        value = self._store.get(key, _MISSING)
        if value is _MISSING:
            raise KeyError(f"Key '{key}' not found in registry.")
        return value

    def unregister(self, key: K) -> None:
        if key not in self._store:
            raise KeyError(f"Key '{key}' not found in registry.")
        del self._store[key]

    def __contains__(self, key: K) -> bool:
        return key in self._store

    def values(self) -> list[V]:
        return list(self._store.values())

    def keys(self) -> list[K]:
        return list(self._store.keys())


DEFAULT_RULE_CLASS_MAP: Dict[str, Type[BaseAuditRule]] = {
    "pa_sol_check": ExtendedSolRule,
    "no_surprises_act_check": NoSurprisesActRule,
    "charity_care_501r_check": CharityCare501rRule,
}

ALLOWED_TOP_LEVEL_KEYS = {"version", "audit_engine", "rules"}


def _invoke_validate_invariants(rule: Any, config_key: str, source_label: str) -> None:
    validator = getattr(rule, "validate_invariants", None)
    if not callable(validator):
        return
    try:
        validator(config_key, source_label)
    except TypeError:
        validator()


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

    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ConfigValidationError(f"[{source_label}] top-level config must be a mapping")
    return loaded


def _build_registry_from_dict(
    config_data: Dict[str, Any],
    rule_class_map: Dict[str, Type[BaseAuditRule]],
    source_label: str = "<dict>",
    on_register: Optional[Callable[[str, BaseAuditRule], None]] = None,
) -> Registry[str, BaseAuditRule]:
    if not isinstance(config_data, dict):
        raise ConfigValidationError(f"[{source_label}] config_data must be a dict")

    reject_yaml_secret_key(config_data)

    unknown_top = sorted(set(config_data.keys()) - ALLOWED_TOP_LEVEL_KEYS)
    if unknown_top:
        raise ConfigValidationError(f"[{source_label}] unknown top-level config keys {unknown_top}")

    rules_section = config_data.get("rules")
    if not isinstance(rules_section, dict):
        raise ConfigValidationError(f"[{source_label}] 'rules' section must be a mapping")

    registry: Registry[str, BaseAuditRule] = Registry()

    for config_key, params in rules_section.items():
        if config_key not in rule_class_map:
            raise ConfigValidationError(
                f"[{source_label}] unknown rule key '{config_key}' (allowed: {sorted(rule_class_map.keys())})"
            )
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' config must be a mapping"
            )

        rule_cls = rule_class_map[config_key]
        allowed_fields = {f.name for f in fields(rule_cls)} | {"enabled"}
        unknown_params = sorted(set(params.keys()) - allowed_fields)
        if unknown_params:
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}': unknown parameter keys {unknown_params}"
            )

        instance = rule_cls()
        try:
            instance.configure(params)
        except ConfigValidationError:
            raise
        except Exception as exc:
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' failed configure(): {exc}"
            ) from exc

        try:
            _invoke_validate_invariants(instance, str(config_key), source_label)
        except ConfigValidationError:
            raise
        except ValueError as exc:
            raise ConfigValidationError(str(exc)) from exc

        rule_id = getattr(instance, "rule_id", str(config_key))
        if rule_id in registry:
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' duplicate rule_id '{rule_id}'"
            )

        registry.register(rule_id, instance)
        if on_register is not None:
            on_register(rule_id, instance)

    return registry


class _ClassOrInstanceMethod:
    """Allows load_from_dict / load_from_file to work both on YAMLPluginLoader and instances."""

    def __init__(self, func: Callable[..., Any]) -> None:
        self.func = func

    def __get__(self, instance: Any, owner: Type[Any]) -> Callable[..., Any]:
        if instance is None:
            return lambda *args, **kwargs: self.func(owner, None, *args, **kwargs)
        return lambda *args, **kwargs: self.func(owner, instance, *args, **kwargs)


class YAMLPluginLoader:
    """Loads rule configuration into a validated Registry with explicit error context."""

    def __init__(self, rule_class_map: Dict[str, Type[BaseAuditRule]] | None = None) -> None:
        self.rule_class_map: Dict[str, Type[BaseAuditRule]] = (
            dict(rule_class_map) if rule_class_map is not None else dict(DEFAULT_RULE_CLASS_MAP)
        )

    @_ClassOrInstanceMethod
    def load_from_dict(
        cls,
        instance: Optional["YAMLPluginLoader"],
        config_data: Dict[str, Any],
        rule_class_map: Optional[Dict[str, Type[BaseAuditRule]]] = None,
        source_label: str = "<dict>",
        on_register: Optional[Callable[[str, BaseAuditRule], None]] = None,
    ) -> Registry[str, BaseAuditRule] | list[BaseAuditRule]:
        active_map = (
            rule_class_map
            if rule_class_map is not None
            else (instance.rule_class_map if instance is not None else DEFAULT_RULE_CLASS_MAP)
        )
        registry = _build_registry_from_dict(
            config_data=config_data,
            rule_class_map=active_map,
            source_label=source_label,
            on_register=on_register,
        )
        if instance is not None and rule_class_map is None and on_register is None:
            return registry.values()
        return registry

    @_ClassOrInstanceMethod
    def load_from_file(
        cls,
        instance: Optional["YAMLPluginLoader"],
        config_path: str | Path,
        rule_class_map: Optional[Dict[str, Type[BaseAuditRule]]] = None,
        on_register: Optional[Callable[[str, BaseAuditRule], None]] = None,
    ) -> Registry[str, BaseAuditRule]:
        path = Path(config_path).expanduser()
        if not path.exists():
            raise ConfigValidationError(f"[{path}] config file does not exist")
        raw_text = path.read_text(encoding="utf-8")
        data = _parse_config_text(raw_text, str(path))
        active_map = (
            rule_class_map
            if rule_class_map is not None
            else (instance.rule_class_map if instance is not None else DEFAULT_RULE_CLASS_MAP)
        )
        return _build_registry_from_dict(
            config_data=data,
            rule_class_map=active_map,
            source_label=str(path),
            on_register=on_register,
        )

    def load_from_yaml_path(self, path: str | Path) -> list[BaseAuditRule]:
        target = Path(path).expanduser()
        if not target.exists():
            raise ConfigValidationError(f"[{target}] config file does not exist")
        data = _parse_config_text(target.read_text(encoding="utf-8"), str(target))
        return _build_registry_from_dict(
            config_data=data,
            rule_class_map=self.rule_class_map,
            source_label=str(target),
        ).values()


__all__ = [
    "ConfigValidationError",
    "DEFAULT_RULE_CLASS_MAP",
    "ExtendedSolRule",
    "Registry",
    "YAMLPluginLoader",
]
