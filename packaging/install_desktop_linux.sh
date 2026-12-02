#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "$(realpath "$0")")/.." && pwd)
BIN="$HOME/.local/bin"
APPS="$HOME/.local/share/applications"

mkdir -p "$BIN" "$APPS"

cat > "$BIN/hymnro-linux-launcher" <<EOF
#!/usr/bin/env bash
exec "$ROOT/scripts/run_hymnro_gui.sh" "\$@"
EOF
chmod +x "$BIN/hymnro-linux-launcher"

cp "$ROOT/packaging/io.github.vavedev.HymnRO.desktop" "$APPS/io.github.vavedev.HymnRO.desktop"
chmod +x "$APPS/io.github.vavedev.HymnRO.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPS" >/dev/null 2>&1 || true
fi

printf 'Desktop launcher installed:\n  %s\n  %s\n' \
  "$BIN/hymnro-linux-launcher" \
  "$APPS/io.github.vavedev.HymnRO.desktop"
