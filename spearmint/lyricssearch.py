"""The Search for Lyrics window: look lyrics up by hand and pick the right
ones, for when the automatic search finds nothing (or the wrong song).

Lyrics are often filed under the singer rather than the composer, or under
a slightly different title, so the artist and title can be changed, and a
search on the title alone looks in every field.
"""

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from spearmint import lyrics  # noqa: E402
from spearmint.lookupdialog import run_in_background  # noqa: E402
from spearmint.widgets import format_time  # noqa: E402


class LyricsSearchDialog(Gtk.Dialog):

    def __init__(self, parent, track):
        super().__init__(title=f"Search for Lyrics – {track['title']}",
                         transient_for=parent, modal=True)
        self.track = track
        self.results = []
        self.chosen = None
        self._generation = 0
        self.set_default_size(900, 620)
        self.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        self.use_button = self.add_button("_Use These Lyrics",
                                          Gtk.ResponseType.OK)
        self.use_button.get_style_context().add_class("suggested-action")
        self.use_button.set_sensitive(False)

        box = self.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)

        row = Gtk.Box(spacing=6)
        box.pack_start(row, False, False, 0)
        self.artist_entry = self._labelled(row, "_Artist:",
                                           track.get("artist") or "")
        self.title_entry = self._labelled(row, "_Title:",
                                          track.get("title") or "")
        search_button = Gtk.Button.new_with_mnemonic("_Search")
        search_button.connect("clicked", lambda *_: self.search())
        row.pack_start(search_button, False, False, 0)
        for entry in (self.artist_entry, self.title_entry):
            entry.connect("activate", lambda *_: self.search())
        hint = Gtk.Label(
            label="Lyrics are often listed under the singer rather than the "
                  "composer, or with a slightly different title. Clear the "
                  "artist to search on the title alone.",
            xalign=0, wrap=True)
        hint.get_style_context().add_class("dim-label")
        box.pack_start(hint, False, False, 0)

        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        box.pack_start(paned, True, True, 0)

        # title, artist, album, length, kind, index, weight
        self.store = Gtk.ListStore(str, str, str, str, str, int, int)
        view = Gtk.TreeView(model=self.store)
        view.set_enable_search(False)
        for heading, index, width in (("Title", 0, 170), ("Artist", 1, 130),
                                      ("Album", 2, 150), ("Length", 3, 60),
                                      ("Lyrics", 4, 70)):
            renderer = Gtk.CellRendererText(
                ellipsize=Pango.EllipsizeMode.END)
            column = Gtk.TreeViewColumn(heading, renderer, text=index,
                                        weight=6)
            column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
            column.set_fixed_width(width)
            column.set_resizable(True)
            view.append_column(column)
        view.get_selection().connect("changed", self._on_selected)
        view.connect("row-activated", lambda *_: self.response(
            Gtk.ResponseType.OK) if self.chosen else None)
        results_scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        results_scroller.add(view)
        paned.pack1(results_scroller, True, False)

        self.preview = Gtk.TextView(editable=False, cursor_visible=False,
                                    wrap_mode=Gtk.WrapMode.WORD)
        self.preview.set_left_margin(8)
        self.preview.set_right_margin(8)
        preview_scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        preview_scroller.set_size_request(280, -1)
        preview_scroller.add(self.preview)
        paned.pack2(preview_scroller, True, False)
        paned.set_position(600)

        status = Gtk.Box(spacing=6)
        self.spinner = Gtk.Spinner()
        self.status = Gtk.Label(xalign=0)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        status.pack_start(self.spinner, False, False, 0)
        status.pack_start(self.status, True, True, 0)
        box.pack_start(status, False, False, 0)

        self.show_all()
        GLib.idle_add(lambda: (self.search(), False)[1])

    @staticmethod
    def _labelled(box, label, text):
        caption = Gtk.Label.new_with_mnemonic(label)
        entry = Gtk.Entry(text=text)
        entry.set_width_chars(24)
        caption.set_mnemonic_widget(entry)
        box.pack_start(caption, False, False, 0)
        box.pack_start(entry, True, True, 0)
        return entry

    def search(self):
        artist = self.artist_entry.get_text().strip()
        title = self.title_entry.get_text().strip()
        if not artist and not title:
            self.status.set_text("Type a title (and an artist if you "
                                 "like), then press Search.")
            return
        self._generation += 1
        generation = self._generation
        self.store.clear()
        self.results = []
        self._show_preview(None)
        self.spinner.start()
        self.status.set_text("Searching lrclib.net…")
        length = self.track.get("duration") or 0

        def done(results, error):
            if generation != self._generation:
                return
            self.spinner.stop()
            if error:
                self.status.set_text(error)
                return
            self.results = results
            for index, result in enumerate(results):
                kind = "synced" if result["synced"] else (
                    "plain" if result["plain"] else (
                        "instrumental" if result["instrumental"]
                        else "none"))
                # Results close to the track's length are in bold.
                close = length and abs(result["duration"] - length) <= 15
                self.store.append([
                    result["title"], result["artist"], result["album"],
                    format_time(result["duration"]), kind, index,
                    Pango.Weight.BOLD if close else Pango.Weight.NORMAL])
            if not results:
                self.status.set_text("Nothing found. Try fewer words, the "
                                     "singer's name, or just the title.")
            else:
                note = f" Those about the same length as your track " \
                       f"({format_time(length)}) are in bold." \
                    if length else ""
                self.status.set_text(f"{len(results)} found.{note} Choose "
                                     f"one to see its lyrics.")

        run_in_background(lambda: lyrics.search(artist, title), done)

    def _on_selected(self, selection):
        model, it = selection.get_selected()
        if it is None:
            self._show_preview(None)
            return
        self._show_preview(self.results[model[it][5]])

    def _show_preview(self, result):
        has_lyrics = bool(result and (result["plain"] or result["synced"]))
        self.chosen = result if has_lyrics else None
        self.use_button.set_sensitive(has_lyrics)
        if not has_lyrics:
            text = "" if result is None else \
                "(No lyrics for this one – it may be an instrumental.)"
        else:
            text = result["plain"] or lyrics.to_plain(result["synced"])
            if result["synced"]:
                text = "Time-synced lyrics\n\n" + text
        self.preview.get_buffer().set_text(text)
