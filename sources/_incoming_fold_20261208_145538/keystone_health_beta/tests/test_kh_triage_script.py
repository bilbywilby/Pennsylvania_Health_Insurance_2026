import os
import subprocess
import tempfile
import unittest
from pathlib import Path


def _repo_root() -> Path:
    env_repo = os.environ.get("KH_REPO_DIR", "").strip()
    if env_repo:
        return Path(env_repo).expanduser().resolve()
    here = Path(__file__).resolve()
    for candidate in (
        here.parent.parent,
        Path.home() / "projects/keystone_health_beta",
        Path.home() / "projects/keystone_health",
    ):
        if (candidate / "scripts/kh_triage.sh").exists():
            return candidate.resolve()
    return here.parent.parent.resolve()


class TestKhTriageScript(unittest.TestCase):
    def setUp(self) -> None:
        self.repo_root = _repo_root()
        self.script_path = self.repo_root / "scripts/kh_triage.sh"
        self.assertTrue(self.script_path.is_file(), f"Missing script: {self.script_path}")

    def _init_temp_repo(self, tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
        fake_home = tmp_path / "home"
        repo_dir = fake_home / "projects/keystone_health_beta"
        (repo_dir / "folded_sources/keystone_health/tests").mkdir(parents=True)
        (repo_dir / "src/keystone_health").mkdir(parents=True)

        (repo_dir / "folded_sources/keystone_health/tests/test_sample.py").write_text(
            "def test_sample():\n    assert True\n",
            encoding="utf-8",
        )
        (repo_dir / "src/keystone_health/sanitizer.py").write_text(
            "class PIISanitizer:\n    pass\n",
            encoding="utf-8",
        )
        (repo_dir / "pytest.ini").write_text(
            "[pytest]\ntestpaths = folded_sources/keystone_health/tests\n",
            encoding="utf-8",
        )
        (repo_dir / "verify_and_package.sh").write_text(
            "# folded_sources check\n",
            encoding="utf-8",
        )

        git_env = os.environ.copy()
        git_env["HOME"] = str(fake_home)
        git_env["GIT_AUTHOR_NAME"] = "Triage Test"
        git_env["GIT_AUTHOR_EMAIL"] = "triage-test@example.invalid"
        git_env["GIT_COMMITTER_NAME"] = "Triage Test"
        git_env["GIT_COMMITTER_EMAIL"] = "triage-test@example.invalid"

        subprocess.run(["git", "init", "-q", "-b", "main", str(repo_dir)], env=git_env, check=True)
        subprocess.run(["git", "-C", str(repo_dir), "add", "-A"], env=git_env, check=True)
        subprocess.run(["git", "-C", str(repo_dir), "commit", "-qm", "init"], env=git_env, check=True)
        subprocess.run(["git", "-C", str(repo_dir), "tag", "archive/pre-public-20261206"], env=git_env, check=True)
        subprocess.run(["git", "-C", str(repo_dir), "checkout", "-q", "-b", "public-beta-20261206"], env=git_env, check=True)
        return fake_home, repo_dir, git_env

    def test_bash_syntax_check(self) -> None:
        proc = subprocess.run(
            ["bash", "-n", str(self.script_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"bash -n failed: {proc.stderr}")

    def test_read_only_triage_on_temp_git_repo(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kh_triage_test_") as tmp:
            _, repo_dir, git_env = self._init_temp_repo(Path(tmp))

            before_status = subprocess.run(
                ["git", "-C", str(repo_dir), "status", "--porcelain"],
                env=git_env,
                capture_output=True,
                text=True,
                check=True,
            ).stdout

            proc = subprocess.run(
                ["bash", str(self.script_path), str(repo_dir), "archive/pre-public-20261206"],
                env=git_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"kh_triage.sh failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )

            out = proc.stdout
            self.assertIn("== branch public-beta-20261206:", out)
            self.assertIn("folded_sources/keystone_health/tests", out)
            self.assertIn("testpaths = folded_sources/keystone_health/tests", out)
            self.assertIn("class PIISanitizer", out)

            after_status = subprocess.run(
                ["git", "-C", str(repo_dir), "status", "--porcelain"],
                env=git_env,
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            self.assertEqual(before_status, after_status)
            self.assertEqual(after_status.strip(), "")

    def test_pii_sanitizer_and_hmac_secret_detection(self) -> None:
        secret_var = "PA_AUDIT" + "_HMAC_SECRET"
        with tempfile.TemporaryDirectory(prefix="kh_triage_hmac_") as tmp:
            fake_home, repo_dir, git_env = self._init_temp_repo(Path(tmp))

            tracked_cfg = repo_dir / "src/keystone_health/rules_config_test.yaml"
            tracked_cfg.write_text(f"hmac_env_var: {secret_var}\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo_dir), "add", str(tracked_cfg)], env=git_env, check=True)
            subprocess.run(["git", "-C", str(repo_dir), "commit", "-qm", "add tracked hmac config"], env=git_env, check=True)
            subprocess.run(["git", "-C", str(repo_dir), "tag", "-f", "archive/pre-public-20261206"], env=git_env, check=True)

            home_schema = fake_home / "notes/schema_audit.py"
            home_schema.parent.mkdir(parents=True, exist_ok=True)
            home_schema.write_text(f'ENV_KEY = "{secret_var}"\n', encoding="utf-8")

            dl_rules = fake_home / "storage/downloads/rules_config_local.yaml"
            dl_rules.parent.mkdir(parents=True, exist_ok=True)
            dl_rules.write_text(f"secret_name: {secret_var}\n", encoding="utf-8")

            proc = subprocess.run(
                ["bash", str(self.script_path), str(repo_dir), "archive/pre-public-20261206"],
                env=git_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"kh_triage.sh failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )

            out = proc.stdout
            self.assertIn("class PIISanitizer", out)
            self.assertIn(secret_var, out)
            self.assertIn(str(home_schema), out)
            self.assertIn(str(dl_rules), out)


if __name__ == "__main__":
    unittest.main()
