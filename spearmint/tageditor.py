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
MIXED_HINT = "(different values – leave blank to keep them)"


class TagEditorDialog(Gtk.Dialog):
    """Edit the tags of one or more files.

    'originals' is a list of (path, {field: value}) in display order.
    """

    def __init__(self, parent, originals, genres=()):
        count = len(originals)
        title = "Edit Tags" if count == 1 else f"Edit Tags ({count} tracks)"
        super().__init__(title=title, transient_for=parent, modal=True)
        self.originals = originals
        self.entries = {}
        self.edited = set()          # fields the user has typed in
        self.mixed = set()           # fields whose values differ
        self.auto_number = False
        self.set_default_size(560, -1)
        self.add_buttons("_Cancel", Gtk.ResponseType.CANCEL,
                         "_Save…", Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)

        box = self.get_content_area()
        box.set_border_width(12)
        box.set_spacing(12)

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
        box.pack_start(heading, False, False, 0)

        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        box.pack_start(grid, True, True, 0)

        row = 0
        for field in ("title", "artist", "albumartist", "album"):
            self._add_row(grid, row, field, self._entry(field))
            row += 1

        # Year, genre
        self._add_row(grid, row, "year", self._entry(field="year", width=6),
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

        self.show_all()
        # Start in the first field that has a single value: a text box
        # hides its "different values" hint while the cursor is in it.
        for field in tags.EDIT_FIELDS:
            if field not in self.mixed:
                self.entries[field].grab_focus()
                break

    # ---- building -------------------------------------------------------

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
        text = label or f"_{tags.FIELD_NAMES[field]}:"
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
        return result


class ReviewDialog(Gtk.Dialog):
    """Lists every change before anything is written."""

    def __init__(self, parent, changes, action_label="_Write Tags",
                 heading=None):
        super().__init__(title="Review Changes", transient_for=parent,
                         modal=True)
        self.set_default_size(760, 440)
        self.add_buttons("_Back", Gtk.ResponseType.CANCEL,
                         action_label, Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)
        box = self.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)

        files = len(changes)
        fields = sum(len(c) for c in changes.values())
        label = Gtk.Label(xalign=0)
        label.set_markup(heading or (
            f"<b>{fields:,} change{'s' if fields != 1 else ''} to "
            f"{files:,} file{'s' if files != 1 else ''}</b>\n<small>"
            "Check these before they are written to your music files."
            "</small>"))
        box.pack_start(label, False, False, 0)

        # file, field, old, new, is-file-row
        store = Gtk.TreeStore(str, str, str, str)
        for path, differences in changes.items():
            parent_row = store.append(
                None, [os.path.basename(path), "", "", ""])
            for field, (old, new) in differences.items():
                store.append(parent_row, [
                    "", tags.FIELD_NAMES.get(field, field),
                    old or "(empty)", new or "(removed)"])
        view = Gtk.TreeView(model=store)
        view.set_enable_search(False)
        for title, column_index in (("File", 0), ("Field", 1),
                                    ("Was", 2), ("Will be", 3)):
            renderer = Gtk.CellRendererText()
            column = Gtk.TreeViewColumn(title, renderer, text=column_index)
            column.set_resizable(True)
            if column_index == 0:
                # File names are on their own rows, so this column can
                # stay narrow; long names are shortened with '…'.
                renderer.set_property("ellipsize",
                                      Pango.EllipsizeMode.MIDDLE)
                column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
                column.set_fixed_width(230)
            elif column_index >= 2:
                renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
                column.set_expand(True)
            if column_index == 3:
                renderer.set_property("weight", Pango.Weight.BOLD)
            view.append_column(column)
        view.expand_all()
        scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        scroller.add(view)
        box.pack_start(scroller, True, True, 0)
        self.show_all()


def _escape(text):
    return GLib.markup_escape_text(text)
