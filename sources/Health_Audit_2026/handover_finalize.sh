#!/usr/bin/env bash
# handover_finalize.sh - back up first, then regenerate and push HANDOVER.json.
#   bash handover_finalize.sh
# Overrides (testing): REPO_DIR, EXPECT_REMOTE
# Never runs git clean / reset / rm -rf and never force-pushes.
set -euo pipefail

REPO_DIR="${REPO_DIR:-/home/droid/handover}"
EXPECT_REMOTE="${EXPECT_REMOTE:-https://github.com/bilbywilby/handover.git}"

cd "$REPO_DIR"
[ "$(git rev-parse --is-inside-work-tree)" = "true" ] || { echo "not a git work tree: $REPO_DIR" >&2; exit 1; }
[ "$(git remote get-url origin)" = "$EXPECT_REMOTE" ] || { echo "unexpected origin: $(git remote get-url origin)" >&2; exit 1; }
[ "$(git rev-parse --abbrev-ref HEAD)" = "main" ] || { echo "not on main" >&2; exit 1; }
for t in git python3 sha256sum; do command -v "$t" >/dev/null || { echo "missing tool: $t" >&2; exit 1; }; done

echo "== working tree (review before continuing) =="
git status --short

echo "== 1/5 backup bundle (verified before anything is written) =="
mkdir -p backups
git bundle create backups/handover.bundle --all
git bundle verify backups/handover.bundle
sha256sum backups/handover.bundle > backups/handover.bundle.sha256
sha256sum -c backups/handover.bundle.sha256

echo "== 2/5 write HANDOVER.json =="
# last commit touching anything other than HANDOVER.json, so re-runs are idempotent
HEAD_SHORT="$(git log -1 --format=%h -- . ':(exclude)HANDOVER.json')"
cat <<'HANDOVER_EOF' > HANDOVER.json
{
  "handover_version": "1.1",
  "generated_at": "2026-11-04",
  "operator": "bilbywilby",
  "assistant": "Carter",
  "repository": {
    "path": "/home/droid/handover",
    "remote": "https://github.com/bilbywilby/handover.git",
    "branch": "main",
    "upstream": "origin/main",
    "source_commit": "2c9f3fb",
    "current_commit": "@@HEAD@@",
    "sync_status": "pushed to origin/main"
  },
  "recovery_summary": {
    "reason": "Untracked operational files were removed by git clean -fd.",
    "result": "Operational tooling was rebuilt, committed, and pushed.",
    "critical_warning": "Do not run git clean -fd or git reset --hard without a verified backup."
  },
  "current_state": {
    "repo_ctl": {
      "path": "scripts/repo-ctl",
      "present": true,
      "executable": true,
      "implementation": "Bash recovery wrapper",
      "doctor_status": "passed",
      "manifest_target_count": 5
    },
    "manifest": {
      "path": "manifest.json",
      "top_level_type": "list",
      "entry_count": 5,
      "schema_version": "observed-list-format"
    },
    "synchronization": {
      "script": "sync_and_monitor.sh",
      "variable_expansion_fixed": true,
      "remote_push_completed": true
    }
  },
  "environment": {
    "repository_directory": "/home/droid/handover",
    "required_tools": [
      "bash",
      "git",
      "python3",
      "sha256sum"
    ],
    "required_environment_variables": [],
    "secrets_stored_in_file": false
  },
  "git_configuration": {
    "core_hookspath": "/home/droid/.config/git-hooks",
    "remote_verification_command": "git ls-remote --exit-code origin refs/heads/main",
    "active_hook_audit_required": true
  },
  "known_issues": [
    {
      "id": "HOOK-001",
      "priority": "high",
      "status": "open",
      "description": "grep: Invalid range end appears during synchronization or related Git operations.",
      "suspected_source": "/home/droid/.config/git-hooks",
      "next_action": "Inspect executable global Git hooks for malformed bracket expressions."
    },
    {
      "id": "TOOL-001",
      "priority": "medium",
      "status": "open",
      "description": "The rebuilt repo-ctl may not provide the original discovery engine or --plan functionality.",
      "next_action": "Confirm the intended command set and add automated tests."
    },
    {
      "id": "RESTORE-001",
      "priority": "high",
      "status": "open",
      "description": "A fresh-clone recovery test has not yet been recorded.",
      "next_action": "Clone origin/main into a temporary directory and run the doctor audit."
    }
  ],
  "verification": {
    "last_verified_at": "2026-09-11",
    "successful_checks": [
      {
        "command": "./scripts/repo-ctl doctor",
        "expected": "exit code 0 and manifest target count 5"
      },
      {
        "command": "git push -u origin main",
        "expected": "main pushed successfully to origin/main"
      }
    ],
    "required_checks": [
      {
        "command": "git status --short",
        "expected": "only documented changes"
      },
      {
        "command": "git ls-remote --exit-code origin refs/heads/main",
        "expected": "remote main is reachable"
      },
      {
        "command": "git bundle verify backups/handover.bundle",
        "expected": "bundle is valid"
      }
    ]
  },
  "integrity": {
    "algorithm": "sha256",
    "files_to_hash": [
      "HANDOVER.json",
      "manifest.json",
      "scripts/repo-ctl",
      "sync_and_monitor.sh"
    ],
    "generate_command": "sha256sum HANDOVER.json manifest.json scripts/repo-ctl sync_and_monitor.sh"
  },
  "backup_policy": {
    "required_before_destructive_operations": true,
    "preserve": [
      ".git",
      "HANDOVER.json",
      "manifest.json",
      "scripts/",
      "backups/",
      "snapshots/",
      ".audit_logs/"
    ],
    "recommended_bundle_command": "mkdir -p backups && git bundle create backups/handover.bundle --all && sha256sum backups/handover.bundle > backups/handover.bundle.sha256"
  },
  "recovery_procedure": [
    "Verify the working directory and remote URL.",
    "Create a Git bundle and checksum before destructive actions.",
    "Fetch origin/main.",
    "Inspect the remote tree with git ls-tree -r origin/main.",
    "Reset only after confirming the remote contains required tooling.",
    "Run ./scripts/repo-ctl doctor.",
    "Run the fresh-clone recovery test.",
    "Commit and push only after validation passes."
  ],
  "destructive_operations": [
    "git clean -fd",
    "git reset --hard",
    "rm -rf",
    "factory reset",
    "clean install"
  ],
  "test_matrix": [
    {
      "name": "repo doctor",
      "command": "./scripts/repo-ctl doctor",
      "expected_exit_code": 0
    },
    {
      "name": "remote reachability",
      "command": "git ls-remote --exit-code origin refs/heads/main",
      "expected_exit_code": 0
    },
    {
      "name": "fresh clone",
      "command": "git clone \"$(git remote get-url origin)\" /tmp/handover-recovery-test",
      "expected_exit_code": 0
    }
  ],
  "pending_actions": [
    "Audit executable files under /home/droid/.config/git-hooks.",
    "Identify and fix the invalid grep range.",
    "Confirm whether repo-ctl requires discovery and --plan support.",
    "Perform a fresh-clone recovery test.",
    "Add automated tests for manifest parsing and synchronization."
  ],
  "retention": {
    "audit_logs_days": 90,
    "recovery_bundles_days": 365,
    "regenerable_paths": [
      "__pycache__/",
      "logs/",
      ".completion/"
    ]
  }
}
HANDOVER_EOF
sed -i "s/@@HEAD@@/$HEAD_SHORT/" HANDOVER.json

echo "== 3/5 validate + hash =="
python3 -m json.tool HANDOVER.json >/dev/null
for f in HANDOVER.json manifest.json scripts/repo-ctl sync_and_monitor.sh; do
  if [ -e "$f" ]; then sha256sum "$f"; else echo "WARNING: $f missing" >&2; fi
done

echo "== 4/5 commit =="
git add HANDOVER.json
if git diff --cached --quiet; then
  echo "HANDOVER.json unchanged; nothing to commit"
else
  git commit -m "docs: update repository handover state"
fi

echo "== 5/5 push (no force) + remote check =="
git push origin main
git ls-remote --exit-code origin refs/heads/main

echo "done. HOOK-001, TOOL-001, RESTORE-001 remain open; run the fresh-clone test next."
