"""The tag editor and the 'review changes' window.

Editing works in two steps so nothing is changed by accident:

1. The editor shows the tags of the selected tracks. With several tracks
   selected, a field whose value differs between them is left blank with
   a note, and is only changed if you type something into it.
2. When you click Save, a review window lists every change file by file
   (old value and new value). Nothing is written until you confirm.
"""

import os

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from spearmint import tags  # noqa: E402

# Genres offered in the drop-down list, besides those already in the library.
COMMON_GENRES = (
    "Alternative", "Ambient", "Blues", "Classical", "Country", "Dance",
    "Electronic", "Folk", "Funk", "Hip-Hop", "Indie", "Jazz", "Metal",
    "Pop", "Punk", "R&B", "Reggae", "Rock", "Soul", "Soundtrack",
)

NUMBER_FIELDS = ("tracknumber", "tracktotal", "discnumber", "disctotal")

# Extra answers the tag editor can give, besides OK and Cancel
RESPONSE_PREVIOUS = 1
RESPONSE_NEXT = 2
MIXED_HINT = "(different values – leave blank to keep them)"


class TagEditorDialog(Gtk.Dialog):
    """Edit the tags of one or more files.

    'originals' is a list of (path, {field: value}) in display order.

    'position' (index, total) adds Previous and Next buttons for moving
    through a list one track at a time; the editor then answers
    RESPONSE_PREVIOUS or RESPONSE_NEXT. 'tab' is the tab to start on.

    'settings' (Spearmint's settings) lets the Lyrics tab look lyrics up
    online, saving them the way the Preferences say.
    """

    def __init__(self, parent, originals, genres=(), position=None, tab=0,
                 settings=None):
        super().__init__(title="Edit Tags", transient_for=parent, modal=True)
        self.genres = genres
        self.settings = settings
        self.position = None
        self.found_lrc = None
        self._lyrics_generation = 0
        self.set_default_size(640, -1)
        self.add_buttons("_Cancel", Gtk.ResponseType.CANCEL,
                         "_Save…", Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)
        self.connect("key-press-event", self._on_key)
        box = self.get_content_area()
        box.set_border_width(12)
        box.set_spacing(12)
        self.load(originals, position, tab)

    def load(self, originals, position=None, tab=0):
        """Show the tags of some files. Called again, with the next track's
        tags, when moving through a list, so the window stays open."""
        box = self.get_content_area()
        # Remove the previous track's fields - but only what was added here:
        # the window's Cancel and Save buttons live in the same box.
        for child in getattr(self, "_loaded_widgets", []):
            child.destroy()
        before = set(box.get_children())
        count = len(originals)
        genres = self.genres
        self.set_title("Edit Tags" if count == 1
                       else f"Edit Tags ({count} tracks)")
        self.originals = originals
        self.entries = {}
        self.edited = set()          # fields the user has typed in
        self.mixed = set()           # fields whose values differ
        self.auto_number = False
        self.found_lrc = None        # synced lyrics for a .lrc file
        self._lyrics_generation += 1  # ignore a lookup for another track

        # What is being edited
        heading = Gtk.Label(xalign=0)
        heading.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        if count == 1:
            path = originals[0][0]
            heading.set_markup(
                f"<b>{_escape(os.path.basename(path))}</b>\n"
                f"<small>{_escape(os.path.dirname(path))}</small>")
            heading.set_tooltip_text(path)
        else:
            heading.set_markup(
                f"<b>Editing {count:,} tracks</b>\n<small>Fields you leave "
                f"alone are not changed.</small>")
        header = Gtk.Box(spacing=6)
        header.pack_start(heading, True, True, 0)
        self.position = position
        if position:
            index, total = position
            self.previous_button = self._nav_button(
                "go-up-symbolic", "Previous track (Alt+Up)",
                RESPONSE_PREVIOUS, index > 0)
            counter = Gtk.Label(label=f"Track {index + 1:,} of {total:,}")
            counter.get_style_context().add_class("dim-label")
            self.next_button = self._nav_button(
                "go-down-symbolic", "Next track (Alt+Down)",
                RESPONSE_NEXT, index < total - 1)
            nav = Gtk.Box(spacing=0)
            nav.get_style_context().add_class("linked")
            nav.pack_start(self.previous_button, False, False, 0)
            nav.pack_start(self.next_button, False, False, 0)
            header.pack_end(nav, False, False, 0)
            header.pack_end(counter, False, False, 6)
        box.pack_start(header, False, False, 0)

        # The usual fields on the first tab, the extra ones (as filled in
        # by MusicBrainz) on the others.
        notebook = Gtk.Notebook()
        self.notebook = notebook
        box.pack_start(notebook, True, True, 0)
        # Keep the cursor on the tab when switching, so a text box does not
        # take it and hide its "different values" hint.
        notebook.connect("switch-page", lambda nb, *_: GLib.idle_add(
            lambda: (nb.grab_focus(), False)[1]))
        grid = self._page(notebook, "Main")

        row = 0
        for field in ("title", "artist", "albumartist", "album"):
            self._add_row(grid, row, field, self._entry(field))
            row += 1

        # Year, genre
        self._add_row(grid, row, "year", self._entry(field="year", width=11),
                      expand=False)
        row += 1
        genre_combo = Gtk.ComboBoxText.new_with_entry()
        for genre in sorted(set(COMMON_GENRES) | set(genres),
                            key=str.casefold):
            genre_combo.append_text(genre)
        self._setup_entry("genre", genre_combo.get_child())
        self._add_row(grid, row, "genre", genre_combo)
        row += 1

        # Track and disc: "3 of 12"
        for number, total, label in (
                ("tracknumber", "tracktotal", "_Track:"),
                ("discnumber", "disctotal", "_Disc:")):
            pair = Gtk.Box(spacing=6)
            first = self._entry(number, width=5)
            pair.pack_start(first, False, False, 0)
            pair.pack_start(Gtk.Label(label="of"), False, False, 0)
            pair.pack_start(self._entry(total, width=5), False, False, 0)
            if number == "tracknumber" and count > 1:
                button = Gtk.Button.new_with_mnemonic("_Number Tracks")
                button.set_tooltip_text(
                    "Number the selected tracks 1, 2, 3… in the order "
                    "they are listed, with the total set to "
                    f"{count}")
                button.connect("clicked", self._on_number_tracks)
                pair.pack_start(button, False, False, 6)
            self._add_row(grid, row, number, pair, label=label)
            row += 1

        for field in ("composer", "comment"):
            self._add_row(grid, row, field, self._entry(field))
            row += 1

        # Lyrics, on a tab of their own
        lyrics_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                              spacing=6)
        lyrics_page.set_border_width(12)
        notebook.append_page(lyrics_page, Gtk.Label(label="Lyrics"))
        lyrics_area = TextArea()
        self._setup_entry("lyrics", lyrics_area)
        lyrics_page.pack_start(lyrics_area, True, True, 0)
        note = Gtk.Label(
            label="Time-synced lyrics have a time at the start of each "
                  "line, e.g. “[00:12.85] Here come old flat top”.",
            xalign=0, wrap=True)
        note.get_style_context().add_class("dim-label")
        lyrics_page.pack_start(note, False, False, 0)
        if count == 1 and self.settings is not None:
            lyrics_page.pack_start(self._lyrics_buttons(), False, False, 0)

        from spearmint.extratags import GROUPS, MULTI_VALUED
        for title, fields in GROUPS:
            page = self._page(notebook, title)
            row = 0
            for field in fields:
                entry = self._entry(field)
                if field in MULTI_VALUED:
                    entry.set_tooltip_text(
                        "Separate several values with a semicolon (;)")
                self._add_row(page, row, field, entry)
                row += 1
            if title == "Credits":
                note = Gtk.Label(
                    label="Separate several names with a semicolon, e.g. "
                          "“Geoff Emerick; Phil McDonald”. Performers are "
                          "written as “Name (instrument)”.",
                    xalign=0, wrap=True, max_width_chars=60)
                note.get_style_context().add_class("dim-label")
                page.attach(note, 0, row, 2, 1)
            elif title == "MusicBrainz IDs":
                note = Gtk.Label(
                    label="These link your files to MusicBrainz. It is best "
                          "to leave them as MusicBrainz set them.",
                    xalign=0, wrap=True, max_width_chars=60)
                note.get_style_context().add_class("dim-label")
                page.attach(note, 0, row, 2, 1)

        self._loaded_widgets = [child for child in box.get_children()
                                if child not in before]
        self.show_all()
        if tab:
            notebook.set_current_page(tab)
            return
        # Start in the first field that has a single value: a text box
        # hides its "different values" hint while the cursor is in it.
        for field in tags.EDIT_FIELDS:
            if field not in self.mixed:
                self.entries[field].grab_focus()
                break

    # ---- looking lyrics up ----------------------------------------------

    def _lyrics_buttons(self):
        """Find Online and Search… buttons, with a line for progress."""
        row = Gtk.Box(spacing=6)
        find = Gtk.Button.new_with_mnemonic("_Find Online")
        find.set_tooltip_text(
            "Look the lyrics up on lrclib.net, using the artist, title and "
            "album on the Main tab")
        find.connect("clicked", lambda *_: self._find_lyrics())
        search = Gtk.Button.new_with_mnemonic("Searc_h…")
        search.set_tooltip_text(
            "Search for the lyrics by hand and choose the right ones (for "
            "when Find Online finds nothing, or the wrong song)")
        search.connect("clicked", lambda *_: self._search_lyrics())
        self.lyrics_spinner = Gtk.Spinner()
        self.lyrics_status = Gtk.Label(xalign=0, wrap=True)
        self.lyrics_status.get_style_context().add_class("dim-label")
        row.pack_start(find, False, False, 0)
        row.pack_start(search, False, False, 0)
        row.pack_start(self.lyrics_spinner, False, False, 0)
        row.pack_start(self.lyrics_status, True, True, 0)
        self.lyrics_find_button = find
        return row

    def _track_for_lyrics(self):
        """The track as it stands in the editor (the artist or title may
        just have been corrected), with its length from the file."""
        path = self.originals[0][0]
        try:
            duration = tags.read_tags(path).get("duration") or 0
        except Exception:                 # the length only helps matching
            duration = 0

        def text(field):
            return self.entries[field].get_text().strip()
        return {"path": path, "artist": text("artist"),
                "title": text("title"), "album": text("album"),
                "duration": duration}

    def _find_lyrics(self):
        from spearmint import lyrics
        from spearmint.lookupdialog import run_in_background
        track = self._track_for_lyrics()
        if not track["artist"] or not track["title"]:
            self.lyrics_status.set_text(
                "The track needs an artist and a title (on the Main tab) "
                "to look its lyrics up.")
            return
        generation = self._lyrics_generation
        self.lyrics_find_button.set_sensitive(False)
        self.lyrics_spinner.start()
        self.lyrics_status.set_text("Looking for lyrics online…")

        def on_wait(seconds):
            GLib.idle_add(lambda: (self.lyrics_status.set_text(
                f"The lyrics service is busy – trying again in "
                f"{seconds:.0f} seconds…"), False)[1])

        def done(found, error):
            if generation != self._lyrics_generation:
                return                    # moved on to another track
            self.lyrics_find_button.set_sensitive(True)
            self.lyrics_spinner.stop()
            if error:
                self.lyrics_status.set_text(error)
            elif not found or not (found["plain"] or found["synced"]):
                self.lyrics_status.set_text(
                    "This seems to be an instrumental." if found else
                    "No lyrics found. Try Search… with a different artist "
                    "or title.")
            else:
                self._use_lyrics(found)

        run_in_background(lambda: lyrics.find(
            track["artist"], track["title"], track["album"],
            track["duration"], on_wait=on_wait), done)

    def _search_lyrics(self):
        from spearmint.lyricssearch import LyricsSearchDialog
        dialog = LyricsSearchDialog(self, self._track_for_lyrics())
        chosen = None
        if dialog.run() == Gtk.ResponseType.OK and dialog.chosen:
            chosen = dict(dialog.chosen)
        dialog.destroy()
        if chosen:
            self._use_lyrics(chosen)

    def _use_lyrics(self, found):
        """Put lyrics that were found into the box, in the form the
        Preferences ask for. They are saved, like any other change, when
        you click Save."""
        from spearmint import lyrics
        from spearmint.musicbrainz import plain_punctuation
        plain, synced = found["plain"] or "", found["synced"] or ""
        if self.settings.get("mb_plain_punctuation"):
            plain, synced = plain_punctuation(plain), plain_punctuation(synced)
        if synced and self.settings.get("lyrics_embed_synced"):
            text = synced
        else:
            text = plain or lyrics.to_plain(synced)
        self.entries["lyrics"].set_text(text)
        self.found_lrc = synced if synced and \
            self.settings.get("lyrics_save_lrc") else None
        kind = "Time-synced lyrics" if text == synced else "Lyrics"
        self.lyrics_status.set_text(
            f"{kind} found. Check them, then click Save to keep them.")

    # ---- moving through a list ------------------------------------------

    def _nav_button(self, icon, tooltip, response, enabled):
        button = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
        button.set_tooltip_text(tooltip)
        button.set_sensitive(enabled)
        button.connect("clicked", lambda *_: self.response(response))
        return button

    def _on_key(self, _dialog, event):
        from gi.repository import Gdk
        if self.position and event.state & Gdk.ModifierType.MOD1_MASK:
            if event.keyval == Gdk.KEY_Up and \
                    self.previous_button.get_sensitive():
                self.response(RESPONSE_PREVIOUS)
                return True
            if event.keyval == Gdk.KEY_Down and \
                    self.next_button.get_sensitive():
                self.response(RESPONSE_NEXT)
                return True
        return False

    @property
    def current_tab(self):
        return self.notebook.get_current_page()

    # ---- building -------------------------------------------------------

    @staticmethod
    def _page(notebook, title):
        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        grid.set_border_width(12)
        notebook.append_page(grid, Gtk.Label(label=title))
        return grid

    def _entry(self, field, width=None):
        entry = Gtk.Entry(activates_default=True)
        if width:
            entry.set_width_chars(width)
        if field in NUMBER_FIELDS:
            entry.set_input_purpose(Gtk.InputPurpose.DIGITS)
        if not width:
            entry.set_hexpand(True)
        self._setup_entry(field, entry)
        return entry

    def _setup_entry(self, field, entry):
        values = {original[1].get(field, "")
                  for original in self.originals}
        if len(values) == 1:
            entry.set_text(values.pop())
        else:
            self.mixed.add(field)
            entry.set_placeholder_text(
                "mixed" if field in NUMBER_FIELDS else MIXED_HINT)
        entry.connect("changed", lambda *_: self.edited.add(field))
        self.entries[field] = entry

    def _add_row(self, grid, row, field, widget, label=None, expand=True):
        text = label or f"_{tags.field_name(field)}:"
        caption = Gtk.Label.new_with_mnemonic(text)
        caption.set_xalign(1)
        caption.set_mnemonic_widget(self.entries[field])
        grid.attach(caption, 0, row, 1, 1)
        if not expand:
            holder = Gtk.Box()
            holder.pack_start(widget, False, False, 0)
            widget = holder
        grid.attach(widget, 1, row, 1, 1)

    def _on_number_tracks(self, _button):
        self.auto_number = True
        for field in ("tracknumber", "tracktotal"):
            entry = self.entries[field]
            entry.set_text("")
            entry.set_placeholder_text("auto")
            entry.set_sensitive(False)

    # ---- results --------------------------------------------------------

    def validate(self):
        """Return an error message, or None if everything is fine."""
        for field in NUMBER_FIELDS:
            text = self.entries[field].get_text().strip()
            if text and not text.isdigit():
                return (f"“{tags.FIELD_NAMES[field]}” must be a whole "
                        f"number (or left blank).")
        return None

    def changes(self):
        """Work out what would change: {path: {field: (old, new)}}.
        Files with nothing to change are left out."""
        result = {}
        count = len(self.originals)
        for index, (path, original) in enumerate(self.originals):
            wanted = {}
            for field, entry in self.entries.items():
                if self.auto_number and field in ("tracknumber",
                                                  "tracktotal"):
                    continue
                if field in self.mixed and field not in self.edited:
                    continue
                text = entry.get_text().strip()
                if field in NUMBER_FIELDS and text:
                    text = str(int(text))      # '03' becomes '3'
                wanted[field] = text
            if self.auto_number:
                wanted["tracknumber"] = str(index + 1)
                wanted["tracktotal"] = str(count)
            differences = {
                field: (original.get(field, ""), new)
                for field, new in wanted.items()
                if new != original.get(field, "")
            }
            if differences:
                result[path] = differences
        if self.found_lrc:
            # Synced lyrics found on the Lyrics tab, also saved as a .lrc
            # file beside the track (if the Preferences say so).
            from spearmint import lyrics
            path = self.originals[0][0]
            old = lyrics.read_lrc_file(path)
            if self.found_lrc != old:
                result[lyrics.lrc_path(path)] = {
                    "lrc_file": (old, self.found_lrc)}
        return result


class TextArea(Gtk.Box):
    """A scrolling, multi-line text box that can stand in for a Gtk.Entry
    in the tag editor (for lyrics)."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.hint = Gtk.Label(xalign=0)
        self.hint.get_style_context().add_class("dim-label")
        self.pack_start(self.hint, False, False, 0)
        self.view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD)
        self.view.set_left_margin(6)
        self.view.set_right_margin(6)
        scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        scroller.set_size_request(-1, 260)
        scroller.add(self.view)
        self.pack_start(scroller, True, True, 0)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.show_all()
        self.hint.set_no_show_all(True)
        self.hint.hide()

    def get_text(self):
        buffer = self.view.get_buffer()
        return buffer.get_text(buffer.get_start_iter(),
                               buffer.get_end_iter(), False)

    def set_text(self, text):
        self.view.get_buffer().set_text(text or "")

    def set_placeholder_text(self, text):
        self.hint.set_text(text.strip("()").capitalize() + ".")
        self.hint.show()

    def connect(self, signal, callback, *args):
        if signal == "changed":
            return self.view.get_buffer().connect(
                "changed", lambda _buffer: callback(self, *args))
        return super().connect(signal, callback, *args)

    def grab_focus(self):
        self.view.grab_focus()


def summarise_lyrics(text):
    """A one-line summary of some lyrics, for the review table."""
    from spearmint import lyrics
    if not text:
        return ""
    synced = lyrics.is_synced(text)
    lines = [line for line in lyrics.to_plain(text).splitlines()
             if line.strip()]
    first = lines[0] if lines else ""
    kind = "synced lyrics" if synced else "lyrics"
    return f"{len(lines)} lines of {kind}: {first}…"


class ReviewDialog(Gtk.Dialog):
    """Shows every change before anything is written, as a table with a row
    per file and a column per field, and lets you correct any value.

    * Double-click a value (or press F2) to change it.
    * To change a whole column, click its heading - which selects every
      track - then double-click any value in that column: what you type
      is used for all the selected tracks. Ctrl+click and Shift+click
      select just some of them.

    'originals' ({path: {field: value}}) lets values that are not changing
    be shown and edited too. After the dialogue closes, changes() gives
    the final set, including your corrections.
    """

    NOT_EDITABLE = ("cover", "folder_cover", "lyrics", "lrc_file")
    SUMMARISED = ("lyrics", "lrc_file")

    def __init__(self, parent, changes, action_label="_Write Tags",
                 heading=None, originals=None):
        super().__init__(title="Review Changes", transient_for=parent,
                         modal=True)
        self.set_default_size(980, 520)
        self.add_buttons("_Back", Gtk.ResponseType.CANCEL,
                         action_label, Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)
        self._original_changes = changes
        self._originals = originals or {}
        self._selected_before = []
        self._noted_at = 0

        # The fields that change anywhere, in a sensible order
        order = list(tags.EDIT_FIELDS)
        from spearmint.extratags import EXTRA_FIELDS
        order += list(EXTRA_FIELDS) + ["cover", "folder_cover"]
        present = {field for fields in changes.values() for field in fields}
        self.fields = [f for f in order if f in present] + \
            sorted(present - set(order))

        box = self.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)
        self.heading = Gtk.Label(xalign=0)
        self.heading_text = heading
        box.pack_start(self.heading, False, False, 0)
        hint = Gtk.Label(
            label="Double-click a value to change it. To change a whole "
                  "column, click its heading (this selects every track), "
                  "then double-click any value in it. Values about to "
                  "change are in bold; hover over one to see what it was.",
            xalign=0, wrap=True)
        hint.get_style_context().add_class("dim-label")
        box.pack_start(hint, False, False, 0)

        # path, file name, then for each field: new, old, weight, editable
        types = [str, str]
        for _field in self.fields:
            types += [str, str, int, bool]
        self.store = Gtk.ListStore(*types)
        for path, differences in changes.items():
            row = [path, os.path.basename(path)]
            for field in self.fields:
                if field in differences:
                    old, new = differences[field]
                    has_value = True
                else:
                    old = self._originals.get(path, {}).get(field)
                    has_value = old is not None
                    old = new = old or ""
                editable = has_value and field not in self.NOT_EDITABLE
                if field in self.SUMMARISED:
                    old, new = summarise_lyrics(old), summarise_lyrics(new)
                    if old == new and field in differences:
                        new += " (changed)"
                row += [new, old, self._weight(old, new), editable]
            self.store.append(row)

        self.view = Gtk.TreeView(model=self.store)
        self.view.set_enable_search(False)
        self.view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        self.view.set_has_tooltip(True)
        self.view.connect("query-tooltip", self._on_tooltip)
        self.view.connect("button-press-event", self._remember_selection)
        self.view.connect("key-press-event", self._on_key)

        file_column = Gtk.TreeViewColumn("File", Gtk.CellRendererText(
            ellipsize=Pango.EllipsizeMode.MIDDLE), text=1)
        file_column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        file_column.set_fixed_width(200)
        file_column.set_resizable(True)
        file_column.set_clickable(True)
        file_column.connect("clicked", lambda *_: self._select_all())
        self.view.append_column(file_column)

        self.columns = {}
        for index, field in enumerate(self.fields):
            base = 2 + index * 4
            renderer = Gtk.CellRendererText(
                ellipsize=Pango.EllipsizeMode.END)
            renderer.connect("edited", self._on_edited, field, base)
            renderer.connect("editing-started", self._on_editing_started)
            column = Gtk.TreeViewColumn(tags.field_name(field), renderer,
                                        text=base, weight=base + 2,
                                        editable=base + 3)
            column.set_resizable(True)
            column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
            column.set_fixed_width(110 if field in NUMBER_FIELDS else 190)
            column.set_clickable(True)
            column.connect("clicked", lambda *_: self._select_all())
            self.view.append_column(column)
            self.columns[column] = (field, base)

        scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        scroller.add(self.view)
        box.pack_start(scroller, True, True, 0)
        self.status = Gtk.Label(xalign=0)
        self.status.get_style_context().add_class("dim-label")
        box.pack_start(self.status, False, False, 0)
        self._update_heading()
        self.show_all()

    def add_option(self, label, active, tooltip):
        """Add a tick box under the table, and return it."""
        check = Gtk.CheckButton.new_with_mnemonic(label)
        check.set_active(active)
        check.set_tooltip_text(tooltip)
        self.get_content_area().pack_start(check, False, False, 0)
        check.show()
        return check

    @staticmethod
    def _weight(old, new):
        return Pango.Weight.BOLD if old != new else Pango.Weight.NORMAL

    # ---- selecting and editing ------------------------------------------

    def _select_all(self):
        self.view.get_selection().select_all()
        self.status.set_text(
            "Every track is selected: double-click any value in a column to "
            "change that column for all of them.")

    def _selected_paths(self):
        _model, paths = self.view.get_selection().get_selected_rows()
        return [p.get_indices()[0] for p in paths]

    def _remember_selection(self, _view, event):
        """Note which tracks are selected when a click begins.

        A double-click arrives as two clicks, and the first one narrows the
        selection down to the row clicked before the edit starts. So the
        selection is noted at the first click, and the second click of a
        double-click (which follows within moments) leaves it alone."""
        from gi.repository import Gdk
        if event.type != Gdk.EventType.BUTTON_PRESS:
            return False
        if self._noted_at and event.time - self._noted_at < 700:
            return False
        self._noted_at = event.time
        self._selected_before = self._selected_paths()
        return False

    def _on_editing_started(self, _renderer, editable, _path):
        if not self._selected_before:
            self._selected_before = self._selected_paths()
        editable.connect("editing-done", lambda *_: GLib.timeout_add(
            50, self._forget_selection))

    def _forget_selection(self):
        self._selected_before = []
        self._noted_at = 0
        return False

    def _on_key(self, view, event):
        from gi.repository import Gdk
        if event.keyval == Gdk.KEY_F2:
            path, column = view.get_cursor()
            if path is not None and column in self.columns:
                self._selected_before = self._selected_paths()
                view.set_cursor(path, column, True)
            return True
        return False

    def _on_edited(self, _renderer, path_text, text, field, base):
        text = text.strip()
        if field in NUMBER_FIELDS and text and not text.isdigit():
            self.status.set_text(
                f"“{tags.field_name(field)}” must be a whole number.")
            return
        if field in NUMBER_FIELDS and text:
            text = str(int(text))
        index = int(path_text)
        rows = self._selected_before if index in self._selected_before \
            else [index]
        changed = 0
        for row_index in rows:
            row = self.store[row_index]
            if not row[base + 3]:          # nothing to edit for this file
                continue
            row[base] = text
            row[base + 2] = self._weight(row[base + 1], text)
            changed += 1
        # Show the tracks that were changed as selected again.
        selection = self.view.get_selection()
        for row_index in rows:
            selection.select_path(Gtk.TreePath(row_index))
        if changed > 1:
            self.status.set_text(f"Changed “{tags.field_name(field)}” "
                                 f"for {changed} tracks.")
        else:
            self.status.set_text("")
        self._update_heading()

    def _on_tooltip(self, view, x, y, keyboard, tooltip):
        found, x, y, model, path, it = view.get_tooltip_context(
            x, y, keyboard)
        if not found:
            return False
        bx, by = view.convert_widget_to_bin_window_coords(x, y)
        hit = view.get_path_at_pos(bx, by)
        if not hit or hit[1] not in self.columns:
            tooltip.set_text(model[it][0])        # the full path
            return True
        field, base = self.columns[hit[1]]
        new, old = model[it][base], model[it][base + 1]
        if new == old:
            return False
        tooltip.set_text(f"Was: {old or '(empty)'}\nWill be: "
                         f"{new or '(removed)'}")
        return True

    # ---- the result -------------------------------------------------------

    def changes(self):
        """{path: {field: (old, new)}} with your corrections; values put
        back to what they were are left out."""
        result = {}
        for row in self.store:
            path = row[0]
            differences = {}
            for index, field in enumerate(self.fields):
                base = 2 + index * 4
                new, old = row[base], row[base + 1]
                if field in self.NOT_EDITABLE:
                    original = self._original_changes.get(path, {})
                    if field in original:
                        differences[field] = original[field]
                elif new != old:
                    differences[field] = (old, new)
            if differences:
                result[path] = differences
        return result

    def _update_heading(self):
        changes = self.changes()
        files = len(changes)
        fields = sum(len(c) for c in changes.values())
        self.heading.set_markup(self.heading_text or (
            f"<b>{fields:,} change{'s' if fields != 1 else ''} to "
            f"{files:,} file{'s' if files != 1 else ''}</b> – check them "
            f"before they are written to your music files."))
        ok = self.get_widget_for_response(Gtk.ResponseType.OK)
        if ok is not None:
            ok.set_sensitive(bool(changes))


def _escape(text):
    return GLib.markup_escape_text(text)
