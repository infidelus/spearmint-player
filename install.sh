#!/bin/bash
# Adds Spearmint to your applications menu (for your user only - no sudo).
#
# Spearmint keeps running from this folder, so after a 'git pull' the menu
# entry picks up the new version straight away. Run ./install.sh --remove
# to take the menu entry and icon away again (your library and playlists
# are kept).

set -e

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPS="$HOME/.local/share/applications"
ICONS="$HOME/.local/share/icons/hicolor/scalable/apps"
BIN="$HOME/.local/bin"

if [ "$1" = "--remove" ]; then
    rm -f "$APPS/spearmint.desktop" "$ICONS/spearmint.svg" "$BIN/spearmint"
    echo "Spearmint has been removed from the menu."
    exit 0
fi

mkdir -p "$APPS" "$ICONS" "$BIN"

# A 'spearmint' command you can type in a terminal
ln -sf "$HERE/spearmint-player" "$BIN/spearmint"
chmod +x "$HERE/spearmint-player"

cp "$HERE/data/icons/hicolor/scalable/apps/spearmint.svg" "$ICONS/spearmint.svg"
sed "s|@EXEC@|$HERE/spearmint-player|" "$HERE/data/spearmint.desktop" \
    > "$APPS/spearmint.desktop"

gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database -q "$APPS" 2>/dev/null || true

echo "Spearmint has been added to your menu (under Sound & Video)."
