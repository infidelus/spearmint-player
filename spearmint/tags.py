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
