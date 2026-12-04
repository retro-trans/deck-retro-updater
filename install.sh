#!/bin/bash
# Install or update Deck Retro Updater from its latest GitHub release.
#   install.sh [DEST] [--launch]
# DEST defaults to ~/Applications/deck-retro-updater. A git checkout is updated
# with "git pull --ff-only" instead. The Python environment and engines of an
# existing install are kept; setup.sh re-verifies them.
set -euo pipefail
REPO="retro-trans/deck-retro-updater"
DEST="$HOME/Applications/deck-retro-updater"
LAUNCH=0
for a in "$@"; do
    case "$a" in
        --launch) LAUNCH=1 ;;
        *) DEST="$a" ;;
    esac
done

fail() {
    echo; echo "ERROR: $*" >&2
    command -v kdialog >/dev/null && kdialog --error "Deck Retro Updater: $*" 2>/dev/null || true
    exit 1
}

echo "=== Deck Retro Updater installer ==="
command -v curl >/dev/null || fail "curl is missing."
command -v python3 >/dev/null || fail "python3 is missing."

TAG="$(curl -fsSL "https://api.github.com/repos/$REPO/releases/latest" \
      | python3 -c 'import sys, json; print(json.load(sys.stdin)["tag_name"])')" \
    || fail "Could not reach GitHub. Check your internet connection."
echo "Latest release: $TAG"
echo "Install folder: $DEST"

if [ -d "$DEST/.git" ]; then
    echo "==> Updating git checkout"
    git -C "$DEST" pull --ff-only || fail "git pull failed in $DEST (local changes?)."
else
    PARENT="$(dirname "$DEST")"
    mkdir -p "$PARENT"
    STAGE="$(mktemp -d "$PARENT/.deck-retro-updater-install.XXXXXX")"
    trap 'rm -rf "$STAGE"' EXIT
    echo "==> Downloading $TAG"
    curl -fL --progress-bar -o "$STAGE/src.tar.gz" \
        "https://github.com/$REPO/archive/refs/tags/$TAG.tar.gz" || fail "Download failed."
    mkdir "$STAGE/new"
    tar -xzf "$STAGE/src.tar.gz" -C "$STAGE/new" --strip-components=1
    [ -x "$STAGE/new/setup.sh" ] || fail "The downloaded release looks incomplete."
    if [ -d "$DEST" ]; then
        for keep in .venv engine-libs; do
            [ -e "$DEST/$keep" ] && mv "$DEST/$keep" "$STAGE/new/$keep"
        done
        mv "$DEST" "$STAGE/old"
    fi
    mv "$STAGE/new" "$DEST"
fi

echo "==> Running setup"
"$DEST/setup.sh" || fail "Setup failed; see the messages above."

echo
echo "Deck Retro Updater $TAG is installed in $DEST"
echo "Open it from the app menu (Games > Deck Retro Updater)."
if [ "$LAUNCH" = 1 ]; then
    setsid "$DEST/retro-updater" >/dev/null 2>&1 < /dev/null &
    echo "Starting it now. You can close this window."
else
    echo "You can close this window."
fi
