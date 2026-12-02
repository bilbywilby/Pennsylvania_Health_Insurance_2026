from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
EXTRA_PATHS = [
    ROOT / "folded_sources/keystone_health/sources/keystone-sync",
    ROOT / "folded_sources/keystone_health/sources/pennsylvania-health-insurance-audit-2026",
    ROOT / "folded_sources/keystone_health/sources/Keystone_Health_downloadable_files/scripts",
    ROOT / "folded_sources/keystone_health/tests",
]

for p in EXTRA_PATHS:
    if p.is_dir():
        s = str(p)
        if s not in sys.path:
            sys.path.insert(0, s)
