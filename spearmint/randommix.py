"""Random Mix: an endless queue of random tracks from the library.

The queue starts with a handful of random tracks, and more are added as
you get near the end, so the music never runs out. Tracks that have been
played a while ago are tidied away from the top of the queue.

Some music can be left out:

* Christmas music, found by words in a track's title, album or genre
  ("Christmas", "Jingle", "Silent Night" and so on). This can be allowed
  back in during December. Tracks the words catch by mistake (a B-side
  on a Christmas single, say) can be marked as not Christmas music.
* Artists, albums, tracks and folders you choose (right-click them and
  choose "Leave Out of Random Mix").
"""

import datetime
import os
import random
import re
import threading

from spearmint.library import TRACK_SELECT, row_to_track

# How many tracks to have waiting after the one that is playing. When
# fewer than TOP_UP_BELOW are left, the queue is filled up to MIX_AHEAD.
MIX_AHEAD = 20
TOP_UP_BELOW = 5
# How many played tracks to keep above the playing one.
KEEP_PLAYED = 10

# Words and phrases that mark Christmas music. They are matched as whole
# words (so "Noel" does not match "Noelle"), without regard to capitals.
# The artist is not checked, so Noel Gallagher and Snow Patrol are safe.
CHRISTMAS_WORDS = [
    "Christmas", "Christmastime", "Xmas", "X-Mas", "Noel", "Noël", "Yule", "Yuletide",
    "Santa Claus", "Santa Baby", "Jingle", "Sleigh", "Mistletoe",
    "Rudolph", "Frosty", "Silent Night", "Little Drummer Boy",
    "Feliz Navidad", "Winter Wonderland", "Let It Snow", "Deck the Halls",
    "Away in a Manger", "O Holy Night", "Herald Angels",
    "Holly and the Ivy", "Nativity", "Carols", "Navidad",
]


def words_pattern(words):
    """A regular expression matching any of the words or phrases, as whole
    words. Returns None if there are none."""
    parts = []
    for word in words:
        word = word.strip()
        if word:
            # Spaces in a phrase match any run of spaces or hyphens.
            pieces = [re.escape(piece) for piece in re.split(r"[\s]+", word)]
            parts.append(r"[\s-]+".join(pieces))
    if not parts:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + r")(?!\w)",
                      re.IGNORECASE)


def parse_words(text):
    """Words typed in the Preferences, separated by commas or new lines."""
    return [word.strip() for word in re.split(r"[,\n]", text or "")
            if word.strip()]


def describe_exclusion(item):
    """A short description of one 'left out' entry, for the Preferences."""
    kind = item.get("kind")
    if kind == "artist":
        return f"Artist: {item.get('artist')}"
    if kind == "album":
        return f"Album: {item.get('album')} – {item.get('artist')}"
    if kind == "folder":
        return f"Folder: {item.get('path')}"
    title = item.get("title") or os.path.basename(item.get("path", ""))
    return f"Track: {title}" + (
        f" – {item['artist']}" if item.get("artist") else "")


class Exclusions:
    """Decides which tracks the random mix leaves out, from the settings:

    mix_skip_christmas      leave out Christmas music
    mix_christmas_december  ...except in December
    mix_christmas_words     the words that mark it
    mix_not_christmas       paths of tracks the words catch by mistake
    mix_excluded            a list of {"kind": "artist" | "album" |
                            "track" | "folder", ...} always left out

    'any_month' ignores "except in December", for listing what would be
    left out the rest of the year.
    """

    def __init__(self, settings, today=None, any_month=False):
        today = today or datetime.date.today()
        skip = bool(settings.get("mix_skip_christmas"))
        if skip and not any_month and \
                settings.get("mix_christmas_december") and today.month == 12:
            skip = False
        words = settings.get("mix_christmas_words")
        if words is None:
            words = CHRISTMAS_WORDS
        self.christmas = words_pattern(words) if skip else None
        self.not_christmas = set(settings.get("mix_not_christmas") or [])
        self.artists, self.albums = set(), set()
        self.paths, self.folders = set(), []
        for item in settings.get("mix_excluded") or []:
            kind = item.get("kind")
            if kind == "artist":
                self.artists.add(_key(item.get("artist")))
            elif kind == "album":
                self.albums.add((_key(item.get("artist")),
                                 _key(item.get("album"))))
            elif kind == "track":
                self.paths.add(item.get("path"))
            elif kind == "folder" and item.get("path"):
                self.folders.append(item["path"].rstrip("/") + "/")

    def reason(self, track):
        """Why a track is left out ("Christmas" or "Chosen"), or None."""
        if track["path"] in self.paths or \
                any(track["path"].startswith(f) for f in self.folders):
            return "Chosen"
        artist = _key(track.get("albumartist") or track.get("artist"))
        if self.artists and (artist in self.artists or
                             _key(track.get("artist")) in self.artists):
            return "Chosen"
        if self.albums and (artist, _key(track.get("album"))) in self.albums:
            return "Chosen"
        if self.sounds_like_christmas(track):
            return "Kept" if track["path"] in self.not_christmas \
                else "Christmas"
        return None

    def sounds_like_christmas(self, track):
        """True if the Christmas words are in the title, album or genre."""
        if self.christmas is None:
            return False
        return any(self.christmas.search(track.get(field) or "")
                   for field in ("title", "album", "genre"))


def _key(text):
    return (text or "").strip().casefold()


def all_tracks(library):
    return [row_to_track(row) for row in library.db.execute(TRACK_SELECT)]


def is_left_out(reason):
    """reason() also reports "Kept": Christmas words, but marked as not
    Christmas music, so it stays in the mix."""
    return reason in ("Chosen", "Christmas")


def left_out(library, settings):
    """Every track the Christmas words catch, or that you chose to leave
    out, as (track, reason). Listed whatever the month, so the list can be
    checked before December too."""
    exclusions = Exclusions(settings, any_month=True)
    result = []
    for track in all_tracks(library):
        reason = exclusions.reason(track)
        if reason:
            result.append((track, reason))
    return result


def forget_removed(settings, removed, folders):
    """Tidy Random Mix's choices after tracks have left the library (a
    music folder was taken off the list, or files were deleted): forget
    those tracks, and any left-out folder outside the music folders."""
    removed = set(removed)
    roots = tuple(folder.rstrip("/") + "/" for folder in folders)
    excluded = []
    for item in settings.get("mix_excluded") or []:
        kind, path = item.get("kind"), item.get("path") or ""
        if kind == "track" and path in removed:
            continue
        if kind == "folder" and not (path.rstrip("/") + "/").startswith(
                roots):
            continue
        excluded.append(item)
    settings.set("mix_excluded", excluded)
    settings.set("mix_not_christmas", [
        path for path in settings.get("mix_not_christmas") or []
        if path not in removed])


def follow_moved_files(settings, map_path):
    """Keep track choices pointing at files that have been renamed."""
    excluded = []
    for item in settings.get("mix_excluded") or []:
        if item.get("kind") == "track":
            item = dict(item, path=map_path(item["path"]))
        excluded.append(item)
    settings.set("mix_excluded", excluded)
    settings.set("mix_not_christmas", [
        map_path(path) for path in settings.get("mix_not_christmas") or []])


def offline_prefixes(folders, wait=2.0):
    """The music folders that cannot be read, or have nothing in them, as
    path prefixes. A network share that is switched off may make reading
    it hang, so each check gives up after 'wait' seconds (and counts the
    folder as unreachable)."""
    prefixes = []
    for folder in folders:
        answer = {}

        def look(folder=folder, answer=answer):
            try:
                answer["real"] = os.path.realpath(folder)
                with os.scandir(folder) as entries:
                    answer["ok"] = any(True for _ in entries)
            except OSError:
                answer["ok"] = False
        worker = threading.Thread(target=look, daemon=True)
        worker.start()
        worker.join(wait)
        if not answer.get("ok"):
            for path in (folder, answer.get("real")):
                if path:
                    prefixes.append(path.rstrip("/") + "/")
    return tuple(prefixes)


class RandomMix:
    """Chooses the tracks. Tracks are drawn from a shuffled 'deck' so the
    same track does not come round again until most of the library has
    been played. Tracks in a music folder that cannot be reached (a
    network share that is switched off, an unplugged drive) are passed
    over until it is back."""

    def __init__(self, library, settings):
        self.library = library
        self.settings = settings
        self._recent = []              # paths chosen lately, oldest first

    def counts(self):
        """(tracks the mix can choose from, tracks in the library)."""
        exclusions = Exclusions(self.settings)
        tracks = all_tracks(self.library)
        allowed = sum(1 for t in tracks
                      if not is_left_out(exclusions.reason(t)))
        return allowed, len(tracks)

    def choose(self, count, avoid=(), last_artist=None):
        """Choose up to 'count' random tracks, avoiding the paths in
        'avoid' (those already in the queue) and, where possible, the
        same artist twice in a row."""
        exclusions = Exclusions(self.settings)
        avoid = set(avoid)
        offline = offline_prefixes(self.settings.get("music_folders") or [])
        candidates = [t for t in all_tracks(self.library)
                      if t["path"] not in avoid and
                      not (offline and t["path"].startswith(offline)) and
                      not is_left_out(exclusions.reason(t))]
        if not candidates:
            return []
        # Keep away from recently chosen tracks while there are enough
        # others: forget the oldest once half the choices are recent.
        limit = max(0, len(candidates) // 2)
        del self._recent[:max(0, len(self._recent) - limit)]
        recent = set(self._recent)
        fresh = [t for t in candidates if t["path"] not in recent]
        if len(fresh) < count:
            fresh = candidates
        random.shuffle(fresh)

        chosen, held_back = [], []
        artist = _key(last_artist)
        for track in fresh:
            if len(chosen) == count:
                break
            this_artist = _key(track.get("artist"))
            if this_artist and this_artist == artist:
                held_back.append(track)
                continue
            chosen.append(track)
            artist = this_artist
        # Not enough different artists: use what was held back.
        chosen += held_back[:count - len(chosen)]
        self._recent += [t["path"] for t in chosen]
        return chosen
