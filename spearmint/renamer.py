"""Renaming files and album folders from a pattern, Puddletag-style.

Patterns
--------
Fields are written between percent signs, e.g. %artist% or %title%:

    %title% %artist% %albumartist% %album% %year% %track% %tracktotal%
    %discnumber% %disctotal% %genre% %composer%

Functions start with a dollar sign:

    $num(%track%,2)      the track number padded to 2 digits: 03
    $lower(text)         lower case
    $upper(text)         UPPER CASE
    $title(text)         Each Word Capitalised
    $left(text,n)        the first n characters
    $if(test,yes,no)     'yes' if test is not empty, otherwise 'no'

A file pattern gives the new file name; the extension (.flac, .mp3…) is
kept automatically.

A folder pattern renames the folders above the file. Each / is one folder
level, counted upwards from the file, just as in Puddletag: with
%albumartist%/%album% the album folder becomes %album% and the folder
above it becomes %albumartist%.

Disc folders are the exception. If the last level is only a disc number, as
in %albumartist%/%album%/disc %discnumber%, and the file is not in a disc
folder yet, one is added inside the album folder rather than every name
moving up a level. Likewise, a pattern without a disc level takes files out
of the disc folder they are in.

Characters that cannot (or should not) appear in names - / \\ * ? " | :
- are removed.
"""

import json
import os
import re
import time
from collections import OrderedDict

from spearmint import tags
from spearmint.config import DATA_DIR

RENAME_LOG = os.path.join(DATA_DIR, "rename-log.txt")

UNSAFE_CHARACTERS = '/\\*?"|:'
MAX_NAME_BYTES = 250

DEFAULT_FILE_PATTERNS = [
    "$num(%track%,2) - %title%",
    "%artist% - $num(%track%,2) - %title%",
    "%artist% - %title%",
]
DEFAULT_FOLDER_PATTERNS = [
    "%albumartist%/%album%",
    "%albumartist%/%album%/disc %discnumber%",
    "%albumartist%/%year% - %album%",
]


# --------------------------------------------------------------------------
# Working out names from patterns
# --------------------------------------------------------------------------

class PatternError(Exception):
    pass


def pattern_values(editable):
    """The values a pattern can use, from tags.read_editable()."""
    values = dict(editable)
    values["track"] = editable.get("tracknumber", "")
    values["disc"] = editable.get("discnumber", "")
    # %year% is just the year, even when the full date is stored;
    # %date% gives the date as it is stored (e.g. 1969-09-26).
    values["date"] = editable.get("year", "")
    match = re.search(r"\d{4}", values["date"])
    values["year"] = match.group(0) if match else ""
    return values


def evaluate(pattern, values):
    """Fill in a pattern, e.g. '$num(%track%,2) - %title%' -> '03 - Song'."""
    text, position = _sequence(pattern, 0, values, stop="")
    if position < len(pattern):
        raise PatternError(f"Unexpected “{pattern[position]}”.")
    return text


def _sequence(pattern, position, values, stop):
    """Read text up to one of the 'stop' characters (outside brackets)."""
    out = []
    while position < len(pattern):
        char = pattern[position]
        if char in stop:
            break
        if char == "\\" and position + 1 < len(pattern):
            out.append(pattern[position + 1])
            position += 2
        elif char == "%":
            end = pattern.find("%", position + 1)
            if end < 0:
                raise PatternError("A % is missing its closing %.")
            name = pattern[position + 1:end].strip().lower()
            out.append(values.get(name, "") or "")
            position = end + 1
        elif char == "$":
            match = re.match(r"\$([a-z_]+)\(", pattern[position:])
            if not match:
                out.append(char)
                position += 1
                continue
            name = match.group(1)
            position += match.end()
            arguments = []
            while True:
                argument, position = _sequence(pattern, position, values,
                                               stop=",)")
                arguments.append(argument)
                if position >= len(pattern):
                    raise PatternError(f"${name}( is missing its “)”.")
                if pattern[position] == ")":
                    position += 1
                    break
                position += 1            # skip the comma
            out.append(_call(name, arguments))
        else:
            out.append(char)
            position += 1
    return "".join(out), position


def _number(text, default=0):
    try:
        return int(str(text).strip())
    except ValueError:
        return default


def _call(name, args):
    def arg(index, default=""):
        return args[index] if index < len(args) else default

    if name == "num":
        number = arg(0).split("/")[0].strip().lstrip("0")
        if not arg(0).strip():
            return ""
        return (number or "0").zfill(_number(arg(1), 1))
    if name == "lower":
        return arg(0).lower()
    if name == "upper":
        return arg(0).upper()
    if name in ("title", "caps"):
        return re.sub(r"[^\W_]+('[^\W_]+)?",
                      lambda m: m.group(0)[:1].upper() + m.group(0)[1:].lower(),
                      arg(0))
    if name == "left":
        return arg(0)[:_number(arg(1))]
    if name == "right":
        count = _number(arg(1))
        return arg(0)[-count:] if count else ""
    if name == "if":
        return arg(1) if arg(0).strip() else arg(2)
    raise PatternError(f"Spearmint does not know the function ${name}.")


def safe_name(text):
    """Make text safe to use as one file or folder name."""
    for char in UNSAFE_CHARACTERS:
        text = text.replace(char, "")
    text = " ".join(text.split())                # tidy spaces
    text = text.strip().rstrip(".")
    if text in (".", ".."):
        text = ""
    # Keep within the length a Linux file name may have.
    while len(text.encode("utf-8")) > MAX_NAME_BYTES:
        text = text[:-1]
    return text


# --------------------------------------------------------------------------
# Planning a rename
# --------------------------------------------------------------------------

class Plan:
    """What a rename would do, worked out before anything is touched.

    folder_moves: [(old folder, new folder)] - whole folders, including
                  any cover images and other files in them
    file_moves:   [(old path, new path)] - paths as they are *now*
    problems:     {old path: message} - anything that blocks the rename
    notes:        [message] - things worth knowing that do not block it
    """

    def __init__(self):
        self.folder_moves = []
        self.file_moves = []
        self.problems = OrderedDict()
        self.notes = []
        self.rows = []      # (old path, new path) for every file, for show

    @property
    def has_changes(self):
        return bool(self.folder_moves or self.file_moves)


def with_real_paths(roots):
    """The music folders, and where they really are if they are reached
    through a link (the library stores files' real paths)."""
    roots = [root.rstrip("/") for root in roots]
    return list(dict.fromkeys(
        roots + [os.path.realpath(root) for root in roots]))


DISC_FOLDER = re.compile(r"^(?:cd|disc|disk)[\s_-]*\d+\b", re.IGNORECASE)


def _is_disc_level(part):
    """True if a folder level of a pattern is only a disc number."""
    fields = set(re.findall(r"%(\w+)%", part))
    return bool(fields & {"discnumber", "disc"}) and \
        fields <= {"discnumber", "disc", "disctotal"}


def _levels_replaced(folder, folder_parts, values):
    """How many folders above a file the pattern replaces. One for each
    level, except that a disc folder is added or taken away as needed."""
    current = os.path.basename(folder)
    in_disc = bool(DISC_FOLDER.match(current)) and \
        current != safe_name(values.get("album") or "")
    wants_disc = _is_disc_level(folder_parts[-1])
    return len(folder_parts) + (in_disc and not wants_disc) - \
        (wants_disc and not in_disc)


def _other_music(folder, chosen):
    """True if a folder holds music files that are not being renamed."""
    try:
        return any(tags.is_audio_file(name) and
                   os.path.join(folder, name) not in chosen
                   for name in os.listdir(folder))
    except OSError:
        return False


def music_folder_for(path, roots):
    """The music folder (from Preferences) that a file is in, or None."""
    for root in sorted(roots, key=len, reverse=True):
        root = root.rstrip("/")
        if path.startswith(root + "/"):
            return root
    return None


def plan_rename(files, file_pattern=None, folder_pattern=None,
                roots=(), exists=os.path.exists):
    """Work out a rename. 'files' is a list of (path, editable tags) and
    'roots' the music folders, which nothing may be moved out of."""
    plan = Plan()
    folder_parts = [part for part in (folder_pattern or "").split("/")
                    if part.strip()]
    targets = OrderedDict()          # old path -> (new folder, new name)

    for path, editable in files:
        values = pattern_values(editable)
        folder, name = os.path.split(path)
        new_folder, new_name = folder, name
        try:
            if file_pattern:
                stem = safe_name(evaluate(file_pattern, values))
                if not stem:
                    raise PatternError("The new name would be empty – "
                                       "check the tags.")
                new_name = stem + os.path.splitext(name)[1]
            if folder_parts:
                names = [safe_name(evaluate(part, values))
                         for part in folder_parts]
                if not all(names):
                    raise PatternError("A folder name would be empty – "
                                       "check the tags.")
                if _is_disc_level(folder_parts[-1]) and \
                        not values.get("discnumber"):
                    raise PatternError("This file has no disc number for "
                                       "the disc folder.")
                levels = folder.rstrip("/").split("/")
                replaced = _levels_replaced(folder, folder_parts, values)
                root = music_folder_for(path, roots)
                # Never rename the top of the file system or home folder.
                if len(levels) - replaced < (1 if root else 3):
                    raise PatternError("The folder pattern has more levels "
                                       "than this file's folders.")
                new_folder = "/".join(levels[:len(levels) - replaced] +
                                      names)
                if root and new_folder != root and \
                        not new_folder.startswith(root + "/"):
                    depth = len(folder[len(root):].strip("/").split("/"))
                    raise PatternError(
                        f"Would leave your music folder: the pattern has "
                        f"{replaced} folder levels but this file is only "
                        f"{depth} folder{'s' if depth != 1 else ''} deep "
                        f"inside {root}.")
        except PatternError as error:
            plan.problems[path] = str(error)
            new_folder, new_name = folder, name
        targets[path] = (new_folder, new_name)

    # Group files by the folder they are in now. If every file in a folder
    # is heading for the same new folder, the folder itself is renamed, so
    # cover images and other files go with it.
    by_folder = OrderedDict()
    for path, (new_folder, _name) in targets.items():
        by_folder.setdefault(os.path.dirname(path), set()).add(new_folder)

    renamed_folders = {}
    for folder, destinations in by_folder.items():
        destination = next(iter(destinations))
        if len(destinations) == 1 and destination != folder:
            into_disc = DISC_FOLDER.match(os.path.basename(destination)) \
                and not DISC_FOLDER.match(os.path.basename(folder))
            if into_disc and (_inside(destination, folder) or
                              _other_music(folder, targets)):
                # A new disc folder: only these tracks go into it.
                plan.notes.append(
                    f"The tracks are moved into “{destination}”; any other "
                    f"files, such as a cover image, stay in “{folder}”.")
            elif destination in renamed_folders.values():
                # Another folder is becoming this one: join it there.
                plan.notes.append(
                    f"The files in “{folder}” are moved into "
                    f"“{destination}” with the others; any other files "
                    f"stay put.")
            elif exists(destination) and \
                    os.path.realpath(destination) != os.path.realpath(folder):
                # The folder already exists: move the files into it.
                plan.notes.append(
                    f"“{destination}” already exists, so the files are "
                    f"moved into it; other files stay in “{folder}”.")
            elif _inside(destination, folder):
                plan.problems[folder] = ("A folder cannot be moved inside "
                                         "itself.")
            else:
                renamed_folders[folder] = destination
        elif len(destinations) > 1:
            plan.notes.append(
                f"The files in “{folder}” are going to different folders, "
                f"so they are moved one by one; any other files stay put.")

    # Deepest folders first, so a disc folder moves before its album.
    plan.folder_moves = sorted(renamed_folders.items(),
                               key=lambda move: -move[0].count("/"))

    # The files themselves
    final_paths = {}
    for path, (new_folder, new_name) in targets.items():
        final = os.path.join(new_folder, new_name)
        plan.rows.append((path, final))
        if final in final_paths:
            message = (f"Two files would both become "
                       f"“{os.path.basename(final)}”.")
            plan.problems[path] = message
            plan.problems[final_paths[final]] = message
        final_paths[final] = path

    sources = set(targets)
    for path, final in plan.rows:
        if final == path:
            continue
        old_folder = os.path.dirname(path)
        # Where the file will be once its folder has been renamed
        current = path
        if old_folder in renamed_folders:
            current = os.path.join(renamed_folders[old_folder],
                                   os.path.basename(path))
        if final != current:
            if exists(final) and final not in sources and \
                    os.path.realpath(final) != os.path.realpath(path):
                plan.problems[path] = (f"“{os.path.basename(final)}” "
                                       f"already exists there.")
            plan.file_moves.append((path, final))
    return plan


def _inside(child, parent):
    return child.startswith(parent.rstrip("/") + "/")


# --------------------------------------------------------------------------
# Carrying out a rename
# --------------------------------------------------------------------------

def carry_out(plan, keep_folders=()):
    """Do the renaming. Returns (mapping of every old path to its new path,
    list of failure messages). Folders listed in 'keep_folders' (the music
    folders) are never removed even if they end up empty."""
    moved = {}               # old file or folder path -> new path
    failures = []
    log = []

    for old, new in plan.folder_moves:
        try:
            os.makedirs(os.path.dirname(new), exist_ok=True)
            os.rename(old, new)
            moved[old] = new
            log.append(("folder", old, new))
            _remove_empty_parents(os.path.dirname(old), keep_folders)
        except OSError as error:
            failures.append(f"{old}: {error.strerror}")

    def now_at(path):
        """Where a file is now, after the folder moves."""
        for old, new in moved.items():
            if path.startswith(old.rstrip("/") + "/"):
                return new + path[len(old.rstrip("/")):]
        return path

    # Two steps (via a temporary name) so files can swap names safely.
    stage = []
    for index, (old, final) in enumerate(plan.file_moves):
        current = now_at(old)
        temporary = os.path.join(os.path.dirname(current),
                                 f".spearmint-renaming-{os.getpid()}-{index}")
        try:
            os.rename(current, temporary)
            stage.append((old, current, temporary, final))
        except OSError as error:
            failures.append(f"{os.path.basename(old)}: {error.strerror}")
    for old, current, temporary, final in stage:
        try:
            os.makedirs(os.path.dirname(final), exist_ok=True)
            os.rename(temporary, final)
            moved[old] = final
            log.append(("file", current, final))
            _remove_empty_parents(os.path.dirname(current), keep_folders)
        except OSError as error:
            failures.append(f"{os.path.basename(old)}: {error.strerror}")
            try:
                os.rename(temporary, current)       # put it back
            except OSError:
                failures.append(f"{os.path.basename(old)} was left as "
                                f"{temporary}")
    _write_log(log)
    return moved, failures


def map_path(path, moved):
    """Where a path ends up after a rename (files, or anything inside a
    renamed folder)."""
    if path in moved:
        return moved[path]
    for old, new in moved.items():
        prefix = old.rstrip("/") + "/"
        if path.startswith(prefix):
            return new + "/" + path[len(prefix):]
    return path


def _remove_empty_parents(folder, keep_folders):
    keep = {os.path.realpath(k) for k in keep_folders}
    home = os.path.realpath(os.path.expanduser("~"))
    while folder and folder != "/":
        real = os.path.realpath(folder)
        if real in keep or real == home:
            return
        try:
            os.rmdir(folder)               # only succeeds if it is empty
        except OSError:
            return
        folder = os.path.dirname(folder)


def _write_log(entries):
    """Keep a record, so a rename can always be undone by hand."""
    if not entries:
        return
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(RENAME_LOG, "a", encoding="utf-8") as handle:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            for kind, old, new in entries:
                handle.write(json.dumps({"when": stamp, "kind": kind,
                                         "from": old, "to": new},
                                        ensure_ascii=False) + "\n")
    except OSError:
        pass


def read_files(paths):
    """Read the tags the patterns need. Returns (files, unreadable)."""
    files, unreadable = [], []
    for path in paths:
        try:
            files.append((path, tags.read_editable(path)))
        except tags.TagError as error:
            unreadable.append(f"{os.path.basename(path)}: {error}")
    return files, unreadable
