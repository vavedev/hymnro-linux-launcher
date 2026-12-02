#!/usr/bin/env bash
set -e
ROOT=$(cd "$(dirname "$(realpath "$0")")/.." && pwd)
cd "$ROOT"

PYTHON=${HYMNRO_GUI_PYTHON:-python3}
if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  cat <<'EOF'
Usage: scripts/run_hymnro_gui.sh

Launch the HymnRO PyQt6 desktop launcher. The GUI wraps:
  scripts/installer_hymnro_debian.sh
  scripts/run_hymnro.sh
EOF
  exit 0
fi
if ! "$PYTHON" -c 'import PyQt6' >/dev/null 2>&1; then
  echo "PyQt6 is required. Install it with:" >&2
  echo "  Ubuntu/Debian: sudo apt install python3-pyqt6" >&2
  echo "  Other Python setups: python3 -m pip install --user -r requirements.txt" >&2
  exit 1
fi

exec "$PYTHON" src/hymnro_launcher.py "$@"
