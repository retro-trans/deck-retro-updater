#!/bin/bash
# One-time setup (safe to re-run): Python venv with the official retro_trans
# library, plus the official Linux engines (xdelta3, chdman, DCP) taken from the
# matching retro-trans-tools release after checking its published SHA-256.
set -euo pipefail
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
TOOLS_TAG="v0.5.28"
ARCHIVE="Retro-Trans-Linux-x86_64-0.5.28.tar.gz"
ARCHIVE_SHA256="7d92767242bf2df013baae28eaad027f86d5f02642874a00a18bb842fec58a20"
URL="https://github.com/retro-trans/retro-trans-tools/releases/download/$TOOLS_TAG/$ARCHIVE"

cd "$HERE"
need() {
    echo "ERROR: $1" >&2
    command -v kdialog >/dev/null && kdialog --error "Deck Retro Updater setup: $1" 2>/dev/null || true
    exit 1
}
command -v python3 >/dev/null || need "python3 is missing from this system."
python3 -c 'import venv, ensurepip' 2>/dev/null || need "Python's venv module is missing (SteamOS normally includes it)."
python3 -c 'import tkinter' 2>/dev/null || need "Python's Tk support (tkinter) is missing, so the window cannot open. On SteamOS it is normally included; on other systems install the python3-tk / tk package."
command -v git >/dev/null || need "git is missing (needed to fetch the retro_trans library)."

echo "==> Python environment"
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/pip install -q --disable-pip-version-check \
    "retro-trans-tools @ git+https://github.com/retro-trans/retro-trans-tools.git@$TOOLS_TAG"
PKG="$(.venv/bin/python -c 'import retro_trans,os;print(os.path.dirname(retro_trans.__file__))')"

echo "==> Official Linux engines ($TOOLS_TAG)"
verify_engines() {
    [ "$(cat engine-libs/.tools-tag 2>/dev/null)" = "$TOOLS_TAG" ] || return 1
    LD_LIBRARY_PATH="$HERE/engine-libs" .venv/bin/python -c '
from retro_trans.linux import native_tool
for t in ("xdelta3", "chdman"): native_tool(t)' 2>/dev/null
}
if verify_engines; then
    echo "    already installed and verified"
else
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
curl -fL --progress-bar -o "$TMP/$ARCHIVE" "$URL"
echo "$ARCHIVE_SHA256  $TMP/$ARCHIVE" | sha256sum -c --quiet -
mkdir "$TMP/x"
tar -xzf "$TMP/$ARCHIVE" -C "$TMP/x" Retro-Trans/_internal/retro_trans/resources/native \
    Retro-Trans/_internal/libFLAC.so.12 Retro-Trans/_internal/libutf8proc.so.3 \
    Retro-Trans/_internal/libmbedcrypto.so.7 Retro-Trans/_internal/libmbedtls.so.14 \
    Retro-Trans/_internal/libmbedx509.so.1
rm -rf "$PKG/resources/native" engine-libs
cp -r "$TMP/x/Retro-Trans/_internal/retro_trans/resources/native" "$PKG/resources/"
mkdir engine-libs && cp "$TMP"/x/Retro-Trans/_internal/lib*.so.* engine-libs/
echo "$TOOLS_TAG" > engine-libs/.tools-tag
verify_engines || need "The downloaded engines failed verification."
echo "    engines verified"
fi

echo "==> Artwork"
[ -f art/cover.png ] || python3 -I art/make_art.py
cp art/icon.png icon.png

echo "==> Menu entry"
chmod +x "$HERE/retro-updater"
mkdir -p ~/.local/share/applications
cat > ~/.local/share/applications/deck-retro-updater.desktop <<EOF
[Desktop Entry]
Type=Application
Name=Deck Retro Updater
Comment=Update retro-trans fan translations on this Deck
Exec="$HERE/retro-updater"
Icon=$HERE/art/icon.png
Terminal=false
Categories=Game;Utility;
EOF
update-desktop-database ~/.local/share/applications 2>/dev/null || true
echo "Done. Start it from the app menu (Games > Deck Retro Updater) or run: \"$HERE/retro-updater\""
