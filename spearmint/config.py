"""Settings and file locations for Spearmint.

Settings are kept as JSON in ~/.config/spearmint/settings.json.
The library database, playlists and saved queue live in
~/.local/share/spearmint/, and temporary files (such as the cover image
shared with the Cinnamon sound applet) in ~/.cache/spearmint/.
"""

import json
import os

from gi.repository import GLib

CONFIG_DIR = os.path.join(GLib.get_user_config_dir(), "spearmint")
DATA_DIR = os.path.join(GLib.get_user_data_dir(), "spearmint")
CACHE_DIR = os.path.join(GLib.get_user_cache_dir(), "spearmint")
PLAYLIST_DIR = os.path.join(DATA_DIR, "playlists")

SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")
DATABASE_FILE = os.path.join(DATA_DIR, "library.db")
QUEUE_FILE = os.path.join(DATA_DIR, "queue.json")

# Raised when a change to the defaults should also reach settings that were
# saved before it (see Settings._upgrade).
SETTINGS_VERSION = 3

DEFAULTS = {
    "settings_version": SETTINGS_VERSION,
    "music_folders": [],
    "volume": 0.8,
    "muted": False,
    "shuffle": False,
    "repeat": "off",            # "off", "all" or "one"
    "window_width": 1200,
    "window_height": 760,
    "window_maximised": False,
    "sidebar_width": 210,
    "browser_height": 220,
    "artist_list_width": 300,
    "hidden_columns": ["genre", "bitrate"],
    "column_widths": {},
    "browser_column_widths": {},
    "notify_track_change": False,
    "eq_enabled": False,
    "eq_preset": "Flat",
    "eq_bands": [0.0] * 10,
    "eq_preamp": 0.0,
    "eq_custom_presets": {},
    "rename_file_patterns": [],
    "rename_folder_patterns": [],
    "rename_files": True,
    "rename_folders": False,
    "rename_after_lookup": True,  # open Rename Files after a look-up
    "cover_embed": True,
    "cover_save_folder": True,
    "cover_folder_name": "folder",
    "cover_size": 1200,
    "mb_original_year": True,
    "mb_full_date": False,        # Year gets just the year, not the date
    "mb_only_empty": False,
    "mb_plain_punctuation": True,
    "lyrics_embed_synced": True,
    "lyrics_save_lrc": False,
    "lyrics_only_missing": True,
    "lyrics_auto_find": True,
    "offer_new_album_tagging": True,
    "show_tray_icon": True,
    "minimise_to_tray": True,
    "close_to_tray": False,
    "start_minimised": False,
    "random_mix": False,
    "mix_skip_christmas": True,
    "mix_christmas_december": True,
    "mix_christmas_words": None,  # None means randommix.CHRISTMAS_WORDS
    "mix_excluded": [],
    "mix_not_christmas": [],      # caught by the words by mistake
    "mix_christmas_build_up": False,
    "mix_christmas_peak": 75,     # per cent of the mix on Christmas Day
    "backup_folder": "",          # empty means Documents/Spearmint Backups
    "backup_automatic": True,
    "backup_frequency": "weekly",  # daily, weekly or monthly
    "backup_keep": 5,
    "backup_last": 0,
    "tagging_ignored_folders": [],
    "mb_album_disambiguation": True,
    "mb_fields_off": None,       # None means the defaults in extratags.py
}


def ensure_dirs():
    """Create Spearmint's folders if they do not exist yet."""
    for folder in (CONFIG_DIR, DATA_DIR, CACHE_DIR, PLAYLIST_DIR):
        os.makedirs(folder, exist_ok=True)


def write_json_atomically(path, data):
    """Write JSON to a temporary file first, then swap it into place,
    so a crash part-way through never leaves a half-written file."""
    temp_path = path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
    os.replace(temp_path, path)


def read_json(path, fallback):
    """Read a JSON file, returning 'fallback' if it is missing or damaged."""
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return fallback


class Settings:
    """A small wrapper round a dictionary that is saved to disk."""

    def __init__(self):
        ensure_dirs()
        self._values = dict(DEFAULTS)
        stored = read_json(SETTINGS_FILE, {})
        if isinstance(stored, dict):
            self._values.update(stored)
            self._upgrade(stored.get("settings_version", 1))

    def _upgrade(self, version):
        """Bring older saved settings up to date with new defaults."""
        if version < 2:
            # Synced lyrics keep their time stamps in the file by default,
            # so Spearmint can follow them after they are saved.
            self._values["lyrics_embed_synced"] = True
        if version < 3:
            # Until the track list had a filler column, the last column
            # (Format) grew whenever another was made narrower, and that
            # width was saved. Let it start again from its normal width.
            widths = dict(self._values.get("column_widths") or {})
            widths.pop("format", None)
            # Title's saved width included its stretch, so it could only
            # ever grow (and caused a needless scroll bar).
            widths.pop("title", None)
            self._values["column_widths"] = widths
        self._values["settings_version"] = SETTINGS_VERSION

    def values(self):
        """A copy of every setting (for backups)."""
        return json.loads(json.dumps(self._values))

    def get(self, key):
        return self._values.get(key, DEFAULTS.get(key))

    def set(self, key, value):
        self._values[key] = value

    def save(self):
        try:
            write_json_atomically(SETTINGS_FILE, self._values)
        except OSError as error:
            print(f"Spearmint: could not save settings: {error}")
