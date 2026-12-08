from pathlib import Path
import sys

p = Path(sys.argv[1] if len(sys.argv) > 1 else "kh_release_gate.sh")
src = p.read_text(encoding="utf-8")

anchor = "export PYTHONDONTWRITEBYTECODE=1\n"
if anchor not in src:
    sys.exit("[patch] anchor not found: export PYTHONDONTWRITEBYTECODE=1")

replacement = (
    "export PYTHONDONTWRITEBYTECODE=1\n"
    'LOGD="$(mktemp -d "${TMPDIR:-$PREFIX/tmp}/kh_gate.XXXXXX")"\n'
    'trap \'rm -rf "$LOGD"\' EXIT\n'
)
src = src.replace(anchor, replacement, 1).replace("/tmp/kh_pytest", "$LOGD/kh_pytest")
p.write_text(src, encoding="utf-8")
print("[OK] patched log directory to use TMPDIR/PREFIX/tmp")
