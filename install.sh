#!/bin/bash
# Adds Spearmint to your system, for your user only (no sudo needed):
#
#   * the applications menu (under Sound & Video), with Spearmint offered
#     under "Open With" for music files;
#   * "Play with Spearmint", "Add to Spearmint Queue" and "Play Next in
#     Spearmint" when you right-click music files, folders or playlists in
#     the Nemo file manager;
#   * a 'spearmint' command for the terminal.
#
# Spearmint keeps running from this folder, so after a 'git pull' all of
# these pick up the new version straight away.
#
#   ./install.sh            install (or update) the above
#   ./install.sh --default  also make Spearmint the default music player
#   ./install.sh --remove   take it all away again (your library, playlists
#                           and settings are kept)

set -e

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPS="$HOME/.local/share/applications"
ICONS="$HOME/.local/share/icons/hicolor/scalable/apps"
BIN="$HOME/.local/bin"
NEMO_ACTIONS="$HOME/.local/share/nemo/actions"
ACTIONS="spearmint-play spearmint-enqueue spearmint-play-next"

if [ "$1" = "--remove" ]; then
    rm -f "$APPS/spearmint.desktop" "$ICONS/spearmint.svg" "$BIN/spearmint"
    for action in $ACTIONS; do
        rm -f "$NEMO_ACTIONS/$action.nemo_action"
    done
    update-desktop-database -q "$APPS" 2>/dev/null || true
    echo "Spearmint has been removed from the menu and the file manager."
    exit 0
fi

mkdir -p "$APPS" "$ICONS" "$BIN" "$NEMO_ACTIONS"

# A 'spearmint' command you can type in a terminal
ln -sf "$HERE/spearmint-player" "$BIN/spearmint"
chmod +x "$HERE/spearmint-player"

cp "$HERE/data/icons/hicolor/scalable/apps/spearmint.svg" "$ICONS/spearmint.svg"
sed "s|@EXEC@|$HERE/spearmint-player|" "$HERE/data/spearmint.desktop" \
    > "$APPS/spearmint.desktop"

# The file manager's right-click items
for action in $ACTIONS; do
    sed "s|@EXEC@|$HERE/spearmint-player|" \
        "$HERE/data/nemo/$action.nemo_action" \
        > "$NEMO_ACTIONS/$action.nemo_action"
done

gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database -q "$APPS" 2>/dev/null || true

echo "Spearmint has been added to your menu (under Sound & Video),"
echo "to 'Open With' for music files, and to the file manager's"
echo "right-click menu."

if [ "$1" = "--default" ]; then
    # Every music type Spearmint lists, opened with Spearmint by default
    types=$(grep '^MimeType=' "$HERE/data/spearmint.desktop" \
            | cut -d= -f2 | tr ';' ' ')
    xdg-mime default spearmint.desktop $types
    echo "Spearmint is now your default music player."
else
    echo "To make it your default music player, run: ./install.sh --default"
    echo "(or use System Settings > Preferred Applications > Music)."
fi
