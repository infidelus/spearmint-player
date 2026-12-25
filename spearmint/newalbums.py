"""The Albums Needing Tags window.

Lists albums (folders) whose tracks are missing basic tags - no album, no
artist, titles that are just the file names, or no track numbers - so they
can be looked up on MusicBrainz (with their cover) one by one. Spearmint
offers this when new albums arrive in the library, and it can be opened
for the whole library from the File menu.
"""

import os
import re

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Pango  # noqa: E402

from spearmint.renamer import music_folder_for  # noqa: E402


class AlbumsNeedingTagsDialog(Gtk.Dialog):
    """'actions' supplies look_up(tracks, parent), which updates the
    tracks' paths if their files were renamed, edit(tracks, parent),
    ignore(folder) and recheck(tracks) -> missing list (empty if fixed)."""

    def __init__(self, parent, albums, roots, actions):
        super().__init__(title="Albums Needing Tags", transient_for=parent,
                         modal=True)
        self.actions = actions
        self.roots = roots
        self.albums = {folder: (tracks, missing)
                       for folder, tracks, missing in albums}
        self.set_default_size(820, 480)
        self.add_button("_Close", Gtk.ResponseType.CLOSE)

        box = self.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)
        self.heading = Gtk.Label(xalign=0, wrap=True)
        box.pack_start(self.heading, False, False, 0)

        # folder (shown), tracks, missing, folder (full)
        self.store = Gtk.ListStore(str, str, str, str)
        self.view = Gtk.TreeView(model=self.store)
        self.view.set_enable_search(False)
        for title, index, expand in (("Album folder", 0, True),
                                     ("Tracks", 1, False),
                                     ("Missing", 2, True)):
            renderer = Gtk.CellRendererText(
                ellipsize=Pango.EllipsizeMode.START if index == 0
                else Pango.EllipsizeMode.END)
            column = Gtk.TreeViewColumn(title, renderer, text=index)
            column.set_expand(expand)
            column.set_resizable(True)
            self.view.append_column(column)
        self.view.connect("row-activated", lambda *_: self._look_up())
        self.view.get_selection().connect("changed",
                                          lambda *_: self._update_buttons())
        scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        scroller.add(self.view)
        box.pack_start(scroller, True, True, 0)

        buttons = Gtk.Box(spacing=6)
        self.look_up_button = Gtk.Button.new_with_mnemonic(
            "_Look Up on MusicBrainz…")
        self.look_up_button.get_style_context().add_class("suggested-action")
        self.look_up_button.connect("clicked", lambda *_: self._look_up())
        self.edit_button = Gtk.Button.new_with_mnemonic("_Edit Tags…")
        self.edit_button.connect("clicked", lambda *_: self._edit())
        self.ignore_button = Gtk.Button.new_with_mnemonic("_Ignore")
        self.ignore_button.set_tooltip_text(
            "Leave this album as it is and stop offering to tag it")
        self.ignore_button.connect("clicked", lambda *_: self._ignore())
        for button in (self.look_up_button, self.edit_button):
            buttons.pack_start(button, False, False, 0)
        buttons.pack_end(self.ignore_button, False, False, 0)
        box.pack_start(buttons, False, False, 0)

        self._fill()
        self.show_all()

    # ---- the list -----------------------------------------------------------

    def _short(self, folder):
        root = music_folder_for(folder + "/", self.roots)
        return folder[len(root) + 1:] if root else folder

    def _fill(self, select=None):
        self.store.clear()
        for folder, (tracks, missing) in sorted(self.albums.items()):
            it = self.store.append([self._short(folder), str(len(tracks)),
                                    ", ".join(missing).capitalize(),
                                    folder])
            if folder == select:
                self.view.get_selection().select_iter(it)
        count = len(self.albums)
        if count:
            self.heading.set_markup(
                f"<b>{count:,} album{'s' if count != 1 else ''} with "
                f"missing tags.</b> Choose one and look it up on "
                f"MusicBrainz: you will see the matches and the cover, and "
                f"review every change before anything is written.")
            if self.view.get_selection().count_selected_rows() == 0:
                self.view.get_selection().select_path(
                    Gtk.TreePath.new_first())
        else:
            self.heading.set_markup("<b>All done</b> – every album here now "
                                    "has its basic tags.")
        self._update_buttons()

    def _selected(self):
        model, it = self.view.get_selection().get_selected()
        return model[it][3] if it else None

    def _update_buttons(self):
        has = self._selected() is not None
        for button in (self.look_up_button, self.edit_button,
                       self.ignore_button):
            button.set_sensitive(has)

    # ---- actions ------------------------------------------------------------

    def _after(self, folder):
        """Check an album again after it has been worked on."""
        tracks, _missing = self.albums[folder]
        missing = self.actions.recheck(tracks)
        following = self._following(folder)
        if missing:
            # The album may have moved, if it was renamed after a look-up.
            del self.albums[folder]
            folder = os.path.dirname(tracks[0]["path"])
            self.albums[folder] = (tracks, missing)
            self._fill(select=folder)
        else:
            del self.albums[folder]
            self._fill(select=following)

    def _following(self, folder):
        names = sorted(self.albums)
        index = names.index(folder)
        rest = names[index + 1:] + names[:index]
        return rest[0] if rest else None

    def _look_up(self):
        folder = self._selected()
        if folder:
            self.actions.look_up(self.albums[folder][0], self)
            self._after(folder)

    def _edit(self):
        folder = self._selected()
        if folder:
            self.actions.edit(self.albums[folder][0], self)
            self._after(folder)

    def _ignore(self):
        folder = self._selected()
        if folder:
            following = self._following(folder)
            self.actions.ignore(folder)
            del self.albums[folder]
            self._fill(select=following)


def guess_from_folders(path):
    """(artist, album) guessed from a file's folders: …/Artist/Album/file,
    skipping a disc folder such as …/Album/CD1/file."""
    folder = os.path.dirname(path)
    if re.match(r"^(cd|disc|disk)\s*\d+$", os.path.basename(folder),
                re.IGNORECASE):
        folder = os.path.dirname(folder)
    return os.path.basename(os.path.dirname(folder)), \
        os.path.basename(folder)
