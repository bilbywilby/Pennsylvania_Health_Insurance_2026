#!/usr/bin/env bash
# kh_fold_recovery.sh — Read-only triage for PA_Health_Folded_2026.
set -uo pipefail

REPO_DIR="${HOME}/pa_health_repos/PA_Health_Folded_2026"
cd "$REPO_DIR" 2>/dev/null || {
  echo "[abort] repo directory absent: $REPO_DIR"
  exit 1
}

echo "== 1. Stale citation check (149.30 / 127.21) =="
grep -rnEI \
  --exclude-dir=.git \
  --exclude-dir=.venv-ci \
  --exclude-dir=node_modules \
  -e '149\.30' \
  -e '127\.21([^0-9]|$)' \
  . | head -n 20 || echo "(no remaining 149.30 / 127.21 matches)"

echo ""
echo "== 2. Git branch and status =="
git status --short --branch

echo ""
echo "== 3. src/schema.py diff stat and trailing alias check =="
git diff --stat -- src/schema.py || true
if [ -f "src/schema.py" ] && tail -n 10 src/schema.py | grep -q "PIISanitizer = PiiSanitizer"; then
  echo "(alias shim line found near EOF — remove before parking/restoring)"
else
  echo "(no PIISanitizer = PiiSanitizer alias shim found near EOF)"
fi

echo ""
echo "== 4. AST export vs. consumer import check =="
python3 - << 'PYEOF'
import ast
import pathlib

schema_path = pathlib.Path("src/schema.py")
if not schema_path.is_file():
    print("src/schema.py: (absent)")
    raise SystemExit(0)

tree = ast.parse(schema_path.read_text(encoding="utf-8"))
defined = {
    node.name
    for node in ast.walk(tree)
    if isinstance(node, (ast.ClassDef, ast.FunctionDef))
}
print("src/schema.py public defs:", ", ".join(sorted(n for n in defined if not n.startswith("_"))) or "(none)")

legacy_names = [
    "PIISanitizer",
    "ClaimRecord",
    "ProviderType",
    "CollectorRole",
    "ReviewStatus",
    "ClaimStatus",
]
missing_legacy = [name for name in legacy_names if name not in defined]
print("Missing legacy symbols in src/schema.py:", ", ".join(missing_legacy) or "(none)")

for consumer_rel in ("tests/test_audit_pipeline.py", "src/intake.py"):
    consumer_path = pathlib.Path(consumer_rel)
    if not consumer_path.is_file():
        print(f"{consumer_rel}: (absent)")
        continue
    ctree = ast.parse(consumer_path.read_text(encoding="utf-8"))
    imported = [
        alias.name
        for node in ast.walk(ctree)
        if isinstance(node, ast.ImportFrom) and node.module == "src.schema"
        for alias in node.names
    ]
    broken = [name for name in imported if name not in defined]
    print(f"{consumer_rel} imports from src.schema: {', '.join(imported) or '(none)'}")
    print(f"{consumer_rel} unresolved imports: {', '.join(broken) or '(none)'}")
PYEOF

echo ""
echo "== 5. Untracked schema companions =="
for rel in src/__init__.py tests/__init__.py tests/test_schema.py; do
  if [ -f "$rel" ]; then
    printf -- "-- %s (%s lines)\n" "$rel" "$(wc -l < "$rel")"
  fi
done
if [ -d "fixtures/claims" ]; then
  echo "-- fixtures/claims/:"
  ls -la fixtures/claims/
fi

echo ""
echo "== 6. Recommended decoupling sequence =="
echo "1. Run ./kh_fold_recovery.sh to confirm whether stale cites returned after the silent rollback."
echo "2. Strip any trailing alias line from src/schema.py, switch to a WIP branch (e.g. git switch -c schema-redesign-wip), and commit the schema rewrite + untracked companions."
echo "3. Return to fold/20261208_145538, restore tracked src/schema.py (git checkout -- src/schema.py), and re-run the citation patch."
echo "4. Port src/intake.py and tests/test_audit_pipeline.py to the new schema API on a separate branch."
