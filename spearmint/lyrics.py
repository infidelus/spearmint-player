"""Lyrics: finding them online, reading them and saving them.

Lyrics come from LRCLIB (lrclib.net), a free database that often has
"synced" lyrics as well as plain ones. Synced lyrics have a time stamp on
each line, like this, so the words can follow the music:

    [00:12.34] Here come old flat top
    [00:16.02] He come grooving up slowly

This is called the LRC format. Spearmint shows such lyrics line by line in
time with the song.

In the music file itself, lyrics go in the usual place for each format
(the tag Puddletag and most players read). Synced lyrics can also be kept
in a .lrc file next to the track, which many players look for.
"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import mutagen

from spearmint import APP_WEBSITE, __version__

API = "https://lrclib.net/api/"
USER_AGENT = f"Spearmint/{__version__} ( {APP_WEBSITE} )"

TIMESTAMP = re.compile(r"\[(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)\]")


class LyricsError(Exception):
    """Something went wrong looking for lyrics; the message is suitable
    for showing to the user."""


# --------------------------------------------------------------------------
# Finding lyrics online
# --------------------------------------------------------------------------

# LRCLIB asks programs not to send requests too quickly; when they do, it
# answers "429 - too many requests". So requests are spaced out, and a 429
# (or a busy 503) is waited out and retried rather than given up on.
MIN_INTERVAL = 0.6          # seconds between requests
ATTEMPTS = 6
_lock = threading.Lock()
_last_request = 0.0


def _pause_before_request():
    global _last_request
    with _lock:
        wait = _last_request + MIN_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_request = time.monotonic()


def _get(path, on_wait=None, **params):
    url = API + path + "?" + urllib.parse.urlencode(
        {k: v for k, v in params.items() if v})
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(ATTEMPTS):
        _pause_before_request()
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            if error.code in (429, 503) and attempt < ATTEMPTS - 1:
                retry_after = (error.headers.get("Retry-After") or "").strip()
                pause = float(retry_after) if retry_after.isdigit() else 0
                # Wait longer each time: 2, 4, 8, 16, 32 seconds.
                seconds = min(max(pause, 2 ** (attempt + 1)), 60)
                if on_wait:
                    on_wait(seconds)
                time.sleep(seconds)
                continue
            if error.code in (429, 503):
                raise LyricsError(
                    "The lyrics service (lrclib.net) is busy at the moment. "
                    "Please try again in a few minutes.") from error
            raise LyricsError(f"The lyrics service replied with an error "
                              f"({error.code}).") from error
        except (urllib.error.URLError, OSError, ValueError) as error:
            if attempt < 2:
                time.sleep(2)
                continue
            raise LyricsError("Could not reach the lyrics service "
                              "(lrclib.net). Is the computer online?") \
                from error
    raise LyricsError("The lyrics service did not answer.")


def _result(found):
    return {
        "plain": (found.get("plainLyrics") or "").strip(),
        "synced": (found.get("syncedLyrics") or "").strip(),
        "instrumental": bool(found.get("instrumental")),
        "source": f"LRCLIB: {found.get('artistName', '')} – "
                  f"{found.get('trackName', '')}",
    }


def _has_lyrics(item):
    return bool(item.get("plainLyrics") or item.get("syncedLyrics"))


def _closest(items, duration, within):
    """The item nearest in length (synced lyrics preferred on a tie), or
    None if even that is more than 'within' seconds out."""
    if not items:
        return None
    if not duration:
        return items[0]
    best = min(items, key=lambda r: (abs((r.get("duration") or 0) -
                                         duration),
                                     not r.get("syncedLyrics")))
    if abs((best.get("duration") or 0) - duration) > within:
        return None
    return best


def find(artist, title, album="", duration=0, on_wait=None):
    """Look a song up. Returns a dict with 'plain', 'synced' (LRC text, or
    '') and 'instrumental', or None if nothing suitable was found.
    'on_wait(seconds)' is called if the service asks us to slow down.

    1. An exact match on artist, title, album and length.
    2. A search on artist and title, taking the nearest in length.
    3. A search on the title alone, for songs filed under someone else
       (a singer rather than the composer, say). Only the same title and
       a length within 3 seconds is accepted, to avoid a different song
       that happens to share the name.
    An entry marked "instrumental" is only reported if no lyrics turn up
    for another version."""
    if not artist or not title:
        return None
    seconds = int(round(duration or 0))
    instrumental = None
    if seconds > 0:
        found = _get("get", on_wait, artist_name=artist, track_name=title,
                     album_name=album, duration=seconds)
        if found and abs((found.get("duration") or 0) - duration) <= 15:
            if _has_lyrics(found):
                return _result(found)
            if found.get("instrumental"):
                instrumental = found

    results = _get("search", on_wait, artist_name=artist,
                   track_name=title) or []
    best = _closest([r for r in results if _has_lyrics(r)], duration, 15)
    if best:
        return _result(best)

    if seconds > 0:
        wanted = title.casefold().strip()
        results = _get("search", on_wait, q=title) or []
        same_title = [r for r in results if _has_lyrics(r) and
                      (r.get("trackName") or "").casefold().strip() == wanted]
        best = _closest(same_title, duration, 3)
        if best:
            return _result(best)

    return _result(instrumental) if instrumental else None


def search(artist="", title="", on_wait=None):
    """Search LRCLIB more loosely, for choosing by hand. With only a title
    (or only an artist), any matching field is searched. Returns a list of
    results like find() gives, each with 'artist', 'title', 'album' and
    'duration' too; results with lyrics come first."""
    artist, title = (artist or "").strip(), (title or "").strip()
    if not artist and not title:
        return []
    if artist and title:
        found = _get("search", on_wait, artist_name=artist, track_name=title)
    else:
        found = _get("search", on_wait, q=artist or title)
    results = []
    for item in found or []:
        result = _result(item)
        result.update({
            "artist": item.get("artistName") or "",
            "title": item.get("trackName") or "",
            "album": item.get("albumName") or "",
            "duration": item.get("duration") or 0,
        })
        results.append(result)
    results.sort(key=lambda r: (not (r["plain"] or r["synced"]),
                                not r["synced"]))
    return results


# --------------------------------------------------------------------------
# Synced (LRC) lyrics
# --------------------------------------------------------------------------

def is_synced(text):
    return bool(text) and len(TIMESTAMP.findall(text)) >= 3


def parse_lrc(text):
    """Turn LRC text into a sorted list of (seconds, line)."""
    lines = []
    for raw in (text or "").splitlines():
        stamps = TIMESTAMP.findall(raw)
        words = TIMESTAMP.sub("", raw).strip()
        for minutes, seconds in stamps:
            lines.append((int(minutes) * 60 + float(seconds.replace(":", ".")),
                          words))
    lines.sort(key=lambda pair: pair[0])
    return lines


def to_plain(text):
    """Synced lyrics with the time stamps (and LRC header lines) removed."""
    if not is_synced(text):
        return text
    out = []
    for raw in text.splitlines():
        if re.match(r"^\[[a-z]+:.*\]$", raw.strip(), re.IGNORECASE):
            continue                       # [ar:Artist] style headers
        out.append(TIMESTAMP.sub("", raw).strip())
    return "\n".join(out).strip()


def lrc_path(audio_path):
    return os.path.splitext(audio_path)[0] + ".lrc"


def read_lrc_file(audio_path):
    try:
        with open(lrc_path(audio_path), encoding="utf-8-sig") as handle:
            return handle.read().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def write_lrc_file(audio_path, text):
    path = lrc_path(audio_path)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        handle.write(text.strip() + "\n")
    os.replace(temp, path)
    return path


# --------------------------------------------------------------------------
# Lyrics inside music files
# --------------------------------------------------------------------------

def read_embedded(path):
    """The lyrics stored in a file, or ''."""
    try:
        audio = mutagen.File(path)
    except Exception:
        return ""
    if audio is None or audio.tags is None:
        return ""
    return read_from_tags(audio.tags)


def read_from_tags(tags):
    from mutagen.apev2 import APEv2
    from mutagen.asf import ASFTags
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4Tags
    from mutagen._vorbis import VComment

    if isinstance(tags, ID3):
        frames = tags.getall("USLT")
        # Prefer lyrics without a description (the main ones).
        frames.sort(key=lambda frame: bool(frame.desc))
        return frames[0].text.strip() if frames else ""
    if isinstance(tags, MP4Tags):
        values = tags.get("©lyr")
        return str(values[0]).strip() if values else ""
    names = {"lyrics", "unsyncedlyrics", "unsynced lyrics"} \
        if isinstance(tags, (VComment, APEv2)) else {"wm/lyrics"}
    if isinstance(tags, (VComment, APEv2, ASFTags)):
        for key in tags.keys():
            if str(key).lower() in names:
                value = tags[key]
                value = value[0] if isinstance(value, list) else value
                return str(getattr(value, "value", value)).strip()
    return ""


def write_to_tags(tags, text):
    """Replace the lyrics in a set of tags ('' removes them)."""
    from mutagen.apev2 import APEv2
    from mutagen.asf import ASFTags
    from mutagen.id3 import ID3, USLT
    from mutagen.mp4 import MP4Tags
    from mutagen._vorbis import VComment

    text = (text or "").strip()
    if isinstance(tags, ID3):
        for key in [k for k in tags.keys() if k.startswith("USLT")]:
            del tags[key]
        if text:
            tags.add(USLT(encoding=3, lang="eng", desc="", text=text))
    elif isinstance(tags, MP4Tags):
        tags.pop("©lyr", None)
        if text:
            tags["©lyr"] = [text]
    elif isinstance(tags, (VComment, APEv2)):
        for key in [k for k in tags.keys() if str(k).lower() in
                    ("lyrics", "unsyncedlyrics", "unsynced lyrics")]:
            del tags[key]
        if text:
            tags["LYRICS" if isinstance(tags, VComment) else "Lyrics"] = \
                [text] if isinstance(tags, VComment) else text
    elif isinstance(tags, ASFTags):
        if "WM/Lyrics" in tags:
            del tags["WM/Lyrics"]
        if text:
            tags["WM/Lyrics"] = [text]
    else:
        raise ValueError("Lyrics cannot be stored in this kind of file.")


def lyrics_for_display(path):
    """The best lyrics we have for a file: (text, synced?). A .lrc file
    next to the track wins if the embedded lyrics have no time stamps."""
    embedded = read_embedded(path)
    if is_synced(embedded):
        return embedded, True
    lrc = read_lrc_file(path)
    if is_synced(lrc):
        return lrc, True
    return embedded or lrc, False
