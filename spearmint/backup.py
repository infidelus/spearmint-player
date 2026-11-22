"""Backing up and restoring Spearmint's own data.

A backup is a single .zip file holding:

* your settings (including the equaliser and your own presets),
* the library database,
* the play queue,
* your playlists, and
* the record of renamed files.

Your music files themselves are not included - they are far too big, and
are better backed up with Linux Mint's own backup tool.

Automatic backups can be made daily, weekly or monthly; only the most
recent few are kept. Backups you make yourself are never deleted.
"""

import json
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile

from gi.repository import GLib

from spearmint import __version__
from spearmint.config import (CACHE_DIR, DATA_DIR, DATABASE_FILE,
                              PLAYLIST_DIR, QUEUE_FILE, SETTINGS_FILE)

MANUAL_PREFIX = "Spearmint backup "
AUTOMATIC_PREFIX = "Spearmint automatic backup "
SAFETY_PREFIX = "Spearmint backup before restoring "
FREQUENCIES = {"daily": 1, "weekly": 7, "monthly": 30}

RENAME_LOG = os.path.join(DATA_DIR, "rename-log.txt")


class BackupError(Exception):
    """A backup or restore failed; the message is suitable for the user."""


def default_folder():
    documents = GLib.get_user_special_dir(
        GLib.UserDirectory.DIRECTORY_DOCUMENTS) or os.path.expanduser("~")
    return os.path.join(documents, "Spearmint Backups")


def folder_from(settings):
    return settings.get("backup_folder") or default_folder()


# --------------------------------------------------------------------------
# Making a backup
# --------------------------------------------------------------------------

def make_backup(folder, prefix=MANUAL_PREFIX, settings_values=None):
    """Write a backup .zip into 'folder' and return its path.
    'settings_values' are the settings to store (the ones in memory, which
    may be newer than the file on disk)."""
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as error:
        raise BackupError(f"Cannot use the folder {folder}: "
                          f"{error.strerror}.") from error
    stamp = time.strftime("%Y-%m-%d %H-%M-%S")
    target = os.path.join(folder, f"{prefix}{stamp}.zip")
    partial = target + ".part"
    os.makedirs(CACHE_DIR, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CACHE_DIR) as work:
        database_copy = os.path.join(work, "library.db")
        _copy_database(database_copy)
        try:
            with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as zipped:
                zipped.writestr("spearmint-backup.json", json.dumps({
                    "app": "Spearmint", "version": __version__,
                    "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                }, indent=2))
                if settings_values is not None:
                    zipped.writestr("config/settings.json", json.dumps(
                        settings_values, indent=2, ensure_ascii=False))
                elif os.path.exists(SETTINGS_FILE):
                    zipped.write(SETTINGS_FILE, "config/settings.json")
                if os.path.exists(database_copy):
                    zipped.write(database_copy, "data/library.db")
                for path, name in ((QUEUE_FILE, "data/queue.json"),
                                   (RENAME_LOG, "data/rename-log.txt")):
                    if os.path.exists(path):
                        zipped.write(path, name)
                if os.path.isdir(PLAYLIST_DIR):
                    for entry in sorted(os.listdir(PLAYLIST_DIR)):
                        if entry.endswith(".m3u8"):
                            zipped.write(os.path.join(PLAYLIST_DIR, entry),
                                         f"data/playlists/{entry}")
            os.replace(partial, target)
        except OSError as error:
            try:
                os.remove(partial)
            except OSError:
                pass
            raise BackupError(f"Could not write the backup: "
                              f"{error.strerror or error}.") from error
    return target


def _copy_database(destination):
    """Copy the library database safely, even while it is in use."""
    if not os.path.exists(DATABASE_FILE):
        return
    source = sqlite3.connect(DATABASE_FILE, timeout=30)
    copy = sqlite3.connect(destination)
    try:
        source.backup(copy)
    finally:
        copy.close()
        source.close()


def automatic_backups(folder):
    """Automatic backups in a folder, oldest first."""
    try:
        names = sorted(n for n in os.listdir(folder)
                       if n.startswith(AUTOMATIC_PREFIX) and
                       n.endswith(".zip"))
    except OSError:
        return []
    return [os.path.join(folder, name) for name in names]


def prune(folder, keep):
    """Delete all but the newest 'keep' automatic backups."""
    backups = automatic_backups(folder)
    for path in backups[:max(0, len(backups) - keep)]:
        try:
            os.remove(path)
        except OSError:
            pass


def is_due(settings):
    if not settings.get("backup_automatic"):
        return False
    days = FREQUENCIES.get(settings.get("backup_frequency"), 7)
    last = float(settings.get("backup_last") or 0)
    return time.time() - last >= days * 86400 - 3600   # an hour's grace


# --------------------------------------------------------------------------
# Restoring
# --------------------------------------------------------------------------

def describe(path):
    """When a backup was made, from inside it. Raises BackupError if the
    file is not a Spearmint backup."""
    try:
        with zipfile.ZipFile(path) as zipped:
            info = json.loads(zipped.read("spearmint-backup.json"))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as error:
        raise BackupError("That file is not a Spearmint backup.") from error
    if info.get("app") != "Spearmint":
        raise BackupError("That file is not a Spearmint backup.")
    return info.get("created", "an unknown date")


def restore(path):
    """Put a backup's files in place. Spearmint must not be using the
    database while this runs, and must restart afterwards."""
    describe(path)
    with tempfile.TemporaryDirectory(dir=CACHE_DIR) as work:
        try:
            with zipfile.ZipFile(path) as zipped:
                for member in zipped.namelist():
                    # Only the files a backup should contain, nowhere else.
                    if member.startswith(("config/", "data/")) and \
                            ".." not in member.split("/"):
                        zipped.extract(member, work)
        except (OSError, zipfile.BadZipFile) as error:
            raise BackupError(f"Could not read the backup: {error}.") \
                from error

        def put(relative, target):
            source = os.path.join(work, relative)
            if os.path.exists(source):
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copyfile(source, target + ".restoring")
                os.replace(target + ".restoring", target)

        put("config/settings.json", SETTINGS_FILE)
        if os.path.exists(os.path.join(work, "data/library.db")):
            for leftover in (DATABASE_FILE + "-wal", DATABASE_FILE + "-shm"):
                try:
                    os.remove(leftover)
                except OSError:
                    pass
            put("data/library.db", DATABASE_FILE)
        put("data/queue.json", QUEUE_FILE)
        put("data/rename-log.txt", RENAME_LOG)
        playlists = os.path.join(work, "data", "playlists")
        if os.path.isdir(playlists):
            os.makedirs(PLAYLIST_DIR, exist_ok=True)
            for entry in os.listdir(PLAYLIST_DIR):
                if entry.endswith(".m3u8"):
                    os.remove(os.path.join(PLAYLIST_DIR, entry))
            for entry in os.listdir(playlists):
                shutil.copyfile(os.path.join(playlists, entry),
                                os.path.join(PLAYLIST_DIR, entry))

