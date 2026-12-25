"""The 'Look Up on MusicBrainz' window.

1. Search by barcode, or by artist and album (filled in from your tags).
2. Pick a release from the results. Releases with the same number of
   tracks as your files are listed first, in bold.
3. Check how your files line up with its tracks, and the cover.
4. 'Review Changes…' shows every change before anything is written.

All network work happens in the background so the window stays usable.
"""

import os
import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GdkPixbuf, GLib, Gtk, Pango  # noqa: E402

from spearmint import backup, lyrics, musicbrainz, tags  # noqa: E402
from spearmint.widgets import format_time, pixbuf_from_bytes  # noqa: E402

COVER_PREVIEW = 220


def run_in_background(work, done):
    """Run work() on another thread, then done(result, error) on this one."""
    def thread():
        try:
            result, error = work(), None
        except musicbrainz.MusicBrainzError as problem:
            result, error = None, str(problem)
        except lyrics.LyricsError as problem:
            result, error = None, str(problem)
        except backup.BackupError as problem:
            result, error = None, str(problem)
        except Exception as problem:            # never fail silently
            result, error = None, f"Something went wrong: {problem}"
        GLib.idle_add(lambda: (done(result, error), False)[1])
    threading.Thread(target=thread, daemon=True).start()


class LookupDialog(Gtk.Dialog):

    def __init__(self, parent, files, settings):
        count = len(files)
        super().__init__(title=f"Look Up on MusicBrainz ({count:,} "
                               f"track{'s' if count != 1 else ''})",
                         transient_for=parent, modal=True)
        self.files = files
        self.settings = settings
        self.release = None
        self.cover = None
        self.matches = []
        self._generation = 0
        self._filling_discs = False
        self.set_default_size(980, 680)
        self.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        self.review_button = self.add_button("_Review Changes…",
                                             Gtk.ResponseType.OK)
        self.review_button.get_style_context().add_class("suggested-action")
        self.review_button.set_sensitive(False)

        box = self.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)

        # ---- search row -------------------------------------------------
        first = files[0][1]
        search = Gtk.Box(spacing=6)
        box.pack_start(search, False, False, 0)
        self.barcode_entry = self._labelled(search, "_Barcode:", "", 15)
        self.barcode_entry.set_placeholder_text("e.g. 5099902987125")
        self.barcode_entry.set_input_purpose(Gtk.InputPurpose.DIGITS)
        search.pack_start(Gtk.Label(label="or"), False, False, 6)
        # Untagged files: guess from the folders (…/Artist/Album/file).
        from spearmint.newalbums import guess_from_folders
        folder_artist, folder_album = guess_from_folders(files[0][0])
        self.artist_entry = self._labelled(
            search, "_Artist:", first.get("albumartist") or
            first.get("artist") or folder_artist, 18)
        self.album_entry = self._labelled(
            search, "A_lbum:", first.get("album") or folder_album, 22)
        search_button = Gtk.Button.new_with_mnemonic("_Search")
        search_button.connect("clicked", lambda *_: self.search())
        search.pack_start(search_button, False, False, 0)
        for entry in (self.barcode_entry, self.artist_entry,
                      self.album_entry):
            entry.connect("activate", lambda *_: self.search())

        # ---- results ----------------------------------------------------
        # title, artist, date, country, format, tracks, label, catno,
        # barcode, id, weight
        self.results = Gtk.ListStore(str, str, str, str, str, str, str, str,
                                     str, str, int)
        self.results_view = Gtk.TreeView(model=self.results)
        self.results_view.set_enable_search(False)
        for title, index, width in (
                ("Title", 0, 200), ("Artist", 1, 150), ("Date", 2, 85),
                ("Country", 3, 60), ("Format", 4, 95), ("Tracks", 5, 50),
                ("Label", 6, 120), ("Cat. no.", 7, 100),
                ("Barcode", 8, 110)):
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            column = Gtk.TreeViewColumn(title, renderer, text=index,
                                        weight=10)
            column.set_resizable(True)
            column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
            column.set_fixed_width(width)
            column.set_expand(index in (0, 1))
            self.results_view.append_column(column)
        self.results_view.get_selection().connect(
            "changed", self._on_result_selected)
        scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        scroller.set_size_request(-1, 200)
        scroller.add(self.results_view)

        paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        paned.pack1(scroller, True, False)
        box.pack_start(paned, True, True, 0)

        # ---- the chosen release: track matches and cover ------------------
        lower = Gtk.Box(spacing=12)
        lower.set_margin_top(6)
        paned.pack2(lower, True, False)

        # your file, disc-track, MusicBrainz title, artist, length, weight
        self.match_store = Gtk.ListStore(str, str, str, str, str, int)
        match_view = Gtk.TreeView(model=self.match_store)
        match_view.set_enable_search(False)
        for title, index, expand in (("Your file", 0, True),
                                     ("#", 1, False),
                                     ("MusicBrainz title", 2, True),
                                     ("Artist", 3, True),
                                     ("Length", 4, False)):
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            column = Gtk.TreeViewColumn(title, renderer, text=index,
                                        weight=5)
            column.set_expand(expand)
            column.set_resizable(True)
            if index == 1:
                column.set_min_width(56)        # room for "2-10"
            match_view.append_column(column)
        match_scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        match_scroller.add(match_view)
        # For a set of discs: which one the files are (hidden otherwise)
        matches_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                              spacing=6)
        self.disc_row = Gtk.Box(spacing=6)
        disc_label = Gtk.Label.new_with_mnemonic("These files are _from:")
        self.disc_combo = Gtk.ComboBoxText()
        disc_label.set_mnemonic_widget(self.disc_combo)
        self.disc_combo.connect("changed", self._on_disc_chosen)
        self.disc_row.pack_start(disc_label, False, False, 0)
        self.disc_row.pack_start(self.disc_combo, False, False, 0)
        self.disc_row.show_all()
        self.disc_row.set_no_show_all(True)
        self.disc_row.hide()
        matches_box.pack_start(self.disc_row, False, False, 0)
        matches_box.pack_start(match_scroller, True, True, 0)
        lower.pack_start(matches_box, True, True, 0)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        lower.pack_start(side, False, False, 0)
        self.cover_image = Gtk.Image()
        self.cover_image.set_size_request(COVER_PREVIEW, COVER_PREVIEW)
        frame = Gtk.Frame()
        frame.add(self.cover_image)
        side.pack_start(frame, False, False, 0)
        self.cover_label = Gtk.Label(xalign=0.5)
        self.cover_label.get_style_context().add_class("dim-label")
        side.pack_start(self.cover_label, False, False, 0)

        self.embed_check = self._setting_check(
            side, "_Embed the cover in the files", "cover_embed")
        folder_name = settings.get("cover_folder_name") or "folder"
        self.folder_check = self._setting_check(
            side, f"Save it as {folder_name}.jpg in the album _folder",
            "cover_save_folder")
        self.original_year_check = self._setting_check(
            side, "Use the _original release date", "mb_original_year")
        self.only_empty_check = self._setting_check(
            side, "Only fill in _empty fields", "mb_only_empty")
        self.plain_check = self._setting_check(
            side, "Use _plain apostrophes and quotes", "mb_plain_punctuation")
        for check in (self.embed_check, self.folder_check,
                      self.original_year_check, self.only_empty_check,
                      self.plain_check):
            check.connect("toggled", lambda *_: self._update_ready())
        self.link = Gtk.LinkButton.new_with_label(
            musicbrainz.RELEASE_PAGE, "View on MusicBrainz")
        self.link.set_halign(Gtk.Align.START)
        self.link.set_sensitive(False)
        side.pack_start(self.link, False, False, 0)

        # ---- status ---------------------------------------------------
        status = Gtk.Box(spacing=6)
        self.spinner = Gtk.Spinner()
        self.status = Gtk.Label(xalign=0)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        status.pack_start(self.spinner, False, False, 0)
        status.pack_start(self.status, True, True, 0)
        box.pack_start(status, False, False, 0)

        self.show_all()
        self._show_cover(None)
        if self.album_entry.get_text() or self.artist_entry.get_text():
            GLib.idle_add(lambda: (self.search(), False)[1])
        else:
            self._set_status("Type a barcode, or an artist and album, "
                             "then press Search.")

    # ---- building helpers ----------------------------------------------

    @staticmethod
    def _labelled(box, label, text, width):
        caption = Gtk.Label.new_with_mnemonic(label)
        entry = Gtk.Entry(text=text)
        entry.set_width_chars(width)
        caption.set_mnemonic_widget(entry)
        box.pack_start(caption, False, False, 0)
        box.pack_start(entry, True, True, 0)
        return entry

    def _setting_check(self, box, label, key):
        check = Gtk.CheckButton.new_with_mnemonic(label)
        check.set_active(bool(self.settings.get(key)))
        check.connect("toggled",
                      lambda button: self.settings.set(key,
                                                       button.get_active()))
        box.pack_start(check, False, False, 0)
        return check

    def _set_status(self, text, busy=False):
        self.status.set_text(text)
        if busy:
            self.spinner.start()
        else:
            self.spinner.stop()

    # ---- searching ------------------------------------------------------

    def search(self):
        barcode = self.barcode_entry.get_text().strip()
        artist = self.artist_entry.get_text().strip()
        album = self.album_entry.get_text().strip()
        self._generation += 1
        generation = self._generation
        self.results.clear()
        self._clear_release()
        self._set_status("Searching MusicBrainz…", busy=True)
        count = len(self.files)

        def fits(result):
            """The same number of tracks, on the release or a disc of it."""
            return count == result["tracks"] or count in result["disc_tracks"]

        def done(results, error):
            if generation != self._generation:
                return
            if error:
                self._set_status(error)
                return
            for result in results:
                bold = fits(result)
                self.results.append([
                    result["title"], result["artist"], result["date"],
                    result["country"], result["formats"],
                    str(result["tracks"]), result["label"],
                    result["catno"], result["barcode"], result["id"],
                    Pango.Weight.BOLD if bold else Pango.Weight.NORMAL])
            if not results:
                self._set_status("Nothing found. Try fewer words, or check "
                                 "the spelling or barcode.")
                return
            matching = sum(1 for r in results if fits(r))
            self._set_status(
                f"{len(results)} release{'s' if len(results) != 1 else ''} "
                f"found; {matching} with {count} tracks (shown in bold). "
                f"Choose one to see how your files match it.")
            self.results_view.get_selection().select_path(
                Gtk.TreePath.new_first())

        run_in_background(
            lambda: musicbrainz.search_releases(
                barcode=barcode, artist=artist, album=album,
                track_count=count),
            done)

    # ---- one release ----------------------------------------------------

    def _clear_release(self):
        self.release = None
        self.cover = None
        self.matches = []
        self.match_store.clear()
        self.disc_row.hide()
        self._show_cover(None)
        self.link.set_sensitive(False)
        self.review_button.set_sensitive(False)

    def _on_result_selected(self, selection):
        model, it = selection.get_selected()
        if it is None:
            return
        release_id = model[it][9]
        self._generation += 1
        generation = self._generation
        self._clear_release()
        self._set_status("Fetching the track list and cover…", busy=True)
        size = int(self.settings.get("cover_size") or 1200)

        def work():
            release = musicbrainz.get_release(release_id)
            cover = musicbrainz.cover_art(release["id"], release["group_id"],
                                          size)
            return release, cover

        def done(result, error):
            if generation != self._generation:
                return
            if error:
                self._set_status(error)
                return
            self.release, self.cover = result
            self._show_release()

        run_in_background(work, done)

    def _show_release(self):
        release = self.release
        self.link.set_uri(musicbrainz.RELEASE_PAGE + release["id"])
        self.link.set_sensitive(True)
        self._show_cover(self.cover)
        self._fill_discs(musicbrainz.which_disc(self.files, release))
        self._show_matches()

    def _fill_discs(self, chosen):
        """List a set's discs, with the one the files seem to be from
        chosen."""
        media = self.release["media"]
        self._filling_discs = True
        self.disc_combo.remove_all()
        for medium in media:
            count = len(medium["tracks"])
            self.disc_combo.append(
                str(medium["position"]),
                f"Disc {medium['position']} ({count} track"
                f"{'s' if count != 1 else ''})")
        self.disc_combo.append(str(musicbrainz.WHOLE_SET), "The whole set")
        self.disc_combo.set_active_id(str(chosen))
        self._filling_discs = False
        self.disc_row.set_visible(len(media) > 1)

    def _on_disc_chosen(self, _combo):
        if not self._filling_discs and self.release:
            self._show_matches()

    def _show_matches(self):
        """Show how the files match the chosen disc (or the whole set)."""
        release = self.release
        disc = int(self.disc_combo.get_active_id())
        self.matches = musicbrainz.match_tracks(self.files, release, disc)
        self.match_store.clear()
        unmatched = 0
        for path, track, on_disc, _total in self.matches:
            name = os.path.basename(path)
            if track is None:
                unmatched += 1
                self.match_store.append([name, "", "(no match – left as "
                                         "it is)", "", "",
                                         Pango.Weight.NORMAL])
            else:
                number = f"{on_disc}-{track['position']}" \
                    if len(release["media"]) > 1 else str(track["position"])
                self.match_store.append([
                    name, number, track["title"], track["artist"],
                    format_time(track["length"]), Pango.Weight.NORMAL])
        total = sum(len(m["tracks"]) for m in release["media"]
                    if disc in (musicbrainz.WHOLE_SET, m["position"]))
        note = ""
        what = "This release"
        if len(release["media"]) > 1 and disc != musicbrainz.WHOLE_SET:
            what = f"Disc {disc}"
            note = f" Matched to disc {disc} of {len(release['media'])}."
        if len(self.files) != total:
            note = (f" {what} has {total} tracks and you chose "
                    f"{len(self.files)} files, so check the matches.")
        if unmatched:
            note += f" {unmatched} file{'s' if unmatched != 1 else ''} " \
                    f"could not be matched and will be left alone."
        self._set_status(f"{release['title']} by {release['artist']}." +
                         note)
        self._update_ready()

    def _show_cover(self, data):
        pixbuf = pixbuf_from_bytes(data)
        if pixbuf is None:
            self.cover_image.set_from_icon_name("audio-x-generic-symbolic",
                                                Gtk.IconSize.DIALOG)
            self.cover_label.set_text("No cover" if self.release else "")
            return
        width, height = pixbuf.get_width(), pixbuf.get_height()
        scale = COVER_PREVIEW / max(width, height)
        self.cover_image.set_from_pixbuf(pixbuf.scale_simple(
            max(1, int(width * scale)), max(1, int(height * scale)),
            GdkPixbuf.InterpType.BILINEAR))
        self.cover_label.set_text(f"Cover Art Archive, {width}×{height}")

    def _update_ready(self):
        ready = self.release is not None and bool(
            self.changes() or (self.cover and (
                self.embed_check.get_active() or
                self.folder_check.get_active())))
        self.review_button.set_sensitive(ready)

    # ---- result ---------------------------------------------------------

    def changes(self):
        """{path: {field: (old, new)}}, including cover rows."""
        if self.release is None:
            return {}
        release = self.release
        changes = musicbrainz.tag_changes(self.files, release, self.matches,
                                          self.settings)
        if self.cover:
            changes = add_cover_changes(
                changes, [path for path, track, _d, _t in self.matches
                          if track is not None],
                self.cover, "Cover Art Archive", self.settings)
        return changes


def add_cover_changes(changes, paths, data, source, settings):
    """Add 'cover' rows (and a folder image row per folder) to a set of
    changes, following the cover settings."""
    changes = {path: dict(fields) for path, fields in changes.items()}
    pixbuf = pixbuf_from_bytes(data)
    size = f"{pixbuf.get_width()}×{pixbuf.get_height()}" if pixbuf else ""
    new = f"new cover from {source} ({size})" if size else \
        f"new cover from {source}"
    if settings.get("cover_embed"):
        for path in paths:
            old = "has a cover" if tags.embedded_cover(path) else "(none)"
            changes.setdefault(path, {})["cover"] = (old, new)
    if settings.get("cover_save_folder"):
        name = settings.get("cover_folder_name") or "folder"
        extension = ".png" if tags.image_mime(data) == "image/png" \
            else ".jpg"
        for folder in dict.fromkeys(os.path.dirname(p) for p in paths):
            target = os.path.join(folder, name + extension)
            old = "replaced" if os.path.exists(target) else "(none)"
            changes[target] = {"folder_cover": (old, new)}
    return changes
