"""The music library: an SQLite database of every track in your music
folders, and a background scanner that keeps it up to date.

The first scan reads the tags of every file, which can take a few minutes
for a large collection. After that, only new or changed files are read, so
rescans are quick.
"""

import os
import sqlite3
import threading
import time

from gi.repository import GLib

from spearmint import tags
from spearmint.config import DATABASE_FILE

UNKNOWN_ARTIST = "Unknown Artist"
UNKNOWN_ALBUM = "Unknown Album"

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    id            INTEGER PRIMARY KEY,
    path          TEXT UNIQUE NOT NULL,
    mtime         REAL,
    size          INTEGER,
    title         TEXT,
    artist        TEXT,
    albumartist   TEXT,
    album         TEXT,
    browse_artist TEXT,
    tracknumber   INTEGER,
    discnumber    INTEGER,
    year          TEXT,
    genre         TEXT,
    duration      REAL,
    format        TEXT,
    bitrate       INTEGER,
    samplerate    INTEGER,
    added         REAL
);
CREATE INDEX IF NOT EXISTS tracks_browse_artist
    ON tracks (browse_artist COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS tracks_album
    ON tracks (album COLLATE NOCASE);
"""

# The columns handed to the user interface, in this order.
TRACK_FIELDS = (
    "id", "path", "title", "artist", "albumartist", "album", "tracknumber",
    "discnumber", "year", "genre", "duration", "format", "bitrate",
)
TRACK_SELECT = "SELECT " + ", ".join(TRACK_FIELDS) + " FROM tracks"

# Artists first, then albums in date order, then disc and track order.
TRACK_ORDER = (
    " ORDER BY browse_artist COLLATE NOCASE, year, album COLLATE NOCASE,"
    " discnumber, tracknumber, path"
)


def browse_artist_for(info):
    """The artist a track is filed under when browsing: the album artist if
    there is one (so compilations stay together), otherwise the artist."""
    return info.get("albumartist") or info.get("artist") or UNKNOWN_ARTIST


def connect(path=DATABASE_FILE):
    connection = sqlite3.connect(path, timeout=30)
    connection.row_factory = sqlite3.Row
    # WAL mode lets the window read while the scanner writes.
    connection.execute("PRAGMA journal_mode=WAL")
    connection.executescript(SCHEMA)
    return connection


def row_to_track(row):
    return {field: row[field] for field in TRACK_FIELDS}


def track_from_file(path):
    """Build a track dictionary for a file that is not in the library."""
    info = tags.read_tags(path)
    if info is None:
        return None
    info["id"] = 0
    info["path"] = path
    return info


def store_track(db, path, stat, info):
    """Add a track to the database, or update it if already there."""
    db.execute(
        """
        INSERT INTO tracks (path, mtime, size, title, artist, albumartist,
            album, browse_artist, tracknumber, discnumber, year, genre,
            duration, format, bitrate, samplerate, added)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(path) DO UPDATE SET
            mtime=excluded.mtime, size=excluded.size,
            title=excluded.title, artist=excluded.artist,
            albumartist=excluded.albumartist, album=excluded.album,
            browse_artist=excluded.browse_artist,
            tracknumber=excluded.tracknumber,
            discnumber=excluded.discnumber, year=excluded.year,
            genre=excluded.genre, duration=excluded.duration,
            format=excluded.format, bitrate=excluded.bitrate,
            samplerate=excluded.samplerate
        """,
        (
            path, stat.st_mtime, stat.st_size, info["title"],
            info["artist"], info["albumartist"], info["album"],
            browse_artist_for(info), info["tracknumber"],
            info["discnumber"], info["year"], info["genre"],
            info["duration"], info["format"], info["bitrate"],
            info["samplerate"], time.time(),
        ),
    )


def expand_paths(paths):
    """Turn files, folders and playlists into a list of music files, in
    order. Folders are searched (with their subfolders) in name order;
    .m3u and .m3u8 playlists give the files they list."""
    files = []
    for path in paths:
        if os.path.isdir(path):
            for root, dirs, names in os.walk(path):
                dirs[:] = sorted((d for d in dirs if not d.startswith(".")),
                                 key=str.casefold)
                files.extend(os.path.join(root, name)
                             for name in sorted(names, key=str.casefold)
                             if tags.is_audio_file(name))
        elif path.lower().endswith((".m3u", ".m3u8")):
            files.extend(_playlist_entries(path))
        elif tags.is_audio_file(path) and os.path.isfile(path):
            files.append(path)
    return list(dict.fromkeys(files))         # each file once


def _playlist_entries(path):
    folder = os.path.dirname(path)
    entries = []
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("file://"):
                    from urllib.parse import unquote, urlparse
                    line = unquote(urlparse(line).path)
                elif not os.path.isabs(line):
                    line = os.path.normpath(os.path.join(folder, line))
                if tags.is_audio_file(line) and os.path.isfile(line):
                    entries.append(line)
    except OSError:
        pass
    return entries


class Library:
    """Read access to the library for the user interface."""

    def __init__(self):
        self.db = connect()

    # ---- helpers for searching ----------------------------------------

    @staticmethod
    def _search_clause(search):
        """Every word typed must appear in the title, artist, album artist
        or album."""
        clauses, params = [], []
        for word in (search or "").split():
            clauses.append(
                "(title LIKE ? OR artist LIKE ? OR albumartist LIKE ?"
                " OR album LIKE ?)"
            )
            params.extend([f"%{word}%"] * 4)
        return clauses, params

    def _filters(self, artist=None, album=None, search=None):
        clauses, params = self._search_clause(search)
        if artist is not None:
            clauses.append("browse_artist = ? COLLATE NOCASE")
            params.append(artist)
        if album is not None:
            album_artist, album_name = album
            clauses.append("browse_artist = ? COLLATE NOCASE")
            clauses.append("IFNULL(album, '') = ? COLLATE NOCASE")
            params.extend([album_artist, album_name])
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        return where, params

    # ---- queries -------------------------------------------------------

    def track_count(self):
        return self.db.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]

    def artists(self, search=None):
        """A list of (artist, number of tracks)."""
        where, params = self._filters(search=search)
        rows = self.db.execute(
            "SELECT browse_artist, COUNT(*) FROM tracks" + where +
            " GROUP BY browse_artist COLLATE NOCASE"
            " ORDER BY browse_artist COLLATE NOCASE",
            params,
        )
        return [(row[0], row[1]) for row in rows]

    def albums(self, artist=None, search=None):
        """A list of (album artist, album, year, number of tracks)."""
        where, params = self._filters(artist=artist, search=search)
        # Albums with no name go at the end rather than the top.
        order = "IFNULL(album, '') = '', "
        order += "MIN(year), album COLLATE NOCASE" if artist else \
            "album COLLATE NOCASE, browse_artist COLLATE NOCASE"
        rows = self.db.execute(
            "SELECT browse_artist, IFNULL(album, ''), MIN(year), COUNT(*)"
            " FROM tracks" + where +
            " GROUP BY browse_artist COLLATE NOCASE, album COLLATE NOCASE"
            " ORDER BY " + order,
            params,
        )
        return [(row[0], row[1], row[2] or "", row[3]) for row in rows]

    def tracks(self, artist=None, album=None, search=None):
        where, params = self._filters(artist, album, search)
        rows = self.db.execute(TRACK_SELECT + where + TRACK_ORDER, params)
        return [row_to_track(row) for row in rows]

    def genres(self):
        rows = self.db.execute(
            "SELECT DISTINCT genre FROM tracks WHERE IFNULL(genre, '') != ''"
            " ORDER BY genre COLLATE NOCASE")
        return [row[0] for row in rows]

    def refresh_files(self, paths):
        """Re-read the tags of some files (after editing them) and update
        the database. Files outside the library are ignored."""
        known = set()
        for start in range(0, len(paths), 500):
            chunk = list(paths)[start:start + 500]
            marks = ",".join("?" * len(chunk))
            known.update(row[0] for row in self.db.execute(
                f"SELECT path FROM tracks WHERE path IN ({marks})", chunk))
        for path in paths:
            if path not in known:
                continue
            info = tags.read_tags(path)
            if info is None:
                continue
            try:
                stat = os.stat(path)
            except OSError:
                continue
            store_track(self.db, path, stat, info)
        self.db.commit()

    def rename_paths(self, moved):
        """Update the database after files or folders have been renamed.
        'moved' maps old paths (files or folders) to new ones."""
        from spearmint.renamer import map_path
        updates = []
        for track_id, path in self.db.execute("SELECT id, path FROM tracks"):
            new_path = map_path(path, moved)
            if new_path != path:
                updates.append((new_path, track_id))
        # Two steps, so files that swapped names never clash on the way.
        self.db.executemany(
            "UPDATE tracks SET path = '~renaming~' || id WHERE id = ?",
            [(track_id,) for _path, track_id in updates])
        self.db.executemany("UPDATE tracks SET path = ? WHERE id = ?",
                            updates)
        self.db.commit()
        return len(updates)

    def albums_needing_tags(self, paths=None):
        """Albums (folders) whose tracks are missing basic tags.

        Looks at the given files, or the whole library. Returns a list of
        (folder, [track dicts], [what is missing]) sorted by folder."""
        if paths is None:
            rows = self.db.execute(TRACK_SELECT)
            tracks = [row_to_track(row) for row in rows]
        else:
            tracks = self.tracks_by_paths(paths)
        folders = {}
        for track in tracks:
            folders.setdefault(os.path.dirname(track["path"]), []).append(
                track)
        result = []
        for folder, members in sorted(folders.items()):
            missing = []
            if any(not t["album"] for t in members):
                missing.append("album")
            if any(not t["artist"] for t in members):
                missing.append("artist")
            # With no title tag, the library shows the file name instead.
            if any(t["title"] == os.path.splitext(
                    os.path.basename(t["path"]))[0] for t in members):
                missing.append("titles")
            if len(members) > 1 and any(not t["tracknumber"]
                                        for t in members):
                missing.append("track numbers")
            if missing:
                members.sort(key=lambda t: (t["discnumber"] or 0,
                                            t["tracknumber"] or 0,
                                            t["path"]))
                result.append((folder, members, missing))
        return result

    def tracks_by_paths(self, paths):
        """Look tracks up by file path, keeping the order given. Files that
        are not in the library are read from disk; missing files are
        skipped."""
        found = {}
        paths = list(paths)
        # SQLite limits how many parameters one query may have.
        for start in range(0, len(paths), 500):
            chunk = paths[start:start + 500]
            marks = ",".join("?" * len(chunk))
            for row in self.db.execute(
                    TRACK_SELECT + f" WHERE path IN ({marks})", chunk):
                found[row["path"]] = row_to_track(row)
        result = []
        for path in paths:
            track = found.get(path)
            if track is None and os.path.exists(path):
                track = track_from_file(path)
            if track is not None:
                result.append(track)
        return result


class Scanner(threading.Thread):
    """Walks the music folders in the background and updates the database.

    'on_progress(done, total)' and 'on_finished(summary)' are called on the
    main (GTK) thread.
    """

    BATCH_SIZE = 200

    def __init__(self, folders, on_progress, on_finished):
        super().__init__(daemon=True)
        self.folders = [os.path.realpath(f) for f in folders]
        self.on_progress = on_progress
        self.on_finished = on_finished
        self.cancelled = False

    def cancel(self):
        self.cancelled = True

    def _report(self, done, total):
        GLib.idle_add(self.on_progress, done, total)

    def run(self):
        summary = {"added": 0, "updated": 0, "removed": 0, "failed": 0,
                   "added_paths": [], "removed_paths": [],
                   "skipped_folders": [], "bad_names": []}
        try:
            self._scan(summary)
        except Exception as error:      # never let the thread die silently
            summary["error"] = str(error)
        summary["cancelled"] = self.cancelled
        GLib.idle_add(self.on_finished, summary)

    def _scan(self, summary):
        db = connect()

        # 1. Find every audio file. A folder that is missing or empty (for
        #    example an unplugged USB drive) is left alone, so its tracks
        #    are not wiped from the library.
        found = []
        usable_folders = []
        for folder in self.folders:
            files = []
            for root, dirs, names in os.walk(folder):
                if self.cancelled:
                    return
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for name in names:
                    if not tags.is_audio_file(name):
                        continue
                    path = os.path.join(root, name)
                    try:
                        path.encode()
                    except UnicodeEncodeError:
                        # A name that is not valid text (from an old or
                        # foreign system) cannot be stored in the library.
                        summary["bad_names"].append(path)
                        continue
                    files.append(path)
            if files:
                usable_folders.append(folder)
                found.extend(files)
            else:
                summary["skipped_folders"].append(folder)

        # 2. Compare with what is already known.
        known = {
            row["path"]: (row["mtime"], row["size"])
            for row in db.execute("SELECT path, mtime, size FROM tracks")
        }
        total = len(found)
        self._report(0, total)

        pending = 0
        last_report = time.monotonic()
        for done, path in enumerate(found, start=1):
            if self.cancelled:
                break
            try:
                stat = os.stat(path)
            except OSError:
                continue
            previous = known.get(path)
            if previous and previous[0] == stat.st_mtime and \
                    previous[1] == stat.st_size:
                continue

            info = tags.read_tags(path)
            if info is None:
                summary["failed"] += 1
                continue
            store_track(db, path, stat, info)
            summary["updated" if previous else "added"] += 1
            if not previous:
                summary["added_paths"].append(path)
            pending += 1
            if pending >= self.BATCH_SIZE:
                db.commit()
                pending = 0
            if time.monotonic() - last_report > 0.25:
                self._report(done, total)
                last_report = time.monotonic()
        db.commit()
        self._report(total, total)

        if self.cancelled:
            db.close()
            return

        # 3. Remove tracks whose files have gone, but only inside folders
        #    that were actually reachable, plus anything from folders that
        #    are no longer in the list at all.
        found_set = set(found)
        skipped = tuple(f.rstrip(os.sep) + os.sep
                        for f in summary["skipped_folders"])
        doomed = [
            path for path in known
            if path not in found_set and not path.startswith(skipped)
        ]
        for start in range(0, len(doomed), 500):
            chunk = doomed[start:start + 500]
            db.execute(
                f"DELETE FROM tracks WHERE path IN ({','.join('?' * len(chunk))})",
                chunk,
            )
        summary["removed"] = len(doomed)
        summary["removed_paths"] = doomed
        db.commit()
        db.close()
