"""Looking up albums on MusicBrainz, and covers on the Cover Art Archive.

MusicBrainz (musicbrainz.org) is a free, community-run database of music
releases. Its rules for programs like Spearmint are:

* say who you are (the User-Agent below), and
* make no more than one request per second.

Spearmint keeps to both. When MusicBrainz is busy it answers "503 - try
again shortly", so requests are retried a few times with a pause.

These functions block while they wait for the network, so the window
calls them from a background thread.
"""

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from spearmint import APP_WEBSITE, __version__

API = "https://musicbrainz.org/ws/2/"
COVER_ART = "https://coverartarchive.org/"
USER_AGENT = f"Spearmint/{__version__} ( {APP_WEBSITE} )"
RELEASE_PAGE = "https://musicbrainz.org/release/"

_lock = threading.Lock()
_last_request = 0.0
MIN_INTERVAL = 1.1        # seconds between requests to MusicBrainz
ATTEMPTS = 6


class MusicBrainzError(Exception):
    """Something went wrong talking to MusicBrainz; the message is
    suitable for showing to the user."""


def _fetch(url, accept="application/json", pace=True):
    """Download a URL, keeping to the rate limit and retrying when busy."""
    global _last_request
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    for attempt in range(ATTEMPTS):
        if pace:
            with _lock:
                wait = _last_request + MIN_INTERVAL - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                _last_request = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            if error.code in (429, 503) and attempt < ATTEMPTS - 1:
                retry_after = error.headers.get("Retry-After") or ""
                pause = float(retry_after) if retry_after.isdigit() else 0
                time.sleep(max(pause, 1.5 * (attempt + 1)))
                continue
            if error.code in (429, 503):
                raise MusicBrainzError(
                    "MusicBrainz is busy at the moment. Please try again "
                    "in a minute.") from error
            raise MusicBrainzError(
                f"MusicBrainz replied with an error ({error.code}).") \
                from error
        except (urllib.error.URLError, OSError) as error:
            if attempt < 2:
                time.sleep(2)
                continue
            raise MusicBrainzError(
                "Could not reach MusicBrainz. Is the computer online?") \
                from error
    raise MusicBrainzError("MusicBrainz did not answer.")


def _get(path, **params):
    params["fmt"] = "json"
    url = API + path + "?" + urllib.parse.urlencode(params)
    data = _fetch(url)
    if data is None:
        return None
    try:
        return json.loads(data)
    except ValueError as error:
        raise MusicBrainzError("MusicBrainz sent something unexpected.") \
            from error


def _quote(text):
    """Make text safe inside a MusicBrainz search."""
    special = '+-&|!(){}[]^"~*?:\\/'
    return "".join("\\" + c if c in special else c for c in text)


def credit_name(credits):
    """'Simon & Garfunkel', 'Artist feat. Other' from an artist credit."""
    return "".join(credit.get("name", "") + credit.get("joinphrase", "")
                   for credit in credits or []).strip()


# --------------------------------------------------------------------------
# Searching
# --------------------------------------------------------------------------

def search_releases(barcode=None, artist=None, album=None, track_count=0,
                    limit=25):
    """Search for releases, best matches first. Each result is a dict with
    id, title, artist, date, country, formats, tracks, label, catno,
    barcode, status and score."""
    barcode = "".join(ch for ch in (barcode or "") if ch.isdigit())
    if barcode:
        query = f"barcode:{barcode}"
    else:
        terms = []
        if album:
            terms.append(f'release:"{_quote(album)}"')
        if artist:
            terms.append(f'artist:"{_quote(artist)}"')
        if not terms:
            raise MusicBrainzError("Type a barcode, or an artist and album.")
        query = " AND ".join(terms)
    data = _get("release/", query=query, limit=limit) or {}
    results = []
    for release in data.get("releases", []):
        media = release.get("media") or []
        formats = _format_summary(media)
        labels = release.get("label-info") or []
        label = labels[0].get("label", {}).get("name", "") if labels else ""
        catno = labels[0].get("catalog-number", "") if labels else ""
        results.append({
            "id": release["id"],
            "title": release.get("title", ""),
            "artist": credit_name(release.get("artist-credit")),
            "date": release.get("date", ""),
            "country": release.get("country", ""),
            "formats": formats,
            "tracks": release.get("track-count") or
            sum(m.get("track-count", 0) for m in media),
            "label": label,
            "catno": catno,
            "barcode": release.get("barcode") or "",
            "status": release.get("status", ""),
            "score": int(release.get("score") or 0),
        })
    # Releases with the same number of tracks as your files come first.
    if track_count:
        results.sort(key=lambda r: (r["tracks"] != track_count, -r["score"]))
    return results


def _format_summary(media):
    """'CD', '2×CD', 'Digital Media', 'CD + DVD'..."""
    counts = {}
    for medium in media:
        name = medium.get("format") or "Unknown"
        counts[name] = counts.get(name, 0) + 1
    return " + ".join(f"{n}×{name}" if n > 1 else name
                      for name, n in counts.items())


# --------------------------------------------------------------------------
# One release in detail
# --------------------------------------------------------------------------

def get_release(release_id):
    """The full details of a release, including every track."""
    data = _get(f"release/{release_id}",
                inc="recordings artist-credits labels release-groups")
    if data is None:
        raise MusicBrainzError("That release is no longer on MusicBrainz.")
    album_artist = credit_name(data.get("artist-credit"))
    media = []
    for medium in data.get("media") or []:
        tracks = []
        for track in medium.get("tracks") or []:
            tracks.append({
                "position": int(track.get("position") or 0),
                "title": track.get("title", ""),
                "artist": credit_name(track.get("artist-credit")) or
                album_artist,
                "length": (track.get("length") or 0) / 1000,
            })
        media.append({"position": int(medium.get("position") or 1),
                      "format": medium.get("format") or "",
                      "tracks": tracks})
    group = data.get("release-group") or {}
    return {
        "id": data["id"],
        "title": data.get("title", ""),
        "artist": album_artist,
        "date": data.get("date", ""),
        "original_date": group.get("first-release-date", ""),
        "group_id": group.get("id", ""),
        "media": media,
    }


def cover_art(release_id, group_id=None, size=1200):
    """The front cover image (bytes) from the Cover Art Archive, or None.
    Falls back to the release group's cover if this release has none."""
    for kind, ident in (("release", release_id),
                        ("release-group", group_id)):
        if not ident:
            continue
        data = _fetch(f"{COVER_ART}{kind}/{ident}/front-{size}",
                      accept="image/*", pace=False)
        if data:
            return data
    return None


# --------------------------------------------------------------------------
# Matching your files to a release's tracks
# --------------------------------------------------------------------------

def match_tracks(files, release):
    """Pair each file with a track of the release.

    'files' is a list of (path, editable tags). Files are matched on their
    disc and track numbers when those fit the release; otherwise, if the
    number of files equals the number of tracks, in order. Returns a list
    of (path, track or None, disc number, total tracks on that disc)."""
    media = release["media"]
    lookup = {}
    for medium in media:
        for track in medium["tracks"]:
            lookup[(medium["position"], track["position"])] = \
                (track, medium)
    all_tracks = [(track, medium) for medium in media
                  for track in medium["tracks"]]

    def numbers(editable):
        disc = editable.get("discnumber") or "1"
        track = editable.get("tracknumber") or ""
        return (int(disc) if disc.isdigit() else 1,
                int(track) if track.isdigit() else 0)

    by_number = [lookup.get(numbers(editable)) for _path, editable in files]
    numbered_ok = all(by_number) and \
        len({id(m[0]) for m in by_number}) == len(files)

    if numbered_ok:
        chosen = by_number
    elif len(files) == len(all_tracks):
        ordered = sorted(range(len(files)), key=lambda i: (
            numbers(files[i][1]), files[i][0]))
        chosen = [None] * len(files)
        for slot, index in enumerate(ordered):
            chosen[index] = all_tracks[slot]
    else:
        chosen = by_number      # match what we can; the rest stay as they are

    result = []
    for (path, _editable), pair in zip(files, chosen):
        if pair is None:
            result.append((path, None, 0, 0))
        else:
            track, medium = pair
            result.append((path, track, medium["position"],
                           len(medium["tracks"])))
    return result


def tag_changes(files, release, matches):
    """The tag changes using a release would make, in the same form as the
    tag editor: {path: {field: (old, new)}}."""
    year = (release.get("date") or "")[:4]
    disc_total = str(len(release["media"]))
    originals = dict(files)
    changes = {}
    for path, track, disc, tracks_on_disc in matches:
        if track is None:
            continue
        new = {
            "title": track["title"],
            "artist": track["artist"],
            "albumartist": release["artist"],
            "album": release["title"],
            "year": year,
            "tracknumber": str(track["position"]),
            "tracktotal": str(tracks_on_disc),
            "discnumber": str(disc),
            "disctotal": disc_total,
        }
        old = originals[path]
        different = {field: (old.get(field, ""), value)
                     for field, value in new.items()
                     if value and value != old.get(field, "")}
        if different:
            changes[path] = different
    return changes
