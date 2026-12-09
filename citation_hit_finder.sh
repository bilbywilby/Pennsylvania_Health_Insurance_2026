#!/usr/bin/env bash
# citation_hit_finder.sh — READ-ONLY locator for the corrected cites (149.30 -> 149.410/420/510/610,
# 127.21 -> 127.211, "10% interest penalty" -> 10% per annum / $2 floor). Searches text only;
# the forms' PDFs have .txt twins, so they are covered. Paste hits back before writing any patch.
set -uo pipefail
for d in ~/projects/keystone_health ~/keystone_forms_kit ~/Keystone_Health          ~/pa_health_repos/PA_Health_Folded_2026; do
  [ -d "$d" ] || continue
  echo "== $d =="
  grep -rnEI --exclude-dir=.git --exclude-dir=.venv-ci --exclude-dir=node_modules     -e '149\.30' -e '127\.21([^0-9]|$)' -e '10 ?% (interest )?penalty' "$d" || echo "(no hits)"
done
