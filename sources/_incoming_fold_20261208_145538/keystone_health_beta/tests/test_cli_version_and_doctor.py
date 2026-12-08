from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


def _run_cli(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["KH_NO_TELEMETRY"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(SRC), env.get("PYTHONPATH", "")])
    )
    code = "import sys; from keystone_beta.cli import main; sys.exit(main())"
    return subprocess.run(
        [sys.executable, "-c", code, *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_version_flag_outputs_version_and_path(tmp_path: Path) -> None:
    proc = _run_cli(["--version"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    combined = (proc.stdout + proc.stderr).strip()
    assert "keystone-beta" in combined
    assert "0.9.0b1" in combined


def test_doctor_subcommand_passes_with_writable_data_dir(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    proc = _run_cli(["doctor", "--data-dir", str(data_dir)], tmp_path)
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    names = {item["name"]: item for item in payload["checks"]}
    assert names["python_version"]["ok"] is True
    assert names["package_import"]["ok"] is True
    assert names["data_dir_writable"]["ok"] is True
