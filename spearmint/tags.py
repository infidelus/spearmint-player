"""Reading tags and cover art from audio files, using Mutagen.

Each audio format stores its tags differently (ID3 frames in MP3, Vorbis
comments in FLAC/Ogg/Opus, atoms in M4A, attributes in WMA, APEv2 in APE and
WavPack). The functions here hide those differences and hand back a plain
dictionary with the same keys whatever the format.
"""

import base64
import os
import re
import struct

import mutagen
from mutagen.flac import Picture

AUDIO_EXTENSIONS = {
    ".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".m4b", ".mp4",
    ".aac", ".wma", ".wav", ".aif", ".aiff", ".ape", ".wv", ".mpc", ".dsf",
}

# The names a field might go by in the different tag formats. Keys are
# compared in lower case.
FIELD_ALIASES = {
    "title": ("title", "tit2", "©nam"),
    "artist": ("artist", "tpe1", "author", "©art"),
    "albumartist": ("albumartist", "album artist", "album_artist", "tpe2",
                    "aart", "wm/albumartist"),
    "album": ("album", "talb", "©alb", "wm/albumtitle"),
    "tracknumber": ("tracknumber", "track", "trck", "trkn",
                    "wm/tracknumber"),
    "discnumber": ("discnumber", "disc", "disk", "tpos", "wm/partofset"),
    "year": ("date", "year", "tdrc", "tyer", "©day", "wm/year",
             "originaldate"),
    "genre": ("genre", "tcon", "©gen", "wm/genre"),
}

# Common names for a cover image kept in the album folder, best first.
FOLDER_COVER_NAMES = ("cover", "folder", "front", "album", "albumart")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")


def is_audio_file(path):
    return os.path.splitext(path)[1].lower() in AUDIO_EXTENSIONS


def _to_strings(value):
    """Turn a tag value from any format into a list of plain strings."""
    if value is None:
        return []
    if hasattr(value, "genres"):            # ID3 genre frame
        return [str(g) for g in value.genres]
    if hasattr(value, "text"):              # other ID3 text frames
        return [str(t) for t in value.text]
    if isinstance(value, (list, tuple)):
        result = []
        for item in value:
            if isinstance(item, tuple):     # M4A track/disc numbers: (n, of)
                result.append(str(item[0]))
            else:
                result.extend(_to_strings(item))
        return result
    if isinstance(value, bytes):
        return []
    # APEv2 can hold several values in one field, separated by a null.
    return [part for part in str(value).split("\x00") if part]


def _gather_tags(tags):
    """Build a {lower-case key: [strings]} dictionary from any tag object."""
    gathered = {}
    if tags is None:
        return gathered
    try:
        keys = list(tags.keys())
    except Exception:
        return gathered
    for key in keys:
        name = str(key).lower()
        # ID3 keys look like 'TXXX:ALBUMARTIST' or 'TIT2'.
        if name.startswith("txxx:"):
            name = name[5:]
        try:
            values = _to_strings(tags[key])
        except Exception:
            continue
        if values:
            gathered.setdefault(name, values)
    return gathered


def _first_number(text):
    match = re.match(r"\s*(\d+)", text or "")
    return int(match.group(1)) if match else 0


def _year_from(text):
    match = re.search(r"(\d{4})", text or "")
    return match.group(1) if match else ""


def format_name(audio):
    """A short, friendly name for the file's audio format."""
    kind = type(audio).__name__
    if kind in ("MP4", "EasyMP4"):
        codec = getattr(audio.info, "codec", "") or ""
        return "ALAC" if codec.startswith("alac") else "AAC"
    names = {
        "MP3": "MP3", "EasyMP3": "MP3",
        "FLAC": "FLAC",
        "OggVorbis": "Ogg Vorbis",
        "OggOpus": "Opus",
        "OggFLAC": "Ogg FLAC",
        "OggSpeex": "Speex",
        "AAC": "AAC",
        "ASF": "WMA",
        "WAVE": "WAV",
        "AIFF": "AIFF",
        "MonkeysAudio": "APE",
        "WavPack": "WavPack",
        "Musepack": "Musepack",
        "DSF": "DSF",
        "TrueAudio": "TTA",
    }
    return names.get(kind, kind)


def read_tags(path):
    """Read a file's tags and technical details.

    Returns a dictionary, or None if Mutagen does not recognise the file.
    Missing values come back as empty strings or zero.
    """
    try:
        audio = mutagen.File(path)
    except Exception:
        return None
    if audio is None:
        return None

    gathered = _gather_tags(audio.tags)

    def first(field):
        for alias in FIELD_ALIASES[field]:
            values = gathered.get(alias)
            if values:
                return values[0].strip()
        return ""

    info = audio.info
    title = first("title") or os.path.splitext(os.path.basename(path))[0]
    return {
        "title": title,
        "artist": first("artist"),
        "albumartist": first("albumartist"),
        "album": first("album"),
        "tracknumber": _first_number(first("tracknumber")),
        "discnumber": _first_number(first("discnumber")),
        "year": _year_from(first("year")),
        "genre": first("genre"),
        "duration": float(getattr(info, "length", 0) or 0),
        "format": format_name(audio),
        "bitrate": int(getattr(info, "bitrate", 0) or 0),
        "samplerate": int(getattr(info, "sample_rate", 0) or 0),
    }


# --------------------------------------------------------------------------
# Cover art
# --------------------------------------------------------------------------

def _best_picture(pictures):
    """Pick the front cover (picture type 3) if there is one."""
    pictures = [p for p in pictures if p is not None]
    if not pictures:
        return None
    for picture in pictures:
        if getattr(picture, "type", None) == 3:
            return picture
    return pictures[0]


def _parse_wma_picture(raw):
    """Unpack a WMA 'WM/Picture' value and return the image bytes."""
    try:
        size = struct.unpack_from("<I", raw, 1)[0]
        # After the type and size come two UTF-16 strings (MIME type and
        # description), each ending in a two-byte null.
        offset = 5
        for _ in range(2):
            while raw[offset:offset + 2] != b"\x00\x00":
                offset += 2
            offset += 2
        return raw[offset:offset + size]
    except (struct.error, IndexError):
        return None


def embedded_cover(path):
    """Return the bytes of the cover image embedded in a file, or None."""
    try:
        audio = mutagen.File(path)
    except Exception:
        return None
    if audio is None:
        return None

    # FLAC keeps pictures in their own blocks.
    if hasattr(audio, "pictures") and audio.pictures:
        picture = _best_picture(audio.pictures)
        if picture:
            return picture.data

    tags = audio.tags
    if tags is None:
        return None

    # ID3 (MP3, and some WAV/AIFF files)
    if hasattr(tags, "getall"):
        picture = _best_picture(tags.getall("APIC"))
        if picture:
            return picture.data

    try:
        keys = {str(k).lower(): k for k in tags.keys()}
    except Exception:
        return None

    # M4A
    if "covr" in keys:
        covers = tags[keys["covr"]]
        if covers:
            return bytes(covers[0])

    # Ogg Vorbis and Opus store a base64-encoded FLAC picture block.
    if "metadata_block_picture" in keys:
        pictures = []
        for value in tags[keys["metadata_block_picture"]]:
            try:
                pictures.append(Picture(base64.b64decode(value)))
            except Exception:
                pass
        picture = _best_picture(pictures)
        if picture:
            return picture.data

    # WMA
    if "wm/picture" in keys:
        for value in tags[keys["wm/picture"]]:
            data = _parse_wma_picture(bytes(value.value))
            if data:
                return data

    # APEv2 (APE, WavPack, Musepack): "file name" + null + image bytes
    if "cover art (front)" in keys:
        raw = tags[keys["cover art (front)"]].value
        if b"\x00" in raw:
            return raw.split(b"\x00", 1)[1]

    return None


def folder_cover_path(path):
    """Look for a cover image next to the audio file."""
    folder = os.path.dirname(path)
    try:
        images = [
            name for name in os.listdir(folder)
            if name.lower().endswith(IMAGE_EXTENSIONS)
        ]
    except OSError:
        return None
    if not images:
        return None
    by_stem = {os.path.splitext(n)[0].lower(): n for n in images}
    for stem in FOLDER_COVER_NAMES:
        if stem in by_stem:
            return os.path.join(folder, by_stem[stem])
    # Otherwise any image will do, rather than nothing at all.
    return os.path.join(folder, sorted(images)[0])


def find_cover(path):
    """Return cover image bytes for a track: embedded first, then folder."""
    data = embedded_cover(path)
    if data:
        return data
    image_path = folder_cover_path(path)
    if image_path:
        try:
            with open(image_path, "rb") as handle:
                return handle.read()
        except OSError:
            pass
    return None


# --------------------------------------------------------------------------
# Editing tags
# --------------------------------------------------------------------------
#
# Only the fields you change are touched: everything else in the file
# (cover art, lyrics, ReplayGain, MusicBrainz IDs and so on) is left alone.

# The fields the tag editor offers, in the order it shows them.
EDIT_FIELDS = (
    "title", "artist", "albumartist", "album", "year",
    "tracknumber", "tracktotal", "discnumber", "disctotal",
    "genre", "composer", "comment",
)

FIELD_NAMES = {
    "title": "Title", "artist": "Artist", "albumartist": "Album artist",
    "album": "Album", "year": "Year", "tracknumber": "Track",
    "tracktotal": "Total tracks", "discnumber": "Disc",
    "disctotal": "Total discs", "genre": "Genre", "composer": "Composer",
    "comment": "Comment", "cover": "Cover art",
    "folder_cover": "Folder image", "lyrics": "Lyrics",
    "lrc_file": "Synced lyrics file",
}


def field_name(field):
    """The friendly name of any field, including the extra ones."""
    from spearmint.extratags import FIELD_LABELS
    return FIELD_NAMES.get(field) or FIELD_LABELS.get(field) or field

EXTRA_ALIASES = {
    "composer": ("composer", "tcom", "©wrt", "wm/composer"),
    "comment": ("comment", "description", "©cmt"),
    "tracktotal": ("tracktotal", "totaltracks"),
    "disctotal": ("disctotal", "totaldiscs"),
}


# Other names the same field may be stored under in Vorbis comments and
# APEv2 tags. When a field is written, these are removed so that an old
# value under another name cannot linger.
ALTERNATIVE_KEYS = {
    "title": ("title",),
    "artist": ("artist",),
    "albumartist": ("albumartist", "album artist", "album_artist"),
    "album": ("album",),
    "year": ("date", "year"),
    "genre": ("genre",),
    "composer": ("composer",),
    "comment": ("comment", "description"),
    "tracknumber": ("tracknumber", "track"),
    "tracktotal": ("tracktotal", "totaltracks"),
    "discnumber": ("discnumber", "disc"),
    "disctotal": ("disctotal", "totaldiscs"),
}


def _remove_field(tags, field):
    """Remove a field, under any of its names, ignoring case."""
    names = ALTERNATIVE_KEYS[field]
    for key in list(tags.keys()):
        if str(key).lower() in names:
            del tags[key]


class TagError(Exception):
    """A file's tags could not be read or written."""


def _split_pair(text):
    """'3/12' -> ('3', '12'); '3' -> ('3', '')"""
    number, _slash, total = (text or "").partition("/")
    return _first_digits(number), _first_digits(total)


def _first_digits(text):
    match = re.match(r"\s*(\d+)", text or "")
    return str(int(match.group(1))) if match else ""


def read_editable(path):
    """All the editable fields of a file, as strings ('' if not set)."""
    try:
        audio = mutagen.File(path)
    except Exception as error:
        raise TagError(str(error)) from error
    if audio is None:
        raise TagError("This kind of file is not supported.")
    return _editable_from(audio)


def _editable_from(audio):
    tags = audio.tags
    gathered = _gather_tags(tags)

    def first(aliases):
        for alias in aliases:
            values = gathered.get(alias)
            if values:
                return values[0].strip()
        return ""

    values = {field: first(FIELD_ALIASES[field]) for field in
              ("title", "artist", "albumartist", "album", "genre")}
    values["year"] = first(FIELD_ALIASES["year"])
    values["composer"] = first(EXTRA_ALIASES["composer"])
    values["comment"] = first(EXTRA_ALIASES["comment"])
    if not values["comment"]:
        # ID3 comments are stored as COMM:<description>:<language>; the
        # main comment is the one with no description.
        for key, found in gathered.items():
            if key.startswith("comm::"):
                values["comment"] = found[0].strip()
                break

    track, track_total = _split_pair(first(FIELD_ALIASES["tracknumber"]))
    disc, disc_total = _split_pair(first(FIELD_ALIASES["discnumber"]))
    # M4A keeps (number, total) pairs rather than text.
    if tags is not None and hasattr(tags, "get"):
        for key, target in (("trkn", "track"), ("disk", "disc")):
            pair = _safe_get(tags, key)
            if pair and isinstance(pair[0], tuple):
                number, total = pair[0]
                if target == "track":
                    track = str(number) if number else ""
                    track_total = str(total) if total else ""
                else:
                    disc = str(number) if number else ""
                    disc_total = str(total) if total else ""
    values["tracknumber"] = track
    values["tracktotal"] = first(EXTRA_ALIASES["tracktotal"]) or track_total
    values["discnumber"] = disc
    values["disctotal"] = first(EXTRA_ALIASES["disctotal"]) or disc_total
    values["tracktotal"] = _first_digits(values["tracktotal"])
    values["disctotal"] = _first_digits(values["disctotal"])
    kind = _tag_kind(tags)
    if kind:
        from spearmint.extratags import read_extra
        from spearmint.lyrics import read_from_tags
        values.update(read_extra(tags, kind))
        values["lyrics"] = read_from_tags(tags)
    else:
        values["lyrics"] = ""
    return values


def _tag_kind(tags):
    """Which family of tags a file uses, for the extra MusicBrainz fields."""
    from mutagen._vorbis import VComment
    from mutagen.apev2 import APEv2
    from mutagen.asf import ASFTags
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4Tags
    for cls, kind in ((ID3, "id3"), (VComment, "vorbis"), (MP4Tags, "mp4"),
                      (ASFTags, "asf"), (APEv2, "ape")):
        if isinstance(tags, cls):
            return kind
    return None


def _safe_get(tags, key):
    try:
        return tags.get(key)
    except Exception:
        return None


def write_tags(path, changes):
    """Write the changed fields to a file. 'changes' maps field names from
    EDIT_FIELDS to their new text; an empty string removes the field."""
    from mutagen._vorbis import VComment
    from mutagen.apev2 import APEv2
    from mutagen.asf import ASFTags
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4Tags

    try:
        audio = mutagen.File(path)
    except Exception as error:
        raise TagError(str(error)) from error
    if audio is None:
        raise TagError("This kind of file is not supported.")
    if audio.tags is None:
        try:
            audio.add_tags()
        except Exception as error:
            raise TagError(f"Cannot add tags: {error}") from error

    from spearmint.extratags import EXTRA_FIELDS, write_extra
    extra = {k: v for k, v in changes.items() if k in EXTRA_FIELDS}
    new_lyrics = changes.get("lyrics")
    changes = {k: v for k, v in changes.items()
               if k not in EXTRA_FIELDS and k != "lyrics"}
    merged = _editable_from(audio)
    merged.update(changes)
    tags = audio.tags
    save_options = {}
    if extra and _tag_kind(tags):
        write_extra(tags, _tag_kind(tags), extra)
    if new_lyrics is not None:
        from spearmint.lyrics import write_to_tags
        try:
            write_to_tags(tags, new_lyrics)
        except ValueError as error:
            raise TagError(str(error)) from error

    if isinstance(tags, ID3):
        _write_id3(tags, changes, merged)
        # Keep the ID3 version the file already uses (2.3 is common and
        # is what older players and Windows understand best). Mutagen needs
        # the newer v2.4 frames converted to their v2.3 equivalents first.
        if tags.version[:2] == (2, 3):
            tags.update_to_v23()
            save_options["v2_version"] = 3
    elif isinstance(tags, VComment):
        _write_vorbis(tags, changes, merged)
    elif isinstance(tags, MP4Tags):
        _write_mp4(tags, changes, merged)
    elif isinstance(tags, ASFTags):
        _write_asf(tags, changes, merged)
    elif isinstance(tags, APEv2):
        _write_ape(tags, changes, merged)
    else:
        raise TagError("Spearmint cannot write tags to this kind of file.")

    try:
        audio.save(**save_options)
    except Exception as error:
        raise TagError(str(error)) from error


def _pair_text(number, total):
    if not number:
        return ""
    return f"{number}/{total}" if total else number


def _pairs_changed(changes):
    return ("tracknumber" in changes or "tracktotal" in changes,
            "discnumber" in changes or "disctotal" in changes)


def _write_id3(tags, changes, merged):
    from mutagen.id3 import COMM, Frames

    frames = {"title": "TIT2", "artist": "TPE1", "albumartist": "TPE2",
              "album": "TALB", "year": "TDRC", "genre": "TCON",
              "composer": "TCOM"}
    for field, frame_id in frames.items():
        if field in changes:
            tags.delall(frame_id)
            if field == "year":
                tags.delall("TYER")       # the older ID3v2.3 year frame
            if changes[field]:
                tags.add(Frames[frame_id](encoding=3, text=[changes[field]]))
    if "comment" in changes:
        for key in [k for k in tags.keys() if k.startswith("COMM::")]:
            del tags[key]
        if changes["comment"]:
            tags.add(COMM(encoding=3, lang="eng", desc="",
                          text=[changes["comment"]]))
    track_changed, disc_changed = _pairs_changed(changes)
    for changed, frame_id, number, total in (
            (track_changed, "TRCK", "tracknumber", "tracktotal"),
            (disc_changed, "TPOS", "discnumber", "disctotal")):
        if changed:
            tags.delall(frame_id)
            text = _pair_text(merged[number], merged[total])
            if text:
                tags.add(Frames[frame_id](encoding=3, text=[text]))


def _write_vorbis(tags, changes, merged):
    keys = {"title": "TITLE", "artist": "ARTIST",
            "albumartist": "ALBUMARTIST", "album": "ALBUM", "year": "DATE",
            "genre": "GENRE", "composer": "COMPOSER", "comment": "COMMENT",
            "tracknumber": "TRACKNUMBER", "tracktotal": "TRACKTOTAL",
            "discnumber": "DISCNUMBER", "disctotal": "DISCTOTAL"}
    track_changed, disc_changed = _pairs_changed(changes)
    fields = set(changes)
    # Write track and disc numbers as separate number and total fields,
    # replacing any older '3/12' style or TOTALTRACKS fields.
    if track_changed:
        fields |= {"tracknumber", "tracktotal"}
    if disc_changed:
        fields |= {"discnumber", "disctotal"}
    for field in fields:
        _remove_field(tags, field)
        if merged.get(field):
            tags[keys[field]] = [merged[field]]


def _write_mp4(tags, changes, merged):
    keys = {"title": "©nam", "artist": "©ART",
            "albumartist": "aART", "album": "©alb",
            "year": "©day", "genre": "©gen",
            "composer": "©wrt", "comment": "©cmt"}
    for field, key in keys.items():
        if field in changes:
            tags.pop(key, None)
            if field == "genre":
                tags.pop("gnre", None)    # an older, numbered genre
            if changes[field]:
                tags[key] = [changes[field]]
    track_changed, disc_changed = _pairs_changed(changes)
    for changed, key, number, total in (
            (track_changed, "trkn", "tracknumber", "tracktotal"),
            (disc_changed, "disk", "discnumber", "disctotal")):
        if changed:
            tags.pop(key, None)
            if merged[number]:
                tags[key] = [(int(merged[number]),
                              int(merged[total] or 0))]


def _write_asf(tags, changes, merged):
    keys = {"title": "Title", "artist": "Author",
            "albumartist": "WM/AlbumArtist", "album": "WM/AlbumTitle",
            "year": "WM/Year", "genre": "WM/Genre",
            "composer": "WM/Composer", "comment": "Description"}
    for field, key in keys.items():
        if field in changes:
            _asf_remove(tags, key)
            if changes[field]:
                tags[key] = [changes[field]]
    track_changed, disc_changed = _pairs_changed(changes)
    if track_changed:
        # WMA has no standard place for the total number of tracks.
        _asf_remove(tags, "WM/TrackNumber")
        _asf_remove(tags, "WM/Track")
        if merged["tracknumber"]:
            tags["WM/TrackNumber"] = [merged["tracknumber"]]
    if disc_changed:
        _asf_remove(tags, "WM/PartOfSet")
        text = _pair_text(merged["discnumber"], merged["disctotal"])
        if text:
            tags["WM/PartOfSet"] = [text]


def _asf_remove(tags, key):
    if key in tags:
        del tags[key]


def _write_ape(tags, changes, merged):
    keys = {"title": "Title", "artist": "Artist",
            "albumartist": "Album Artist", "album": "Album",
            "year": "Year", "genre": "Genre", "composer": "Composer",
            "comment": "Comment"}
    for field, key in keys.items():
        if field in changes:
            _remove_field(tags, field)
            if changes[field]:
                tags[key] = changes[field]
    track_changed, disc_changed = _pairs_changed(changes)
    for changed, key, number, total in (
            (track_changed, "Track", "tracknumber", "tracktotal"),
            (disc_changed, "Disc", "discnumber", "disctotal")):
        if changed:
            _remove_field(tags, number)
            _remove_field(tags, total)
            text = _pair_text(merged[number], merged[total])
            if text:
                tags[key] = text


# --------------------------------------------------------------------------
# Embedding cover art
# --------------------------------------------------------------------------

FRONT_COVER = 3          # the picture type that means "front cover"


def image_mime(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _flac_picture(data, mime):
    picture = Picture()
    picture.type = FRONT_COVER
    picture.mime = mime
    picture.desc = ""
    picture.data = data
    return picture


def embed_cover(path, data):
    """Put an image in a file as its front cover, replacing any existing
    front cover. Other pictures (back cover and so on) are kept."""
    from mutagen.apev2 import APEv2, APEValue, BINARY
    from mutagen.asf import ASFByteArrayAttribute, ASFTags
    from mutagen.id3 import APIC, ID3
    from mutagen.mp4 import MP4Cover, MP4Tags
    from mutagen._vorbis import VComment

    mime = image_mime(data)
    if mime not in ("image/jpeg", "image/png"):
        raise TagError("The cover must be a JPEG or PNG image.")
    try:
        audio = mutagen.File(path)
    except Exception as error:
        raise TagError(str(error)) from error
    if audio is None:
        raise TagError("This kind of file is not supported.")

    # FLAC keeps pictures in their own blocks, not in the tags.
    if type(audio).__name__ == "FLAC":
        kept = [p for p in audio.pictures if p.type != FRONT_COVER]
        audio.clear_pictures()
        for picture in kept + [_flac_picture(data, mime)]:
            audio.add_picture(picture)
        audio.save()
        return

    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    save_options = {}
    if isinstance(tags, ID3):
        for key in [k for k in tags.keys() if k.startswith("APIC")]:
            if tags[key].type in (FRONT_COVER, 0):
                del tags[key]
        tags.add(APIC(encoding=3, mime=mime, type=FRONT_COVER, desc="",
                      data=data))
        if tags.version[:2] == (2, 3):
            tags.update_to_v23()
            save_options["v2_version"] = 3
    elif isinstance(tags, MP4Tags):
        image_format = MP4Cover.FORMAT_PNG if mime == "image/png" \
            else MP4Cover.FORMAT_JPEG
        tags["covr"] = [MP4Cover(data, imageformat=image_format)]
    elif isinstance(tags, VComment):
        kept = []
        for value in tags.get("metadata_block_picture", []):
            try:
                if Picture(base64.b64decode(value)).type != FRONT_COVER:
                    kept.append(value)
            except Exception:
                pass
        new = base64.b64encode(_flac_picture(data, mime).write()).decode()
        tags["metadata_block_picture"] = kept + [new]
    elif isinstance(tags, ASFTags):
        mime_bytes = mime.encode("utf-16-le") + b"\x00\x00"
        raw = (struct.pack("<bI", FRONT_COVER, len(data)) + mime_bytes +
               b"\x00\x00" + data)
        if "WM/Picture" in tags:
            del tags["WM/Picture"]
        tags["WM/Picture"] = [ASFByteArrayAttribute(raw)]
    elif isinstance(tags, APEv2):
        extension = ".png" if mime == "image/png" else ".jpg"
        tags["Cover Art (Front)"] = APEValue(
            b"cover" + extension.encode() + b"\x00" + data, BINARY)
    else:
        raise TagError("Spearmint cannot add a cover to this kind of file.")
    try:
        audio.save(**save_options)
    except Exception as error:
        raise TagError(str(error)) from error


def save_folder_cover(folder, data, name="folder"):
    """Save a cover image in an album folder, e.g. folder.jpg. Any other
    image of the same name (folder.png when saving folder.jpg) is removed so
    the two cannot disagree. Returns the path written."""
    extension = ".png" if image_mime(data) == "image/png" else ".jpg"
    target = os.path.join(folder, name + extension)
    for other in (".jpg", ".jpeg", ".png"):
        old = os.path.join(folder, name + other)
        if other != extension and os.path.exists(old):
            os.remove(old)
    temp = target + ".tmp"
    with open(temp, "wb") as handle:
        handle.write(data)
    os.replace(temp, target)
    return target
