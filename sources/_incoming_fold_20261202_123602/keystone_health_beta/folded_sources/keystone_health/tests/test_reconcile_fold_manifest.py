"""Hermetic tests for reconcile_fold_manifest.py on a tiny synthetic repo."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
if not (REPO / 'FOLD_MANIFEST.json').exists():
    for cand in (
        Path.home() / 'projects/keystone_health_beta',
        Path.home() / 'pa_health_repos/PA_Health_Folded_2026',
    ):
        if (cand / 'FOLD_MANIFEST.json').exists():
            REPO = cand
            break
LABELS = [
    "Duplicate manifest keys",
    "Excluded paths in manifest",
    "Missing on disk",
    "SHA-256 mismatches",
    "New untracked disk files",
    "Content-duplicate groups",
]


def run(cmd, cwd, **kw):
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, **kw)


def reconcile(work, *flags):
    return run([sys.executable, "reconcile_fold_manifest.py", "--repo", str(work), *flags], work)


def gate(work):
    return run(["bash", "scripts/check_fold_manifest.sh"], work, env={**os.environ, "FOLD_REPO": str(work)})


def count(report, label):
    for line in report.splitlines():
        if line.startswith(label + ":"):
            return int(line.split(":", 1)[1].split()[0])
    raise AssertionError(f"label {label!r} not in report:\n{report}")


def paths_in(manifest):
    files = manifest["files"]
    if isinstance(files, dict):
        return set(files)
    return {
        e if isinstance(e, str) else next(e[k] for k in ("path", "file", "name") if k in e)
        for e in files
    }


@pytest.fixture()
def work(tmp_path):
    w = tmp_path / "repo"
    (w / ".github" / "workflows").mkdir(parents=True)
    (w / "scripts").mkdir()
    (w / "docs").mkdir()
    shutil.copy2(REPO / "reconcile_fold_manifest.py", w)
    shutil.copy2(REPO / "scripts" / "check_fold_manifest.sh", w / "scripts")
    (w / ".gitignore").write_text("*.bak\n", encoding="utf-8")
    (w / ".github" / "workflows" / "ci.yml").write_text("name: ci\n", encoding="utf-8")
    (w / "README.md").write_text("hello\n", encoding="utf-8")
    (w / "docs" / "a.md").write_text("a\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=w, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.local"], cwd=w, check=True)
    subprocess.run(["git", "config", "user.name", "Test Runner"], cwd=w, check=True)
    real = json.loads((REPO / "FOLD_MANIFEST.json").read_text(encoding="utf-8"))
    empty = dict(real) if isinstance(real, dict) else {}
    existing_files = real.get("files") if isinstance(real, dict) else None
    empty.update(
        folded_targets=[],
        file_count=0,
        files=existing_files if isinstance(existing_files, list) else [],
    )
    (w / "FOLD_MANIFEST.json").write_text(json.dumps(empty, indent=2) + "\n", encoding="utf-8")
    r = reconcile(w, "--write", "--refresh-sidecar")
    assert r.returncode == 0, r.stdout + r.stderr
    return w


def test_baseline_is_clean(work):
    r = reconcile(work)
    assert r.returncode == 0, r.stdout + r.stderr
    for label in LABELS:
        assert count(r.stdout, label) == 0, r.stdout


def test_dotfiles_keep_their_leading_dot(work):
    p = paths_in(json.loads((work / "FOLD_MANIFEST.json").read_text(encoding="utf-8")))
    assert ".gitignore" in p and ".github/workflows/ci.yml" in p
    assert not any(x.startswith(("github/", "gitignore")) for x in p)


def test_write_is_idempotent(work):
    mp, sp = work / "FOLD_MANIFEST.json", work / "FOLD_MANIFEST.sha256"
    before = (mp.read_bytes(), sp.read_bytes())
    for _ in range(2):
        assert reconcile(work, "--write", "--refresh-sidecar").returncode == 0
        assert (mp.read_bytes(), sp.read_bytes()) == before


def test_real_edit_updates_manifest_and_sidecar(work):
    mp, sp = work / "FOLD_MANIFEST.json", work / "FOLD_MANIFEST.sha256"
    old = mp.read_bytes()
    with open(work / "README.md", "a", encoding="utf-8") as fh:
        fh.write("edit\n")
    assert count(reconcile(work).stdout, "SHA-256 mismatches") == 1
    assert reconcile(work, "--write", "--refresh-sidecar").returncode == 0
    assert mp.read_bytes() != old
    assert sp.read_text(encoding="utf-8") == hashlib.sha256(mp.read_bytes()).hexdigest() + "  FOLD_MANIFEST.json\n"
    assert os.stat(sp).st_mode & 0o777 == 0o600
    r = reconcile(work)
    assert all(count(r.stdout, label) == 0 for label in LABELS), r.stdout


def test_gate_checks_the_repo_it_is_pointed_at(work):
    ok = gate(work)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert str(work) in ok.stdout
    with open(work / "README.md", "a", encoding="utf-8") as fh:
        fh.write("drift\n")
    bad = gate(work)
    assert bad.returncode != 0
    assert "SHA-256 mismatches = 1" in bad.stderr


def test_gate_fails_on_sidecar_tamper(work):
    sp = work / "FOLD_MANIFEST.sha256"
    good = sp.read_text(encoding="utf-8")
    sp.write_text("0" + good[1:] if good[0] != "0" else "1" + good[1:], encoding="utf-8")
    assert gate(work).returncode != 0
    sp.write_text(good + "junk line\n", encoding="utf-8")
    assert gate(work).returncode != 0
