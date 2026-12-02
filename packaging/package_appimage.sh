#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "$(realpath "$0")")/.." && pwd)
cd "$ROOT"

APP_NAME=HymnRO-Linux
BUILD_DIR="$ROOT/build"
DIST_DIR="$ROOT/dist"
APPDIR="$BUILD_DIR/AppDir"
export APPDIR
VENV="$BUILD_DIR/venv"

rm -rf "$BUILD_DIR"
mkdir -p "$DIST_DIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/lib/hymnro" "$APPDIR/usr/share/applications" \
  "$APPDIR/usr/share/icons/hicolor/scalable/apps" "$APPDIR/usr/share/hymnro"

for source_file in scripts/run_hymnro.sh scripts/installer_hymnro_debian.sh src/hymnro_launcher.py; do
  if [ ! -f "$ROOT/$source_file" ]; then
    echo "Missing required source file: $ROOT/$source_file" >&2
    exit 1
  fi
done

if [ -n "${PYTHON_VENV:-}" ]; then
  PYTHON="$PYTHON_VENV"
elif [ -x "$VENV/bin/python" ]; then
  PYTHON="$VENV/bin/python"
else
  if [ -x /usr/bin/python3 ]; then PYTHON=/usr/bin/python3
  elif command -v python3 >/dev/null 2>&1; then PYTHON=$(command -v python3)
  else echo "python3 is required to build the AppImage" >&2; exit 1
  fi
fi

if [ ! -x "$VENV/bin/python" ] && [ "${SKIP_VENV:-0}" != 1 ]; then
  "$PYTHON" -m venv "$VENV" ||
    { echo "python3-venv is required; on Ubuntu/Debian run: sudo apt install python3-venv" >&2; exit 1; }
  PYTHON="$VENV/bin/python"
fi

"$PYTHON" -m pip install --upgrade pip >/dev/null
"$PYTHON" -m pip install --upgrade pyinstaller PyQt6

# Qt 6.5+ xcb needs libxcb-cursor. Copy it into the bundle when available so it
# also works on distributions that do not happen to install the library globally.
XCB_CURSOR_LIB=$(ldconfig -p 2>/dev/null | awk '/libxcb-cursor\\.so\\.0/{print $NF; exit}')
if [ -z "$XCB_CURSOR_LIB" ] && [ -f /usr/lib/x86_64-linux-gnu/libxcb-cursor.so.0 ]; then
  XCB_CURSOR_LIB=/usr/lib/x86_64-linux-gnu/libxcb-cursor.so.0
fi
if [ -z "$XCB_CURSOR_LIB" ]; then
  echo "Missing libxcb-cursor.so.0." >&2
  echo "On Debian/Ubuntu: sudo apt install libxcb-cursor0" >&2
  echo "Then re-run packaging/package_appimage.sh" >&2
  exit 1
fi

"$PYTHON" -m PyInstaller --noconfirm --clean --onedir \
  --name hymnro-linux-launcher \
  --add-data "$ROOT/scripts/run_hymnro.sh:." \
  --add-data "$ROOT/scripts/installer_hymnro_debian.sh:." \
  --distpath "$BUILD_DIR/dist" \
  --workpath "$BUILD_DIR/work" \
  --specpath "$BUILD_DIR/spec" \
  "$ROOT/src/hymnro_launcher.py"

cp -a "$BUILD_DIR/dist/hymnro-linux-launcher/." "$APPDIR/usr/lib/hymnro/"
mkdir -p "$APPDIR/usr/lib/hymnro/_internal"
cp -L "$XCB_CURSOR_LIB" "$APPDIR/usr/lib/hymnro/_internal/"
ln -s ../lib/hymnro/hymnro-linux-launcher "$APPDIR/usr/bin/hymnro-linux-launcher"
cp "$ROOT/scripts/run_hymnro.sh" "$APPDIR/usr/share/hymnro/"
cp "$ROOT/scripts/installer_hymnro_debian.sh" "$APPDIR/usr/share/hymnro/"

cat > "$APPDIR/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE=$(cd "$(dirname "$(realpath "$0")")" && pwd)
export PATH="$HERE/usr/bin:$PATH"
export LD_LIBRARY_PATH="$HERE/usr/lib/hymnro/_internal${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$HERE/usr/lib/hymnro/hymnro-linux-launcher" "$@"
EOF
chmod +x "$APPDIR/AppRun"

cat > "$APPDIR/hymnro.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=HymnRO Linux Launcher
Comment=Install, patch, configure, and launch HymnRO on Linux
Exec=hymnro-linux-launcher
Icon=hymnro
Terminal=false
Categories=Game;
StartupNotify=true
EOF
cat > "$APPDIR/io.github.vavedev.HymnRO.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=HymnRO Linux Launcher
Comment=Install, patch, configure, and launch HymnRO on Linux
Exec=hymnro-linux-launcher
Icon=hymnro
Terminal=false
Categories=Game;
StartupNotify=true
EOF
cp "$APPDIR/io.github.vavedev.HymnRO.desktop" "$APPDIR/usr/share/applications/"

cat > "$APPDIR/usr/share/icons/hicolor/scalable/apps/hymnro.svg" <<'EOF'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <rect width="128" height="128" rx="24" fill="#17324d"/>
  <path d="M28 88V40h16v18h40V40h16v48H84V72H44v16z" fill="#63b3ed"/>
  <circle cx="64" cy="64" r="6" fill="#fff"/>
</svg>
EOF
"$PYTHON" - <<'PY'
import os
import struct
import zlib
from pathlib import Path

size = 256
rows = []
for y in range(size):
    row = bytearray()
    for x in range(size):
        if 56 <= x < 88 and 80 <= y < 176:
            r, g, b = (99, 179, 237)
        elif 168 <= x < 200 and 80 <= y < 176:
            r, g, b = (99, 179, 237)
        elif 88 <= x < 168 and 128 <= y < 160:
            r, g, b = (99, 179, 237)
        elif 124 <= x < 132 and 124 <= y < 132:
            r, g, b = (255, 255, 255)
        else:
            r, g, b = (23, 50, 77)
        row.extend((r, g, b))
    rows.append(b"\x00" + bytes(row))

raw = b"".join(rows)
compressed = zlib.compress(raw)
crc = lambda data: struct.pack(">I", zlib.crc32(data) & 0xffffffff)
ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
png = bytearray(b"\x89PNG\r\n\x1a\n")
png.extend(struct.pack(">I", len(ihdr)) + b"IHDR" + ihdr + crc(b"IHDR" + ihdr))
png.extend(struct.pack(">I", len(compressed)) + b"IDAT" + compressed + crc(b"IDAT" + compressed))
png.extend(struct.pack(">I", 0) + b"IEND" + crc(b"IEND"))
Path(os.environ["APPDIR"], "hymnro.png").write_bytes(png)
PY
ln -s usr/share/icons/hicolor/scalable/apps/hymnro.svg "$APPDIR/hymnro.svg"

APPIMAGETOOL=${APPIMAGETOOL:-}
if [ -z "$APPIMAGETOOL" ] && command -v appimagetool >/dev/null 2>&1; then
  APPIMAGETOOL=$(command -v appimagetool)
fi
if [ -z "$APPIMAGETOOL" ]; then
  APPIMAGETOOL="$BUILD_DIR/appimagetool-x86_64.AppImage"
  echo "Downloading appimagetool..."
  APPIMAGETOOL_URL=$(curl -fsSL \
    "https://api.github.com/repos/AppImage/appimagetool/releases/latest" |
    "$PYTHON" -c 'import json,sys; data=json.load(sys.stdin); print(next(asset["browser_download_url"] for asset in data["assets"] if asset["name"].startswith("appimagetool") and asset["name"].endswith("x86_64.AppImage")))')
  [ -n "$APPIMAGETOOL_URL" ] ||
    { echo "Could not find appimagetool-x86_64.AppImage in the latest GitHub release" >&2; exit 1; }
  curl -fL --retry 3 "$APPIMAGETOOL_URL" -o "$APPIMAGETOOL"
  chmod +x "$APPIMAGETOOL"
fi

OUTPUT="$DIST_DIR/${APP_NAME}-x86_64.AppImage"
TEMP_OUTPUT="$OUTPUT.tmp"
rm -f "$TEMP_OUTPUT"
ARCH=x86_64 "$APPIMAGETOOL" "$APPDIR" "$TEMP_OUTPUT"
chmod +x "$TEMP_OUTPUT"
mv -f "$TEMP_OUTPUT" "$OUTPUT"
echo "Built $OUTPUT"
