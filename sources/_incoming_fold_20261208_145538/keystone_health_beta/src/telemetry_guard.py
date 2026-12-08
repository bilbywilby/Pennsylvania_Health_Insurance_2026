"""Local-first telemetry guard for CLI, reporting, and network modules."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Callable, Mapping

_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})


def env_telemetry_disabled(env: Mapping[str, str] | None = None) -> bool:
    """Return True if KH_NO_TELEMETRY is set to a truthy value."""
    source = os.environ if env is None else env
    raw = source.get("KH_NO_TELEMETRY", "")
    return raw.strip().lower() in _TRUTHY_VALUES


@dataclass(frozen=True)
class TelemetryConfig:
    """Immutable telemetry state; defaults to disabled for privacy-first operation."""

    no_telemetry: bool = True
    source: str = "default-disabled"

    @property
    def enabled(self) -> bool:
        return not self.no_telemetry

    @classmethod
    def resolve(
        cls,
        cli_no_telemetry: bool = False,
        env: Mapping[str, str] | None = None,
    ) -> "TelemetryConfig":
        if cli_no_telemetry:
            return cls(no_telemetry=True, source="cli:--no-telemetry")
        if env_telemetry_disabled(env):
            return cls(no_telemetry=True, source="env:KH_NO_TELEMETRY")
        return cls(no_telemetry=True, source="local-only-default")


def register_telemetry_flag(parser: Any) -> Any:
    """Attach --no-telemetry to an argparse.ArgumentParser."""
    parser.add_argument(
        "--no-telemetry",
        action="store_true",
        default=True,
        dest="no_telemetry",
        help="Disable outbound telemetry and diagnostic reporting (enabled by default).",
    )
    return parser


class NetworkTelemetryDispatcher:
    """Network dispatcher that blocks all outbound telemetry when disabled."""

    def __init__(
        self,
        config: TelemetryConfig | None = None,
        sender: Callable[[str, Mapping[str, Any]], int] | None = None,
    ) -> None:
        self.config = config or TelemetryConfig.resolve()
        self._sender = sender
        self.sent_events: list[tuple[str, dict[str, Any]]] = []
        self.blocked_events: list[tuple[str, dict[str, Any]]] = []

    def send_event(self, endpoint: str, payload: Mapping[str, Any]) -> bool:
        """Attempt to send a telemetry event; returns False when blocked."""
        record = dict(payload)
        if not self.config.enabled:
            self.blocked_events.append((endpoint, record))
            return False

        if self._sender is not None:
            status = self._sender(endpoint, record)
            if status < 200 or status >= 300:
                return False

        self.sent_events.append((endpoint, record))
        return True


def build_report_metadata(
    report_title: str,
    config: TelemetryConfig | None = None,
) -> dict[str, Any]:
    """Build report header metadata without embedding device or user identifiers."""
    cfg = config or TelemetryConfig.resolve()
    return {
        "report_title": report_title,
        "telemetry_enabled": cfg.enabled,
        "telemetry_mode": "disabled" if not cfg.enabled else "enabled",
        "telemetry_source": cfg.source,
    }


def render_markdown_report(
    report_title: str,
    findings: list[str],
    config: TelemetryConfig | None = None,
) -> str:
    """Render a local audit report and record telemetry status cleanly."""
    meta = build_report_metadata(report_title, config=config)
    lines = [
        f"# {meta['report_title']}",
        "",
        f"- **Telemetry:** {meta['telemetry_mode']} ({meta['telemetry_source']})",
        f"- **Findings count:** {len(findings)}",
        "",
        "## Summary",
    ]
    if findings:
        for item in findings:
            lines.append(f"- {item}")
    else:
        lines.append("- No findings recorded.")
    return "\n".join(lines) + "\n"
