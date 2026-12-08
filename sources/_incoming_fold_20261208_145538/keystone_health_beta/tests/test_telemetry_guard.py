"""Tests for --no-telemetry flag resolution, network blocking, and report output."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from telemetry_guard import (  # noqa: E402
    NetworkTelemetryDispatcher,
    TelemetryConfig,
    build_report_metadata,
    register_telemetry_flag,
    render_markdown_report,
)


def test_cli_flag_defaults_and_explicit_no_telemetry() -> None:
    parser = argparse.ArgumentParser(prog="keystone-beta")
    register_telemetry_flag(parser)

    default_args = parser.parse_args([])
    assert default_args.no_telemetry is True

    explicit_args = parser.parse_args(["--no-telemetry"])
    assert explicit_args.no_telemetry is True

    cfg = TelemetryConfig.resolve(cli_no_telemetry=explicit_args.no_telemetry)
    assert cfg.no_telemetry is True
    assert cfg.enabled is False
    assert cfg.source == "cli:--no-telemetry"


def test_env_variable_disables_telemetry() -> None:
    cfg = TelemetryConfig.resolve(
        cli_no_telemetry=False,
        env={"KH_NO_TELEMETRY": "true"},
    )
    assert cfg.enabled is False
    assert cfg.source == "env:KH_NO_TELEMETRY"


def test_network_dispatcher_blocks_when_disabled_and_allows_when_enabled() -> None:
    blocked_cfg = TelemetryConfig.resolve(cli_no_telemetry=True)
    dispatcher = NetworkTelemetryDispatcher(config=blocked_cfg)

    sent = dispatcher.send_event("https://example.invalid/collect", {"event": "audit_run"})
    assert sent is False
    assert dispatcher.sent_events == []
    assert len(dispatcher.blocked_events) == 1

    enabled_cfg = TelemetryConfig(no_telemetry=False, source="explicit-test")
    allowed_dispatcher = NetworkTelemetryDispatcher(
        config=enabled_cfg,
        sender=lambda url, payload: 202,
    )
    ok = allowed_dispatcher.send_event("https://example.invalid/collect", {"event": "audit_run"})
    assert ok is True
    assert len(allowed_dispatcher.sent_events) == 1
    assert allowed_dispatcher.blocked_events == []


def test_reporting_reflects_disabled_telemetry_without_pii() -> None:
    cfg = TelemetryConfig.resolve(cli_no_telemetry=True)
    meta = build_report_metadata("Claim Audit Report", config=cfg)
    assert meta["telemetry_enabled"] is False
    assert meta["telemetry_mode"] == "disabled"

    report = render_markdown_report(
        "Claim Audit Report",
        findings=["Duplicate modifier check passed"],
        config=cfg,
    )
    assert "**Telemetry:** disabled (cli:--no-telemetry)" in report
    assert "Duplicate modifier check passed" in report
