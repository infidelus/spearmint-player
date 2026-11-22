"""The Now Playing page: a large cover, the song details, and its lyrics.

Lyrics with time stamps follow the music: the current line is highlighted
and kept in the middle of the view. Plain lyrics are simply shown.

If the track has no lyrics, Spearmint can look for them online and show
them straight away, without changing the file; a button saves them.
"""

import bisect

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango  # noqa: E402

from spearmint import lyrics  # noqa: E402

COVER_SIZE = 320

CSS = b"""
.spearmint-lyric { font-size: 115%; padding: 3px 0; }
.spearmint-lyric-current { font-size: 135%; font-weight: bold; }
"""


class NowPlayingPage(Gtk.Box):
    """'actions' supplies find_lyrics(), save_lyrics() and edit_lyrics()."""

    def __init__(self, actions):
        super().__init__(spacing=24)
        self.actions = actions
        self.set_border_width(24)
        self._lines = []            # (seconds, label) for synced lyrics
        self._times = []
        self._current = -1
        self._fetched = None        # lyrics found online but not saved

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.file_has_lyrics = False

        # ---- left: cover and details ---------------------------------
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        left.set_valign(Gtk.Align.START)
        self.cover = Gtk.Image()
        self.cover.set_size_request(COVER_SIZE, COVER_SIZE)
        frame = Gtk.Frame()
        frame.add(self.cover)
        left.pack_start(frame, False, False, 0)
        self.title = Gtk.Label(xalign=0, wrap=True, max_width_chars=30)
        self.details = Gtk.Label(xalign=0, wrap=True, max_width_chars=36)
        self.details.get_style_context().add_class("dim-label")
        left.pack_start(self.title, False, False, 4)
        left.pack_start(self.details, False, False, 0)
        self.pack_start(left, False, False, 0)

        # ---- right: lyrics ------------------------------------------
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.pack_start(right, True, True, 0)
        bar = Gtk.Box(spacing=6)
        self.status = Gtk.Label(xalign=0)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        self.status.get_style_context().add_class("dim-label")
        self.spinner = Gtk.Spinner()
        bar.pack_start(self.spinner, False, False, 0)
        bar.pack_start(self.status, True, True, 0)
        self.find_button = Gtk.Button.new_with_mnemonic(
            "_Search for Lyrics…")
        self.find_button.connect("clicked",
                                 lambda *_: self.actions.find_lyrics())
        self.save_button = Gtk.Button.new_with_mnemonic("_Save to File")
        self.save_button.get_style_context().add_class("suggested-action")
        self.save_button.connect(
            "clicked", lambda *_: self.actions.save_lyrics(self._fetched))
        self.edit_button = Gtk.Button.new_with_mnemonic("_Edit…")
        self.edit_button.connect("clicked",
                                 lambda *_: self.actions.edit_lyrics())
        for button in (self.find_button, self.save_button, self.edit_button):
            bar.pack_start(button, False, False, 0)
        right.pack_start(bar, False, False, 0)

        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.NEVER,
                                 Gtk.PolicyType.AUTOMATIC)
        self.lyrics_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.lyrics_box.set_margin_top(12)
        self.lyrics_box.set_margin_bottom(200)   # room to centre the end
        self.scroller.add(self.lyrics_box)
        right.pack_start(self.scroller, True, True, 0)
        self.show_all()
        self.save_button.hide()
        self.set_track(None, None)

    # ---- what is shown ----------------------------------------------------

    def set_track(self, track, pixbuf):
        """Show a track (or nothing). Its lyrics are read from the file."""
        self._fetched = None
        self.save_button.hide()
        self.set_cover(pixbuf)
        self._show_details(track)

    def set_cover(self, pixbuf):
        if pixbuf is not None:
            scale = COVER_SIZE / max(pixbuf.get_width(), pixbuf.get_height())
            self.cover.set_from_pixbuf(pixbuf.scale_simple(
                max(1, int(pixbuf.get_width() * scale)),
                max(1, int(pixbuf.get_height() * scale)),
                GdkPixbuf.InterpType.BILINEAR))
        else:
            self.cover.set_from_icon_name("audio-x-generic-symbolic",
                                          Gtk.IconSize.DIALOG)
            self.cover.set_pixel_size(128)

    def _show_details(self, track):
        self.file_has_lyrics = False
        if track is None:
            self.title.set_markup("<big><b>Nothing playing</b></big>")
            self.details.set_text("")
            self._show_text("", False)
            self.status.set_text("")
            for button in (self.find_button, self.edit_button):
                button.set_sensitive(False)
            return
        for button in (self.find_button, self.edit_button):
            button.set_sensitive(True)
        self.title.set_markup(
            f"<big><b>{GLib.markup_escape_text(track['title'] or '')}"
            f"</b></big>")
        details = [track.get("artist"), track.get("album")]
        year = (track.get("year") or "")[:4]
        if year:
            details.append(year)
        self.details.set_text("\n".join(d for d in details if d))
        text, synced = lyrics.lyrics_for_display(track["path"])
        self.file_has_lyrics = bool(text)
        self._show_text(text, synced)
        if text:
            self.status.set_text("Time-synced lyrics" if synced
                                 else "Lyrics")
        else:
            self.status.set_text("No lyrics in this file.")

    def show_fetched(self, found):
        """Show lyrics found online that have not been saved yet."""
        self.spinner.stop()
        if not found:
            self.status.set_text("No lyrics found online for this track.")
            return
        if found["instrumental"] and not (found["plain"] or found["synced"]):
            self.status.set_text("This track is an instrumental.")
            return
        self._fetched = found
        synced = bool(found["synced"])
        self._show_text(found["synced"] or found["plain"], synced)
        self.status.set_text(f"Found online ({found['source']}) – not saved "
                             f"in the file yet.")
        self.save_button.show()

    def show_busy(self, text):
        self.spinner.start()
        self.status.set_text(text)

    def show_message(self, text):
        self.spinner.stop()
        self.status.set_text(text)

    def _show_text(self, text, synced):
        for child in self.lyrics_box.get_children():
            child.destroy()
        self._lines, self._times, self._current = [], [], -1
        if not text:
            return
        if synced:
            for seconds, words in lyrics.parse_lrc(text):
                label = Gtk.Label(label=words or "♪", xalign=0, wrap=True)
                label.get_style_context().add_class("spearmint-lyric")
                label.get_style_context().add_class("dim-label")
                self.lyrics_box.pack_start(label, False, False, 0)
                self._lines.append((seconds, label))
            self._times = [seconds for seconds, _label in self._lines]
        else:
            label = Gtk.Label(label=text, xalign=0, wrap=True,
                              selectable=True)
            label.get_style_context().add_class("spearmint-lyric")
            self.lyrics_box.pack_start(label, False, False, 0)
        self.lyrics_box.show_all()
        self.scroller.get_vadjustment().set_value(0)

    # ---- following the music ----------------------------------------------

    def follow(self, position):
        """Highlight the line being sung at 'position' seconds."""
        if not self._lines:
            return
        index = bisect.bisect_right(self._times, position + 0.15) - 1
        if index == self._current:
            return
        if 0 <= self._current < len(self._lines):
            old = self._lines[self._current][1].get_style_context()
            old.remove_class("spearmint-lyric-current")
            old.add_class("dim-label")
        self._current = index
        if index < 0:
            return
        label = self._lines[index][1]
        context = label.get_style_context()
        context.remove_class("dim-label")
        context.add_class("spearmint-lyric-current")
        GLib.idle_add(self._centre, label)

    def _centre(self, label):
        allocation = label.get_allocation()
        adjustment = self.scroller.get_vadjustment()
        target = allocation.y + allocation.height / 2 - \
            adjustment.get_page_size() / 2
        adjustment.set_value(max(0, min(target, adjustment.get_upper() -
                                         adjustment.get_page_size())))
        return False
