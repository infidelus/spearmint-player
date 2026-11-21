"""Saved playlists.

Each playlist is an ordinary .m3u8 file in ~/.local/share/spearmint/playlists,
so other players can open them too.
"""

import os

from spearmint.config import PLAYLIST_DIR

EXTENSION = ".m3u8"


def _safe_name(name):
    """Remove characters that cannot be used in a file name."""
    cleaned = name.replace("/", "-").replace("\x00", "").strip()
    return cleaned.lstrip(".") or "Playlist"


def _file_for(name):
    return os.path.join(PLAYLIST_DIR, _safe_name(name) + EXTENSION)


def list_playlists():
    """Playlist names, sorted alphabetically (ignoring case)."""
    try:
        names = [
            entry[:-len(EXTENSION)] for entry in os.listdir(PLAYLIST_DIR)
            if entry.endswith(EXTENSION)
        ]
    except OSError:
        return []
    return sorted(names, key=str.casefold)


def exists(name):
    return os.path.exists(_file_for(name))


def unique_name(base="New Playlist"):
    """'New Playlist', or 'New Playlist 2', 'New Playlist 3' and so on."""
    name, number = base, 2
    while exists(name):
        name = f"{base} {number}"
        number += 1
    return name


def load(name):
    """Return the list of file paths in a playlist."""
    paths = []
    playlist_file = _file_for(name)
    folder = os.path.dirname(playlist_file)
    try:
        with open(playlist_file, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if not os.path.isabs(line):
                    line = os.path.normpath(os.path.join(folder, line))
                paths.append(line)
    except OSError:
        pass
    return paths


def save(name, tracks):
    """Save a playlist. 'tracks' is a list of track dictionaries."""
    os.makedirs(PLAYLIST_DIR, exist_ok=True)
    lines = ["#EXTM3U"]
    for track in tracks:
        artist = track.get("artist") or ""
        title = track.get("title") or ""
        label = f"{artist} - {title}" if artist else title
        lines.append(f"#EXTINF:{int(track.get('duration') or 0)},{label}")
        lines.append(track["path"])
    temp_file = _file_for(name) + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    os.replace(temp_file, _file_for(name))
    return _safe_name(name)


def rename(old_name, new_name):
    new_name = _safe_name(new_name)
    os.replace(_file_for(old_name), _file_for(new_name))
    return new_name


def delete(name):
    try:
        os.remove(_file_for(name))
    except OSError:
        pass


def rename_paths(moved):
    """Update every playlist after files or folders have been renamed."""
    from spearmint.renamer import map_path
    for name in list_playlists():
        playlist_file = _file_for(name)
        try:
            with open(playlist_file, encoding="utf-8") as handle:
                lines = handle.read().splitlines()
        except OSError:
            continue
        changed = False
        for index, line in enumerate(lines):
            if line and not line.startswith("#"):
                new_line = map_path(line, moved)
                if new_line != line:
                    lines[index] = new_line
                    changed = True
        if changed:
            temp_file = playlist_file + ".tmp"
            with open(temp_file, "w", encoding="utf-8") as handle:
                handle.write("\n".join(lines) + "\n")
            os.replace(temp_file, playlist_file)
