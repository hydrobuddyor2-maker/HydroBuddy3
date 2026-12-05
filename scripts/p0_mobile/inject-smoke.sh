#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
platform="$1"
dest="$2"
fixture="$(cd "$(dirname "$3")" && pwd)/$(basename "$3")"
cd "$dest"
npm install --save-exact @capacitor/filesystem@8.1.4 --no-audit --no-fund
cp "$root/scripts/p0_native_app.js" www/p0-native-smoke.js
cp "$root/scripts/p0_ui_scenario.js" www/p0-ui-scenario.js
cp "$root/scripts/p0_stock_parity.mjs" www/p0-stock-parity.js
cp "$fixture" www/p0-fixture.json
cp "$root/scripts/c10_signed_fixture.json" www/c10-signed-fixture.json
python3 - <<'PY'
from pathlib import Path
p = Path("www/index.html")
html = p.read_text(encoding="utf-8")
assert "</body>" in html
p.write_text(html.replace("</body>", '<script type="module" src="p0-native-smoke.js"></script>\n</body>'), encoding="utf-8")
PY
npx cap sync "$platform"

if [[ "$platform" == android ]]; then
  java_dir=android/app/src/main/java/org/agrinest/horticalc
  test -f "$java_dir/MainActivity.java"
  cp "$root/scripts/p0_mobile/P0NetworkProbe.java" "$java_dir/P0NetworkProbe.java"
  python3 - "$java_dir/MainActivity.java" <<'PY'
from pathlib import Path
import sys
path = Path(sys.argv[1])
source = path.read_text(encoding="utf-8")
anchor = "        super.onCreate(savedInstanceState);"
assert source.count(anchor) == 1, "Unexpected native bridge activity"
source = source.replace(anchor, anchor + "\n        P0NetworkProbe.start(this);")
path.write_text(source, encoding="utf-8")
PY
fi
