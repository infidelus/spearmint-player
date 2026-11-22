"""The extra tags MusicBrainz can provide (beyond title, artist, album and
so on): release details, MusicBrainz IDs and credits.

The set matches what Puddletag's MusicBrainz tag source returns, plus the
original release date, composer and lyricist. They are stored under the
names MusicBrainz Picard uses, which most players and taggers (Puddletag
included) understand.

Fields that can hold several values (artist IDs, performers…) are shown
and passed around as text separated by "; ".
"""

from mutagen.id3 import (TIPL, TMCL, TXXX, UFID, Frames, ID3)

SEPARATOR = "; "
MP4_PREFIX = "----:com.apple.iTunes:"

# key: (label, Vorbis/FLAC/Opus, ID3 (MP3), MP4/M4A, APEv2, WMA, on by default)
#
# ID3 entries are one of:  TXXX:<description>   a user-defined text field
#                          UFID:<owner>          a unique file identifier
#                          TIPL:<role>           a role in the "involved
#                                                people" list
#                          TMCL                  the musicians list
#                          <frame id>            a standard text frame
EXTRA_FIELDS = {
    # ---- the release -----------------------------------------------------
    "originaldate": ("Original date", "ORIGINALDATE", "TDOR",
                     "ORIGINALDATE", "ORIGINALDATE",
                     "WM/OriginalReleaseTime", True),
    "releasecountry": ("Release country", "RELEASECOUNTRY",
                       "TXXX:MusicBrainz Album Release Country",
                       "MusicBrainz Album Release Country",
                       "MUSICBRAINZ_ALBUMRELEASECOUNTRY",
                       "MusicBrainz/Album Release Country", True),
    "releasestatus": ("Release status", "RELEASESTATUS",
                      "TXXX:MusicBrainz Album Status",
                      "MusicBrainz Album Status", "MUSICBRAINZ_ALBUMSTATUS",
                      "MusicBrainz/Album Status", True),
    "releasetype": ("Release type", "RELEASETYPE",
                    "TXXX:MusicBrainz Album Type", "MusicBrainz Album Type",
                    "MUSICBRAINZ_ALBUMTYPE", "MusicBrainz/Album Type", True),
    "packaging": ("Packaging", "RELEASEPACKAGING",
                  "TXXX:RELEASEPACKAGING", "RELEASEPACKAGING",
                  "RELEASEPACKAGING", "RELEASEPACKAGING", True),
    "label": ("Label", "LABEL", "TPUB", "LABEL", "LABEL", "WM/Publisher",
              True),
    "catalognumber": ("Catalogue number", "CATALOGNUMBER",
                      "TXXX:CATALOGNUMBER", "CATALOGNUMBER", "CATALOGNUMBER",
                      "WM/CatalogNo", True),
    "barcode": ("Barcode", "BARCODE", "TXXX:BARCODE", "BARCODE", "BARCODE",
                "WM/Barcode", True),
    "asin": ("Amazon ASIN", "ASIN", "TXXX:ASIN", "ASIN", "ASIN", "ASIN",
             True),
    "media": ("Format (CD, vinyl…)", "MEDIA", "TMED", "MEDIA", "MEDIA",
              "WM/Media", True),
    "quality": ("MusicBrainz data quality", "MUSICBRAINZ_QUALITY",
                "TXXX:MUSICBRAINZ_QUALITY", "MUSICBRAINZ_QUALITY",
                "MUSICBRAINZ_QUALITY", "MusicBrainz/Quality", False),
    # ---- the track -------------------------------------------------------
    "isrc": ("ISRC", "ISRC", "TSRC", "ISRC", "ISRC", "WM/ISRC", True),
    "printednumber": ("Track number as printed (e.g. A1)",
                      "PRINTEDTRACKNUMBER", "TXXX:PRINTEDTRACKNUMBER",
                      "PRINTEDTRACKNUMBER", "PRINTEDTRACKNUMBER",
                      "PRINTEDTRACKNUMBER", False),
    "firstreleasedate": ("Recording first released", "FIRSTRELEASEDATE",
                         "TXXX:FIRSTRELEASEDATE", "FIRSTRELEASEDATE",
                         "FIRSTRELEASEDATE", "FIRSTRELEASEDATE", True),
    "disambiguation": ("Recording comment (e.g. live, remix)",
                       "DISAMBIGUATION", "TXXX:DISAMBIGUATION",
                       "DISAMBIGUATION", "DISAMBIGUATION", "DISAMBIGUATION",
                       True),
    "rating": ("MusicBrainz rating", "MUSICBRAINZ_RATING",
               "TXXX:MUSICBRAINZ_RATING", "MUSICBRAINZ_RATING",
               "MUSICBRAINZ_RATING", "MusicBrainz/Rating", False),
    # ---- credits ---------------------------------------------------------
    "lyricist": ("Lyricist", "LYRICIST", "TEXT", "LYRICIST", "Lyricist",
                 "WM/Writer", True),
    "producer": ("Producer", "PRODUCER", "TIPL:producer", "PRODUCER",
                 "Producer", "WM/Producer", True),
    "engineer": ("Engineer", "ENGINEER", "TIPL:engineer", "ENGINEER",
                 "Engineer", "WM/Engineer", True),
    "mixer": ("Mixed by", "MIXER", "TIPL:mix", "MIXER", "Mixer", "WM/Mixer",
              True),
    "arranger": ("Arranger", "ARRANGER", "TIPL:arranger", "ARRANGER",
                 "Arranger", "WM/Arranger", True),
    "conductor": ("Conductor", "CONDUCTOR", "TPE3", "CONDUCTOR",
                  "Conductor", "WM/Conductor", True),
    "remixer": ("Remixer", "REMIXER", "TPE4", "REMIXER", "MixArtist",
                "WM/ModifiedBy", True),
    "performer": ("Performers", "PERFORMER", "TMCL", "PERFORMER",
                  "Performer", "WM/Performer", True),
    # ---- MusicBrainz identifiers ------------------------------------------
    "musicbrainz_albumid": ("MusicBrainz release ID", "MUSICBRAINZ_ALBUMID",
                            "TXXX:MusicBrainz Album Id",
                            "MusicBrainz Album Id", "MUSICBRAINZ_ALBUMID",
                            "MusicBrainz/Album Id", True),
    "musicbrainz_releasegroupid": (
        "MusicBrainz release group ID", "MUSICBRAINZ_RELEASEGROUPID",
        "TXXX:MusicBrainz Release Group Id", "MusicBrainz Release Group Id",
        "MUSICBRAINZ_RELEASEGROUPID", "MusicBrainz/Release Group Id", True),
    "musicbrainz_albumartistid": (
        "MusicBrainz album artist ID", "MUSICBRAINZ_ALBUMARTISTID",
        "TXXX:MusicBrainz Album Artist Id", "MusicBrainz Album Artist Id",
        "MUSICBRAINZ_ALBUMARTISTID", "MusicBrainz/Album Artist Id", True),
    "musicbrainz_artistid": ("MusicBrainz artist ID",
                             "MUSICBRAINZ_ARTISTID",
                             "TXXX:MusicBrainz Artist Id",
                             "MusicBrainz Artist Id", "MUSICBRAINZ_ARTISTID",
                             "MusicBrainz/Artist Id", True),
    "musicbrainz_trackid": ("MusicBrainz recording ID",
                            "MUSICBRAINZ_TRACKID",
                            "UFID:http://musicbrainz.org",
                            "MusicBrainz Track Id", "MUSICBRAINZ_TRACKID",
                            "MusicBrainz/Track Id", True),
    "musicbrainz_releasetrackid": (
        "MusicBrainz track ID", "MUSICBRAINZ_RELEASETRACKID",
        "TXXX:MusicBrainz Release Track Id", "MusicBrainz Release Track Id",
        "MUSICBRAINZ_RELEASETRACKID", "MusicBrainz/Release Track Id", True),
    "musicbrainz_labelid": ("MusicBrainz label ID", "MUSICBRAINZ_LABELID",
                            "TXXX:MusicBrainz Label Id",
                            "MusicBrainz Label Id", "MUSICBRAINZ_LABELID",
                            "MusicBrainz/Label Id", True),
    "musicbrainz_mediumid": ("MusicBrainz disc ID", "MUSICBRAINZ_MEDIUMID",
                             "TXXX:MusicBrainz Medium Id",
                             "MusicBrainz Medium Id", "MUSICBRAINZ_MEDIUMID",
                             "MusicBrainz/Medium Id", True),
}

FIELD_LABELS = {key: spec[0] for key, spec in EXTRA_FIELDS.items()}

# How the extra fields are grouped in the tag editor and Preferences
GROUPS = (
    ("Release", ("originaldate", "releasecountry", "releasestatus",
                 "releasetype", "packaging", "label", "catalognumber",
                 "barcode", "asin", "media", "quality")),
    ("Track", ("isrc", "printednumber", "firstreleasedate",
               "disambiguation", "rating")),
    ("Credits", ("lyricist", "producer", "engineer", "mixer", "arranger",
                 "conductor", "remixer", "performer")),
    ("MusicBrainz IDs", ("musicbrainz_albumid", "musicbrainz_releasegroupid",
                         "musicbrainz_albumartistid", "musicbrainz_artistid",
                         "musicbrainz_trackid", "musicbrainz_releasetrackid",
                         "musicbrainz_labelid", "musicbrainz_mediumid")),
)
DEFAULT_OFF = [key for key, spec in EXTRA_FIELDS.items() if not spec[6]]

# Which column of EXTRA_FIELDS each tag format uses
VORBIS, ID3_COLUMN, MP4, APE, ASF = 1, 2, 3, 4, 5


def split(text):
    return [part.strip() for part in (text or "").split(";")
            if part.strip()]


def join(values):
    return SEPARATOR.join(v for v in values if v)


def _performer_text(role, name):
    return f"{name} ({role})" if role else name


def _parse_performer(text):
    """'John Lennon (lead vocals)' -> ('lead vocals', 'John Lennon').
    Brackets are matched, so 'Ringo Starr (drums (drum set))' gives
    ('drums (drum set)', 'Ringo Starr')."""
    if not text.endswith(")"):
        return "", text
    depth = 0
    for index in range(len(text) - 1, -1, -1):
        if text[index] == ")":
            depth += 1
        elif text[index] == "(":
            depth -= 1
            if depth == 0:
                name = text[:index].rstrip()
                return (text[index + 1:-1], name) if name else ("", text)
    return "", text


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------

def read_extra(tags, kind):
    """All the extra fields present, as {key: text}. 'kind' is one of
    'vorbis', 'id3', 'mp4', 'ape', 'asf'."""
    if tags is None:
        return {}
    reader = {"vorbis": _read_keyed, "mp4": _read_mp4, "ape": _read_keyed,
              "asf": _read_keyed, "id3": _read_id3}[kind]
    column = {"vorbis": VORBIS, "id3": ID3_COLUMN, "mp4": MP4, "ape": APE,
              "asf": ASF}[kind]
    values = {}
    for key, spec in EXTRA_FIELDS.items():
        found = reader(tags, spec[column])
        if found:
            values[key] = join(found)
    return values


def _read_keyed(tags, name):
    """Vorbis comments, APEv2 and WMA: a field looked up by name."""
    lower = name.lower()
    for key in tags.keys():
        if str(key).lower() == lower:
            value = tags[key]
            items = value if isinstance(value, list) else [value]
            out = []
            for item in items:
                text = str(getattr(item, "value", item))
                out.extend(part for part in text.split("\x00") if part)
            return out
    return []


def _read_mp4(tags, name):
    key = MP4_PREFIX + name
    out = []
    for item in tags.get(key, []):
        try:
            out.append(bytes(item).decode("utf-8"))
        except UnicodeDecodeError:
            pass
    return out


def _read_id3(tags, spec):
    if spec.startswith("TXXX:"):
        wanted = spec[5:].lower()
        return [str(t) for frame in tags.getall("TXXX")
                if frame.desc.lower() == wanted for t in frame.text]
    if spec.startswith("UFID:"):
        owner = spec[5:]
        return [frame.data.decode("utf-8", "replace")
                for frame in tags.getall("UFID") if frame.owner == owner]
    if spec.startswith("TIPL:"):
        role = spec[5:]
        return [name for frame in tags.getall("TIPL")
                for frame_role, name in frame.people if frame_role == role]
    if spec == "TMCL":
        performers = [_performer_text(role, name)
                      for frame in tags.getall("TMCL")
                      for role, name in frame.people]
        # ID3 v2.3 has a single list for everyone, so performers read from
        # a v2.3 file arrive mixed in with the producers and engineers.
        performers += [_performer_text(role, name)
                       for frame in tags.getall("TIPL")
                       for role, name in frame.people
                       if role not in INVOLVED_ROLES]
        return performers
    return [str(t) for frame in tags.getall(spec) for t in frame.text]


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

def write_extra(tags, kind, changes):
    """Write the extra fields in 'changes' ({key: text}); empty text
    removes a field."""
    changes = {k: v for k, v in changes.items() if k in EXTRA_FIELDS}
    if not changes:
        return
    if kind == "id3":
        _write_id3(tags, changes)
        return
    column = {"vorbis": VORBIS, "mp4": MP4, "ape": APE, "asf": ASF}[kind]
    for key, text in changes.items():
        name = EXTRA_FIELDS[key][column]
        values = split(text) if key in MULTI_VALUED else \
            ([text] if text else [])
        if kind == "mp4":
            from mutagen.mp4 import MP4FreeForm
            full = MP4_PREFIX + name
            if full in tags:
                del tags[full]
            if values:
                tags[full] = [MP4FreeForm(v.encode("utf-8")) for v in values]
            continue
        for existing in [k for k in tags.keys()
                         if str(k).lower() == name.lower()]:
            del tags[existing]
        if values:
            tags[name] = values if kind != "ape" else "\x00".join(values)


MULTI_VALUED = {"label", "catalognumber", "isrc", "lyricist", "producer",
                "engineer", "mixer", "arranger", "conductor", "remixer",
                "performer", "musicbrainz_artistid",
                "musicbrainz_albumartistid", "musicbrainz_labelid"}


# The roles kept in ID3's "involved people" list (anything else in that list
# is a performer, as ID3 v2.3 files mix the two).
INVOLVED_ROLES = {"producer", "engineer", "mix", "arranger", "DJ-mix"}


def _write_id3(tags, changes):
    assert isinstance(tags, ID3)
    people_changed = {}
    for key, text in changes.items():
        spec = EXTRA_FIELDS[key][ID3_COLUMN]
        values = split(text) if key in MULTI_VALUED else \
            ([text] if text else [])
        if spec.startswith("TXXX:"):
            description = spec[5:]
            for frame_key in [k for k in tags.keys() if k.startswith("TXXX:")
                              and tags[k].desc.lower() ==
                              description.lower()]:
                del tags[frame_key]
            if values:
                tags.add(TXXX(encoding=3, desc=description, text=values))
        elif spec.startswith("UFID:"):
            owner = spec[5:]
            for frame_key in [k for k in tags.keys() if k.startswith("UFID:")
                              and tags[k].owner == owner]:
                del tags[frame_key]
            if values:
                tags.add(UFID(owner=owner, data=values[0].encode("utf-8")))
        elif spec.startswith("TIPL:"):
            people_changed[spec[5:]] = values
        elif spec == "TMCL":
            tags.delall("TMCL")
            # Remove performers stored in the shared list by ID3 v2.3.
            people_changed.update({
                role: [] for frame in tags.getall("TIPL")
                for role, _name in frame.people
                if role not in INVOLVED_ROLES})
            if values:
                tags.add(TMCL(encoding=3, people=[
                    list(_parse_performer(v)) for v in values]))
        else:
            tags.delall(spec)
            if values:
                tags.add(Frames[spec](encoding=3, text=values))
    if people_changed:
        # Producers, engineers and so on share one "involved people" list,
        # so rebuild it keeping any roles that are not being changed.
        people = [pair for frame in tags.getall("TIPL")
                  for pair in frame.people if pair[0] not in people_changed]
        for role, names in people_changed.items():
            people.extend([role, name] for name in names)
        tags.delall("TIPL")
        if people:
            tags.add(TIPL(encoding=3, people=people))
