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
import os
import re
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
            "disc_tracks": [m.get("track-count", 0) for m in media],
            "label": label,
            "catno": catno,
            "barcode": release.get("barcode") or "",
            "status": release.get("status", ""),
            "score": int(release.get("score") or 0),
        })
    # Releases with the same number of tracks as your files come first,
    # then sets with a disc that has.
    if track_count:
        results.sort(key=lambda r: (
            r["tracks"] != track_count,
            track_count not in r["disc_tracks"], -r["score"]))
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

RELEASE_INCLUDES = ("recordings artist-credits labels isrcs release-groups "
                    "ratings artist-rels recording-level-rels work-rels "
                    "work-level-rels")

# How MusicBrainz relationship types become credit fields
ROLE_FIELDS = {
    "producer": "producer",
    "engineer": "engineer", "audio": "engineer", "sound": "engineer",
    "recording": "engineer", "mastering": "engineer", "balance": "engineer",
    "mix": "mixer",
    "arranger": "arranger", "instrument arranger": "arranger",
    "vocal arranger": "arranger", "orchestrator": "arranger",
    "conductor": "conductor",
    "remixer": "remixer",
    "lyricist": "lyricist",
}
WORK_ROLE_FIELDS = {"composer": "composer", "lyricist": "lyricist",
                    "writer": "composer", "librettist": "lyricist"}


def _ids(credits):
    return [c["artist"]["id"] for c in credits or [] if c.get("artist")]


def _add(values, field, item):
    if item and item not in values.setdefault(field, []):
        values[field].append(item)


def _credits(recording):
    """Producer, engineer, performers, composer… for one recording."""
    values = {}
    for relation in recording.get("relations") or []:
        kind = relation.get("type", "")
        attributes = ", ".join(relation.get("attributes") or [])
        if relation.get("target-type") == "artist":
            name = (relation.get("artist") or {}).get("name", "")
            if kind in ROLE_FIELDS:
                _add(values, ROLE_FIELDS[kind], name)
            elif kind in ("instrument", "vocal", "performer",
                          "performing orchestra"):
                role = attributes or {"vocal": "vocals",
                                      "performing orchestra": "orchestra"
                                      }.get(kind, "")
                _add(values, "performer",
                     f"{name} ({role})" if role else name)
        elif relation.get("target-type") == "work":
            work = relation.get("work") or {}
            for work_relation in work.get("relations") or []:
                field = WORK_ROLE_FIELDS.get(work_relation.get("type"))
                if field and work_relation.get("target-type") == "artist":
                    _add(values, field,
                         (work_relation.get("artist") or {}).get("name"))
    return values


def get_release(release_id):
    """The full details of a release, including every track."""
    data = _get(f"release/{release_id}", inc=RELEASE_INCLUDES)
    if data is None:
        raise MusicBrainzError("That release is no longer on MusicBrainz.")
    album_artist = credit_name(data.get("artist-credit"))
    labels = data.get("label-info") or []
    group = data.get("release-group") or {}
    release_type = [t.lower() for t in
                    [group.get("primary-type")] +
                    (group.get("secondary-types") or []) if t]
    media = []
    for medium in data.get("media") or []:
        tracks = []
        for track in medium.get("tracks") or []:
            recording = track.get("recording") or {}
            credits = track.get("artist-credit") or \
                recording.get("artist-credit") or data.get("artist-credit")
            rating = (recording.get("rating") or {}).get("value")
            tracks.append({
                "position": int(track.get("position") or 0),
                "number": track.get("number", ""),
                "title": track.get("title", ""),
                "artist": credit_name(credits) or album_artist,
                "artist_ids": _ids(credits),
                "length": (track.get("length") or 0) / 1000,
                "track_id": track.get("id", ""),
                "recording_id": recording.get("id", ""),
                "isrcs": recording.get("isrcs") or [],
                "disambiguation": recording.get("disambiguation", ""),
                "first_release_date": recording.get("first-release-date",
                                                    ""),
                "rating": "" if rating is None else str(rating),
                "credits": _credits(recording),
            })
        media.append({"position": int(medium.get("position") or 1),
                      "format": medium.get("format") or "",
                      "id": medium.get("id", ""),
                      "tracks": tracks})
    return {
        "id": data["id"],
        "title": data.get("title", ""),
        "disambiguation": data.get("disambiguation", ""),
        "artist": album_artist,
        "artist_ids": _ids(data.get("artist-credit")),
        "date": data.get("date", ""),
        "original_date": group.get("first-release-date", ""),
        "group_id": group.get("id", ""),
        "release_type": release_type,
        "country": data.get("country", ""),
        "status": (data.get("status") or "").lower(),
        "packaging": data.get("packaging") or "",
        "barcode": data.get("barcode") or "",
        "asin": data.get("asin") or "",
        "quality": data.get("quality") or "",
        "labels": list(dict.fromkeys(
            (l.get("label") or {}).get("name", "") for l in labels
            if l.get("label"))),
        "label_ids": list(dict.fromkeys(
            (l.get("label") or {}).get("id", "") for l in labels
            if l.get("label"))),
        "catalogue_numbers": list(dict.fromkeys(
            l.get("catalog-number") for l in labels
            if l.get("catalog-number"))),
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

WHOLE_SET = 0           # match_tracks: every disc, not just one of them


def _numbers(editable):
    """A file's (disc, track) numbers; 0 for any it does not have."""
    disc = editable.get("discnumber") or ""
    track = editable.get("tracknumber") or ""
    return (int(disc) if disc.isdigit() else 0,
            int(track) if track.isdigit() else 0)


def _fits_one_disc(files, medium):
    """True if every file has its own track number, all on this disc."""
    wanted = [_numbers(editable)[1] for _path, editable in files]
    positions = {track["position"] for track in medium["tracks"]}
    return len(set(wanted)) == len(files) and positions.issuperset(wanted)


def _match_one_disc(files, medium):
    """Pair files with the tracks of one disc: by track number, or in
    order if the numbers do not fit but there are as many files as tracks.
    Returns a list of tracks (None where there is no match)."""
    tracks = medium["tracks"]
    if not _fits_one_disc(files, medium) and len(files) == len(tracks):
        ordered = sorted(range(len(files)), key=lambda i: (
            _numbers(files[i][1])[1], files[i][0]))
        chosen = [None] * len(files)
        for track, index in zip(tracks, ordered):
            chosen[index] = track
        return chosen
    by_position = {track["position"]: track for track in tracks}
    return [by_position.get(_numbers(editable)[1])
            for _path, editable in files]


def _plain_title(text):
    """A title reduced to its letters and digits, without anything in
    brackets, for comparing."""
    text = plain_punctuation(text or "").casefold()
    short = re.sub(r"[(\[].*?[)\]]", "", text)
    return "".join(ch for ch in short if ch.isalnum()) or \
        "".join(ch for ch in text if ch.isalnum())


def _title_matches(files, medium):
    """How many files have the title of the track they would be paired
    with on this disc."""
    return sum(
        1 for (_path, editable), track in
        zip(files, _match_one_disc(files, medium))
        if track and _plain_title(editable.get("title")) and
        _plain_title(editable["title"]) == _plain_title(track["title"]))


def _disc_from_name(files):
    """The disc number in the folder name or album title ("CD2", "Disc
    2"), or 0. All the files must agree."""
    found = set()
    for path, editable in files:
        number = 0
        for text in (os.path.basename(os.path.dirname(path)),
                     editable.get("album") or ""):
            match = re.search(r"\b(?:cd|disc|disk)[\s_-]*(\d{1,2})\b", text,
                              re.IGNORECASE)
            if match:
                number = int(match.group(1))
                break
        found.add(number)
    return found.pop() if len(found) == 1 else 0


def which_disc(files, release):
    """Which disc of a set the files are, or WHOLE_SET if they seem to be
    from more than one.

    Discs are often ripped one at a time without a disc number, so the
    titles are compared first. If those do not settle it: the disc number
    in the tags, one in the folder or album name, then the only disc with
    the right number of tracks."""
    media = release["media"]
    if len(media) == 1:
        return media[0]["position"]
    if len(files) == sum(len(m["tracks"]) for m in media):
        return WHOLE_SET
    tagged = {_numbers(editable)[0] for _path, editable in files} - {0}
    tracks = [_numbers(editable)[1] for _path, editable in files]
    if len(tagged) > 1 or (
            all(tracks) and len(set(tracks)) < len(tracks)):
        return WHOLE_SET                # two discs' worth of track numbers

    scores = sorted(((_title_matches(files, m), m["position"])
                     for m in media), reverse=True)
    if scores[0][0] > scores[1][0] and scores[0][0] * 3 >= len(files):
        return scores[0][1]
    by_position = {m["position"]: m for m in media}
    for disc in (*tagged, _disc_from_name(files)):
        if disc in by_position and _fits_one_disc(files, by_position[disc]):
            return disc
    same_length = [m["position"] for m in media
                   if len(m["tracks"]) == len(files)]
    if len(same_length) == 1:
        return same_length[0]
    # Nothing to go on: the first disc that has room for them.
    for medium in media:
        if _fits_one_disc(files, medium):
            return medium["position"]
    return media[0]["position"]


def match_tracks(files, release, disc=None):
    """Pair each file with a track of the release.

    'files' is a list of (path, editable tags). 'disc' is the disc they
    are from, or WHOLE_SET; None works it out (see which_disc). Files are
    matched on their numbers when those fit; otherwise, if there are as
    many files as tracks, in order. Returns a list of (path, track or
    None, disc number, total tracks on that disc)."""
    media = release["media"]
    if disc is None:
        disc = which_disc(files, release)
    if disc != WHOLE_SET:
        medium = next(m for m in media if m["position"] == disc)
        chosen = [track and (track, medium)
                  for track in _match_one_disc(files, medium)]
    else:
        chosen = _match_whole_set(files, media)

    result = []
    for (path, _editable), pair in zip(files, chosen):
        if pair is None:
            result.append((path, None, 0, 0))
        else:
            track, medium = pair
            result.append((path, track, medium["position"],
                           len(medium["tracks"])))
    return result


def _match_whole_set(files, media):
    """Pair files with tracks from any disc, by disc and track number, or
    in order if there are as many files as tracks."""
    all_tracks = [(track, medium) for medium in media
                  for track in medium["tracks"]]
    lookup = {(medium["position"], track["position"]): (track, medium)
              for track, medium in all_tracks}

    def numbers(editable):
        disc, track = _numbers(editable)
        return disc or 1, track

    by_number = [lookup.get(numbers(editable)) for _path, editable in files]
    numbered_ok = all(by_number) and \
        len({id(pair[0]) for pair in by_number}) == len(files)
    if numbered_ok or len(files) != len(all_tracks):
        return by_number        # match what we can; the rest stay as is
    # Discs in folders of their own, without disc numbers, stay together.
    ordered = sorted(range(len(files)), key=lambda i: (
        numbers(files[i][1])[0], os.path.dirname(files[i][0]),
        numbers(files[i][1])[1], files[i][0]))
    chosen = [None] * len(files)
    for pair, index in zip(all_tracks, ordered):
        chosen[index] = pair
    return chosen


# Typographic characters MusicBrainz likes, and their plain keyboard forms.
# (Dashes such as the one in "Lennon–McCartney" are left alone.)
PLAIN_PUNCTUATION = str.maketrans({
    "\u2019": "'", "\u2018": "'", "\u201b": "'", "\u2032": "'",
    "\u201c": '"', "\u201d": '"', "\u201f": '"', "\u2033": '"',
    "\u2010": "-", "\u2011": "-", "\u2026": "...",
})


def plain_punctuation(text):
    """Curly apostrophes and quotes made straight, and so on."""
    return text.translate(PLAIN_PUNCTUATION)


def track_values(release, track, disc, tracks_on_disc, settings=None):
    """Every field a release gives one track, as {field: text}. Several
    values are joined with '; '."""
    from spearmint.extratags import join

    def get(key, default=None):
        return settings.get(key) if settings is not None else default

    album = release["title"]
    if release.get("disambiguation") and \
            get("mb_album_disambiguation", True):
        album = f"{album} ({release['disambiguation']})"
    date = release.get("date") or ""
    if get("mb_original_year", True) and release.get("original_date"):
        date = release["original_date"]
    if not get("mb_full_date", False):
        date = date[:4]                 # 1969-09-26 becomes 1969
    medium = next((m for m in release["media"] if m["position"] == disc),
                  {})
    values = {
        "title": track["title"],
        "artist": track["artist"],
        "albumartist": release["artist"],
        "album": album,
        "year": date,
        "tracknumber": str(track["position"]),
        "tracktotal": str(tracks_on_disc),
        "discnumber": str(disc),
        "disctotal": str(len(release["media"])),
        "originaldate": release.get("original_date", ""),
        "releasecountry": release.get("country", ""),
        "releasestatus": release.get("status", ""),
        "releasetype": join(release.get("release_type", [])),
        "packaging": release.get("packaging", ""),
        "label": join(release.get("labels", [])),
        "catalognumber": join(release.get("catalogue_numbers", [])),
        "barcode": release.get("barcode", ""),
        "asin": release.get("asin", ""),
        "media": medium.get("format", ""),
        "quality": release.get("quality", ""),
        "isrc": join(track.get("isrcs", [])),
        "printednumber": track.get("number", ""),
        "firstreleasedate": track.get("first_release_date", ""),
        "disambiguation": track.get("disambiguation", ""),
        "rating": track.get("rating", ""),
        "musicbrainz_albumid": release["id"],
        "musicbrainz_releasegroupid": release.get("group_id", ""),
        "musicbrainz_albumartistid": join(release.get("artist_ids", [])),
        "musicbrainz_artistid": join(track.get("artist_ids", [])),
        "musicbrainz_trackid": track.get("recording_id", ""),
        "musicbrainz_releasetrackid": track.get("track_id", ""),
        "musicbrainz_labelid": join(release.get("label_ids", [])),
        "musicbrainz_mediumid": medium.get("id", ""),
    }
    for field, names in (track.get("credits") or {}).items():
        values[field] = join(names)
    if get("mb_plain_punctuation", True):
        values = {field: plain_punctuation(value)
                  for field, value in values.items()}
    return values


def tag_changes(files, release, matches, settings=None):
    """The tag changes using a release would make, in the same form as the
    tag editor: {path: {field: (old, new)}}. Fields switched off in
    Preferences are left out, and with 'only fill empty fields' on, fields
    that already have a value are left alone."""
    from spearmint.extratags import DEFAULT_OFF
    switched_off = set(settings.get("mb_fields_off")
                       if settings is not None and
                       settings.get("mb_fields_off") is not None
                       else DEFAULT_OFF)
    only_empty = bool(settings.get("mb_only_empty")) if settings else False
    originals = dict(files)
    changes = {}
    for path, track, disc, tracks_on_disc in matches:
        if track is None:
            continue
        new = track_values(release, track, disc, tracks_on_disc, settings)
        old = originals[path]
        different = {}
        for field, value in new.items():
            current = old.get(field, "")
            if not value or value == current or field in switched_off:
                continue
            if only_empty and current:
                continue
            # ID3 v2.3 can only keep the year of the original date.
            if field == "originaldate" and current and \
                    value.startswith(current):
                continue
            different[field] = (current, value)
        if different:
            changes[path] = different
    return changes
