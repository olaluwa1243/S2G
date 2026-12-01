#!/usr/bin/env bash
# Build a single-file S2G AppImage: download it, chmod +x, double-click. No Python setup needed.
#
#   ./packaging/build_appimage.sh                     -> dist/S2G-<version>-x86_64.AppImage
#   PYTHON_VERSION=3.13 ./packaging/build_appimage.sh
#
# Inside: a portable Python (from uv), S2G, PySide6. Needs internet the first time.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYV="${PYTHON_VERSION:-3.14}"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml")"
ARCH="$(uname -m)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
APPDIR="$WORK/S2G.AppDir"

echo "📦 Building S2G $VERSION AppImage (Python $PYV, $ARCH)"

# 1. build tools in a throwaway venv, nothing touches your system
python3 -m venv "$WORK/tools"
"$WORK/tools/bin/pip" -q install --upgrade pip build uv
UV="$WORK/tools/bin/uv"

# 2. a portable, relocatable Python
echo "🐍 Getting a portable Python $PYV"
"$UV" python install "$PYV" --install-dir "$WORK/py" --no-bin >/dev/null
PYSRC="$(readlink -f "$(ls -d "$WORK"/py/cpython-"$PYV"*-linux-* | head -1)")"  # uv adds a 3.x symlink; we want the real folder
mkdir -p "$APPDIR/usr"
cp -a "$PYSRC" "$APPDIR/usr/python"
PY="$APPDIR/usr/python/bin/python3"

# 3. S2G + the GUI library into that Python
echo "🧩 Installing S2G and PySide6"
"$WORK/tools/bin/python" -m build --wheel --outdir "$WORK/wheel" "$ROOT" >/dev/null 2>&1
"$UV" pip install --quiet --python "$PY" --break-system-packages --no-cache \
    "$(ls "$WORK"/wheel/s2gui-*.whl)" "PySide6-Essentials>=6.8"
find "$APPDIR/usr/python" -name "__pycache__" -type d -prune -exec rm -rf {} +
rm -rf "$APPDIR/usr/python/lib/python$PYV/test" "$APPDIR/usr/python/lib/python$PYV/idlelib"

# 4. AppDir furniture: launcher, menu entry, icon (appimagetool wants a PNG; render it
#    from our SVG with the PySide6 we just installed, so no extra tools are needed)
cp "$ROOT/packaging/appimage/AppRun" "$APPDIR/AppRun"
cp "$ROOT/packaging/appimage/s2g.desktop" "$APPDIR/s2g.desktop"
QT_QPA_PLATFORM=offscreen "$PY" -s - "$ROOT/s2gui/assets/s2g.svg" "$APPDIR/s2g.png" <<'PYEOF'
import sys
from PySide6.QtGui import QGuiApplication, QIcon
app = QGuiApplication([])
if not QIcon(sys.argv[1]).pixmap(256, 256).save(sys.argv[2], "PNG"):
    sys.exit("couldn't render the icon")
PYEOF

# AppImages are run by other users too: everything readable, AppRun executable
# (a strict umask like 077 would otherwise make appimagetool refuse to pack)
chmod -R u+rwX,go+rX,go-w "$APPDIR"
chmod 755 "$APPDIR/AppRun"

# 5. pack it
echo "🗜️  Packing"
TOOL="$WORK/appimagetool"
curl -fsSL -o "$TOOL" \
    "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-$ARCH.AppImage"
chmod +x "$TOOL"
mkdir -p "$ROOT/dist"
OUT="$ROOT/dist/S2G-$VERSION-$ARCH.AppImage"
ARCH="$ARCH" APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" --no-appstream "$APPDIR" "$OUT" >/dev/null 2>"$WORK/tool.log" \
    || { cat "$WORK/tool.log"; exit 1; }
chmod +x "$OUT"

echo
echo "✅ $OUT ($(du -h "$OUT" | cut -f1))"
echo "   Try it:           $OUT"
echo "   Add to app menu:  $OUT install-launcher"
