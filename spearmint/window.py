"""Spearmint's main window.

Layout:

    menu bar
    toolbar:  previous / play / next | now playing + seek bar | shuffle,
              repeat, volume
    sidebar (Library, Play Queue, playlists, cover)  |  the selected page
    status bar

The window also acts as the 'controller': it decides what plays next, and
the MPRIS service (for the Cinnamon sound applet and media keys) calls its
methods to control playback.
"""

import contextlib
import itertools
import os
import types
import random
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa

from spearmint import APP_NAME, equaliser, playlists, renamer  # noqa
from spearmint import backup, tags, tray  # noqa: E402
from spearmint.lookupdialog import LookupDialog  # noqa: E402
from spearmint.lookupdialog import add_cover_changes  # noqa: E402
from spearmint.renamedialog import RenameDialog  # noqa: E402
from spearmint.config import CACHE_DIR, QUEUE_FILE, read_json  # noqa: E402
from spearmint.config import write_json_atomically  # noqa: E402
from spearmint.dialogs import (PreferencesDialog, ask_text,  # noqa: E402
                               choose_folder, confirm)
from spearmint.library import (UNKNOWN_ALBUM, Library,  # noqa: E402
                               Scanner)
from spearmint.mpris import MprisService  # noqa: E402
from spearmint.nowplaying import NowPlayingPage  # noqa: E402
from spearmint.lyricssearch import LyricsSearchDialog  # noqa: E402
from spearmint.newalbums import AlbumsNeedingTagsDialog  # noqa: E402
from spearmint import lyrics  # noqa: E402
from spearmint.lookupdialog import run_in_background  # noqa: E402
from spearmint.musicbrainz import plain_punctuation  # noqa: E402
from spearmint.notifications import Notifier  # noqa: E402
from spearmint.player import Player  # noqa: E402
from spearmint import randommix  # noqa: E402
from spearmint.reachable import Reachability  # noqa: E402
from spearmint.tageditor import (RESPONSE_NEXT,  # noqa: E402
                                 RESPONSE_PREVIOUS, ReviewDialog,
                                 TagEditorDialog)
from spearmint.widgets import (ALL_COLUMNS, COL_ARTIST,  # noqa: E402
                               COL_DURATION, COL_ICON, COL_PATH,
                               COL_PLAYED, COL_UID, ICON_PAUSED,
                               ICON_PLAYING, fill_store,
                               keep_columns_in_view,
                               TrackList, format_time, new_store,
                               pixbuf_from_bytes, row_to_track,
                               track_count_text, track_to_row)

# Kinds of row in the sidebar.
SIDEBAR_LIBRARY, SIDEBAR_QUEUE, SIDEBAR_HEADER, SIDEBAR_PLAYLIST = range(4)
SIDEBAR_NOW_PLAYING = 4

THUMBNAIL_SIZE = 44        # cover in the player bar, in pixels
COVER_POPOVER_SIZE = 500   # cover shown when the thumbnail is clicked
SKIP_SECONDS = 10          # how far rewind and fast-forward jump
RESTART_THRESHOLD = 3      # 'Previous' restarts the track after 3 seconds
MAX_FAILED_IN_A_ROW = 10   # stop skipping after this many unplayable files


class MainWindow(Gtk.ApplicationWindow):

    def __init__(self, application):
        super().__init__(application=application, title=APP_NAME)
        self.app = application
        self.settings = application.settings
        self.library = Library()
        self.player = Player()

        # Playback state
        self.playback_state = "stopped"
        self.current_track = None
        self.current_uid = None         # which queue row is playing
        self.current_cover_file = None
        self.shuffle = bool(self.settings.get("shuffle"))
        self.repeat_mode = self.settings.get("repeat") or "off"
        self._uids = itertools.count(1)
        self._pending_uid = None        # queue row lined up for gapless
        self._next_hint = None          # where to carry on if the current
                                        # row was removed from the queue
        self._shuffle_history = []
        self._resume_position = 0
        self._failed_in_a_row = 0
        self.random_mix = randommix.RandomMix(self.library, self.settings)
        self.mix_on = bool(self.settings.get("random_mix"))
        self._mix_timeout = 0
        self.reachability = Reachability(
            lambda: self.settings.get("music_folders"))
        self._play_request = 0          # the latest request to play a row
        self._continue_after_end = False

        # Interface state
        self._artist = None
        self._album = None
        self._filling = False
        self._bulk_queue_change = False
        self._uid_refs = {}             # quick look-up of queue rows
        self._marked = {}               # rows showing the play symbol
        self._syncing = False
        self._muting = False            # the slider is moving for Mute
        self._seek_target = None
        self._seek_timeout = 0
        self._dragging_seek = False
        self._queue_save_timeout = 0
        self._playlist_save_timeout = 0
        self._message_timeout = 0
        self._current_playlist = None
        self._scanner = None
        self._rescan_requested = False
        self._scan_started_empty = False
        self._last_scan_refresh = 0
        self._last_position_save = time.monotonic()

        self._remove_old_cover_files()
        self._lyrics_looked_up = None
        self._lyrics_generation = 0
        self._closed = False
        self._build_interface()
        self._restore_window_state()

        if self.settings.get("muted"):
            # Muted: the slider sits at zero, and the level to go back to
            # is remembered. (Older settings kept the level in "volume".)
            if self.settings.get("volume_before_mute") is None:
                self.settings.set("volume_before_mute",
                                  self.settings.get("volume"))
            self.volume_scale.handler_block_by_func(self._on_volume_scale)
            self.volume_scale.set_value(0)
            self.volume_scale.handler_unblock_by_func(self._on_volume_scale)
        self.player.set_volume(self.volume_scale.get_value())
        self._show_volume_icon()
        equaliser.apply_settings(self.player, self.settings)
        self._equaliser_window = None
        self.player.set_next_provider(self._provide_next_track)
        self.player.connect("track-started", self._on_track_started)
        self.player.connect("state-changed", self._on_state_changed)
        self.player.connect("finished", self._on_playback_finished)
        self.player.connect("error", self._on_playback_error)

        self.mpris = MprisService(self)
        self.tray = None
        self._apply_tray_settings()
        self.notifier = Notifier()

        self.connect("delete-event", self._on_close_request)
        self.connect("window-state-event", self._on_window_state)
        self.connect("key-press-event", self._on_key_press)

        self._load_queue()
        self._show_mix_state()
        if self.mix_on:
            self._schedule_mix_top_up()
        self._refresh_sidebar_playlists()
        self._refresh_library()
        self._update_library_page()
        self._update_status()
        GLib.timeout_add(500, self._tick)
        # Automatic backups: checked a minute after starting, then hourly.
        GLib.timeout_add_seconds(60, self._automatic_backup)
        GLib.timeout_add(150, self._follow_lyrics)

        if self.settings.get("music_folders"):
            GLib.idle_add(self.start_scan)

    # =====================================================================
    # Building the interface
    # =====================================================================

    def _build_interface(self):
        self.accel_group = Gtk.AccelGroup()
        self.add_accel_group(self.accel_group)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(outer)
        outer.pack_start(self._build_menubar(), False, False, 0)

        self.main_paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        outer.pack_start(self.main_paned, True, True, 0)
        self.main_paned.pack1(self._build_sidebar(), False, False)

        self.stack = Gtk.Stack()
        self.stack.add_named(self._build_library_page(), "library")
        self.stack.add_named(self._build_queue_page(), "queue")
        self.stack.add_named(self._build_playlist_page(), "playlist")
        self.now_playing = NowPlayingPage(types.SimpleNamespace(
            find_lyrics=lambda: self.search_lyrics(
                [track_to_row(self.current_track)]),
            save_lyrics=self._save_fetched_lyrics,
            edit_lyrics=self._edit_current_lyrics))
        self.stack.add_named(self.now_playing, "nowplaying")
        self.main_paned.pack2(self.stack, True, False)

        outer.pack_start(Gtk.Separator(), False, False, 0)
        outer.pack_start(self._build_statusbar(), False, False, 0)
        outer.pack_start(Gtk.Separator(), False, False, 0)
        outer.pack_start(self._build_player_bar(), False, False, 0)
        outer.show_all()

    # ---- menu bar -------------------------------------------------------

    def _menu_item(self, menu, label, callback, accel=None):
        item = Gtk.MenuItem.new_with_mnemonic(label)
        item.connect("activate", lambda *_: callback())
        if accel:
            key, mods = Gtk.accelerator_parse(accel)
            item.add_accelerator("activate", self.accel_group, key, mods,
                                 Gtk.AccelFlags.VISIBLE)
        menu.append(item)
        return item

    def _build_menubar(self):
        bar = Gtk.MenuBar()

        def top(label):
            item = Gtk.MenuItem.new_with_mnemonic(label)
            menu = Gtk.Menu()
            menu.set_accel_group(self.accel_group)
            item.set_submenu(menu)
            bar.append(item)
            return menu

        file_menu = top("_File")
        self._menu_item(file_menu, "_New Playlist…", self.new_playlist,
                        "<Control>n")
        self._menu_item(file_menu, "_Save Queue as Playlist…",
                        self.save_queue_as_playlist, "<Control>s")
        file_menu.append(Gtk.SeparatorMenuItem())
        self._menu_item(file_menu, "_Rescan Library", self.start_scan, "F5")
        self._menu_item(file_menu, "Find _Albums Needing Tags…",
                        self.show_albums_needing_tags)
        file_menu.append(Gtk.SeparatorMenuItem())
        self._menu_item(file_menu, "_Back Up Now", self.back_up_now)
        self._menu_item(file_menu, "Res_tore from Backup…",
                        self.restore_from_backup)
        file_menu.append(Gtk.SeparatorMenuItem())
        self._menu_item(file_menu, "_Quit", self.quit_application,
                        "<Control>q")

        edit_menu = top("_Edit")
        self._menu_item(edit_menu, "_Find in Library", self.focus_search,
                        "<Control>f")
        edit_menu.append(Gtk.SeparatorMenuItem())
        self._menu_item(edit_menu, "Edit _Tags…", self.edit_selected_tags,
                        "<Alt>Return")
        self._menu_item(edit_menu, "Re_name Files…",
                        self.rename_selected_tracks, "F2")
        self._menu_item(edit_menu, "Look Up on _MusicBrainz…",
                        lambda: self._with_selection(self.look_up),
                        "<Control>m")
        self._menu_item(edit_menu, "Set _Cover from File…",
                        lambda: self._with_selection(
                            self.set_cover_from_file))
        self._menu_item(edit_menu, "Find _Lyrics…",
                        lambda: self._with_selection(self.find_lyrics),
                        "<Control>l")
        edit_menu.append(Gtk.SeparatorMenuItem())
        self._menu_item(edit_menu, "_Preferences", self.show_preferences)

        view_menu = top("_View")
        self._menu_item(view_menu, "Show _Playing Track",
                        self.show_playing_track, "<Control>j")
        view_menu.append(Gtk.SeparatorMenuItem())
        self._menu_item(view_menu, "_Reset Layout", self.reset_layout)

        play_menu = top("_Playback")
        play_item = self._menu_item(play_menu, "_Play / Pause",
                                    self.play_pause)
        # Space is handled in _on_key_press so that it still types a space
        # in the search box; this just shows the shortcut in the menu.
        play_item.get_child().set_accel(Gdk.KEY_space, Gdk.ModifierType(0))
        self._menu_item(play_menu, "P_revious", self.previous_track,
                        "<Alt>Left")
        self._menu_item(play_menu, "_Next", self.next_track, "<Alt>Right")
        self._menu_item(play_menu, "Re_wind", self.rewind,
                        "<Alt><Shift>Left")
        self._menu_item(play_menu, "_Fast-forward", self.fast_forward,
                        "<Alt><Shift>Right")
        self._menu_item(play_menu, "_Stop", self.stop, "<Alt>Down")
        play_menu.append(Gtk.SeparatorMenuItem())

        self.shuffle_menu_item = Gtk.CheckMenuItem.new_with_mnemonic(
            "S_huffle")
        self.shuffle_menu_item.set_active(self.shuffle)
        self.shuffle_menu_item.connect(
            "toggled", lambda item: self._syncing or
            self.set_shuffle(item.get_active()))
        key, mods = Gtk.accelerator_parse("<Control>u")
        self.shuffle_menu_item.add_accelerator(
            "activate", self.accel_group, key, mods, Gtk.AccelFlags.VISIBLE)
        play_menu.append(self.shuffle_menu_item)

        repeat_item = Gtk.MenuItem.new_with_mnemonic("Re_peat")
        repeat_menu = Gtk.Menu()
        repeat_item.set_submenu(repeat_menu)
        self.repeat_menu_items = {}
        group = None
        for mode, label in (("off", "_Off"), ("all", "_All Tracks"),
                            ("one", "_Current Track")):
            item = Gtk.RadioMenuItem.new_with_mnemonic_from_widget(
                group, label)
            group = item
            item.set_active(mode == self.repeat_mode)
            item.connect("toggled", self._on_repeat_menu_toggled, mode)
            repeat_menu.append(item)
            self.repeat_menu_items[mode] = item
        play_menu.append(repeat_item)
        self.mix_menu_item = Gtk.CheckMenuItem.new_with_mnemonic(
            "Random _Mix")
        self.mix_menu_item.set_active(self.mix_on)
        self.mix_menu_item.connect(
            "toggled", lambda item: self._syncing or
            self.set_random_mix(item.get_active()))
        key, mods = Gtk.accelerator_parse("<Control>r")
        self.mix_menu_item.add_accelerator(
            "activate", self.accel_group, key, mods, Gtk.AccelFlags.VISIBLE)
        play_menu.append(self.mix_menu_item)
        play_menu.append(Gtk.SeparatorMenuItem())
        self._menu_item(play_menu, "_Equaliser…", self.show_equaliser,
                        "<Control>e")
        play_menu.append(Gtk.SeparatorMenuItem())
        self._menu_item(play_menu, "_Clear Queue", self.clear_queue)

        help_menu = top("_Help")
        self._menu_item(help_menu, "_About", self.show_about)
        return bar

    # ---- player bar (along the bottom of the window) --------------------

    def _build_player_bar(self):
        """cover | title and artist | previous, play, next | seek bar |
        shuffle, repeat, volume"""
        toolbar = Gtk.Toolbar()
        toolbar.set_icon_size(Gtk.IconSize.LARGE_TOOLBAR)
        toolbar.get_style_context().add_class("spearmint-player-bar")

        def add_widget(widget, expand=False, margin_start=0):
            item = Gtk.ToolItem()
            item.set_expand(expand)
            item.set_margin_start(margin_start)
            item.add(widget)
            toolbar.insert(item, -1)
            return item

        def tool_button(icon, tooltip, callback):
            button = Gtk.ToolButton(icon_name=icon)
            button.set_tooltip_text(tooltip)
            button.connect("clicked", lambda *_: callback())
            toolbar.insert(button, -1)
            return button

        # Cover thumbnail: click it to see the cover full size.
        self.cover_button = Gtk.Button()
        self.cover_button.set_relief(Gtk.ReliefStyle.NONE)
        self.cover_button.set_valign(Gtk.Align.CENTER)
        self.cover_button.set_tooltip_text("Show the cover")
        self.cover_thumbnail = Gtk.Image()
        self.cover_thumbnail.set_size_request(THUMBNAIL_SIZE, THUMBNAIL_SIZE)
        self.cover_button.add(self.cover_thumbnail)
        self.cover_button.connect("clicked", self._show_cover_popover)
        add_widget(self.cover_button)

        self.cover_popover = Gtk.Popover.new(self.cover_button)
        self.cover_popover.set_position(Gtk.PositionType.TOP)
        self.cover_large = Gtk.Image()
        self.cover_large.set_margin_start(6)
        self.cover_large.set_margin_end(6)
        self.cover_large.set_margin_top(6)
        self.cover_large.set_margin_bottom(6)
        self.cover_large.show()
        self.cover_popover.add(self.cover_large)

        # Title, and artist and album underneath
        self.now_playing_label = Gtk.Label(xalign=0)
        self.now_playing_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.now_playing_label.set_width_chars(28)
        self.now_playing_label.set_max_width_chars(28)
        self.now_playing_label.set_valign(Gtk.Align.CENTER)
        # Clicking the title shows the playing track in the list.
        title_box = Gtk.EventBox()
        title_box.add(self.now_playing_label)
        title_box.connect("button-press-event",
                          lambda *_: self.show_playing_track())
        title_box.connect("realize", lambda box: box.get_window().set_cursor(
            Gdk.Cursor.new_from_name(box.get_display(), "pointer")))
        add_widget(title_box, margin_start=4)
        toolbar.insert(Gtk.SeparatorToolItem(draw=False), -1)

        tool_button("media-skip-backward-symbolic", "Previous track",
                    self.previous_track)
        self.rewind_button = tool_button(
            "media-seek-backward-symbolic",
            f"Rewind {SKIP_SECONDS} seconds", self.rewind)
        self.play_button = tool_button("media-playback-start-symbolic",
                                       "Play", self.play_pause)
        self.stop_button = tool_button(
            "media-playback-stop-symbolic",
            "Stop (Play then starts the track from the beginning)",
            self.stop)
        self.forward_button = tool_button(
            "media-seek-forward-symbolic",
            f"Fast-forward {SKIP_SECONDS} seconds", self.fast_forward)
        tool_button("media-skip-forward-symbolic", "Next track",
                    self.next_track)
        for button in (self.rewind_button, self.stop_button,
                       self.forward_button):
            button.set_sensitive(False)

        # Seek bar, with the times either side
        seek_row = Gtk.Box(spacing=6)
        seek_row.set_valign(Gtk.Align.CENTER)
        self.position_label = Gtk.Label(label="0:00")
        self.position_label.set_width_chars(7)
        self.position_label.set_xalign(1)
        self.duration_label = Gtk.Label(label="0:00")
        self.duration_label.set_width_chars(7)
        self.duration_label.set_xalign(0)
        self.seek_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 0, 1, 1)
        self.seek_scale.set_draw_value(False)
        self.seek_scale.set_sensitive(False)
        self.seek_scale.connect("change-value", self._on_seek_changed)
        self.seek_scale.connect("button-press-event", self._on_seek_press)
        self.seek_scale.connect("button-release-event",
                                self._on_seek_release)
        seek_row.pack_start(self.position_label, False, False, 0)
        seek_row.pack_start(self.seek_scale, True, True, 0)
        seek_row.pack_start(self.duration_label, False, False, 0)
        add_widget(seek_row, expand=True, margin_start=6)

        self.shuffle_button = Gtk.ToggleToolButton(
            icon_name="media-playlist-shuffle-symbolic")
        self.shuffle_button.set_tooltip_text("Shuffle")
        self.shuffle_button.set_active(self.shuffle)
        self.shuffle_button.connect(
            "toggled", lambda button: self._syncing or
            self.set_shuffle(button.get_active()))
        toolbar.insert(self.shuffle_button, -1)

        self.repeat_button = Gtk.ToggleToolButton()
        self.repeat_button.connect("toggled", self._on_repeat_button)
        toolbar.insert(self.repeat_button, -1)
        self._show_repeat_mode()
        tool_button("spearmint-equaliser-symbolic", "Equaliser",
                    self.show_equaliser)

        # Volume: a mute button and a slider
        volume_box = Gtk.Box(spacing=2)
        volume_box.set_valign(Gtk.Align.CENTER)
        self.mute_button = Gtk.Button()
        self.mute_button.set_relief(Gtk.ReliefStyle.NONE)
        self.mute_button.set_tooltip_text("Mute")
        self.mute_button.connect("clicked", lambda *_: self.toggle_mute())
        self.volume_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 0, 1, 0.02)
        self.volume_scale.set_draw_value(False)
        self.volume_scale.set_size_request(110, -1)
        self.volume_scale.set_value(self.settings.get("volume"))
        self.volume_scale.connect("value-changed", self._on_volume_scale)
        volume_box.pack_start(self.mute_button, False, False, 0)
        volume_box.pack_start(self.volume_scale, False, False, 0)
        add_widget(volume_box, margin_start=6)

        self._show_volume_icon()
        self._show_now_playing()
        self._set_cover(None)
        return toolbar

    # ---- sidebar --------------------------------------------------------

    def _build_sidebar(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # icon, label, kind, playlist name
        self.sidebar_store = Gtk.TreeStore(str, str, int, str)
        self.sidebar_store.append(
            None, ["folder-music-symbolic", "Library", SIDEBAR_LIBRARY, ""])
        self.sidebar_store.append(
            None, ["view-list-symbolic", "Play Queue", SIDEBAR_QUEUE, ""])
        self.sidebar_store.append(
            None, ["media-playback-start-symbolic", "Now Playing",
                   SIDEBAR_NOW_PLAYING, ""])
        self.playlists_header = self.sidebar_store.append(
            None, ["", "Playlists", SIDEBAR_HEADER, ""])

        self.sidebar = Gtk.TreeView(model=self.sidebar_store)
        self.sidebar.set_headers_visible(False)
        self.sidebar.set_enable_search(False)
        self.sidebar.set_show_expanders(False)
        self.sidebar.set_level_indentation(0)
        self.sidebar.get_style_context().add_class("sidebar")
        column = Gtk.TreeViewColumn()
        icon = Gtk.CellRendererPixbuf()
        icon.set_padding(4, 4)
        text = Gtk.CellRendererText()
        text.set_property("ellipsize", Pango.EllipsizeMode.END)
        column.pack_start(icon, False)
        column.pack_start(text, True)
        column.add_attribute(icon, "icon-name", 0)
        column.set_cell_data_func(text, self._sidebar_text)
        self.sidebar.append_column(column)

        selection = self.sidebar.get_selection()
        selection.set_select_function(
            lambda _sel, model, path, _current:
            model[path][2] != SIDEBAR_HEADER)
        selection.connect("changed", self._on_sidebar_changed)
        self.sidebar.connect("button-press-event", self._on_sidebar_press)
        self.sidebar.connect("row-activated", self._on_sidebar_activated)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.add(self.sidebar)
        scroller.get_style_context().add_class("sidebar")
        box.pack_start(scroller, True, True, 0)

        # A small bar for adding playlists
        bar = Gtk.Box(spacing=0)
        bar.get_style_context().add_class("inline-toolbar")
        add_button = Gtk.Button.new_from_icon_name(
            "list-add-symbolic", Gtk.IconSize.SMALL_TOOLBAR)
        add_button.set_relief(Gtk.ReliefStyle.NONE)
        add_button.set_tooltip_text("New playlist")
        add_button.connect("clicked", lambda *_: self.new_playlist())
        bar.pack_start(add_button, False, False, 0)
        box.pack_start(bar, False, False, 0)
        return box

    def _sidebar_text(self, column, cell, model, it, _data):
        label, kind = model[it][1], model[it][2]
        if kind == SIDEBAR_HEADER:
            cell.set_property("markup",
                              f"<small><b>{GLib.markup_escape_text(label)}"
                              f"</b></small>")
            cell.set_property("sensitive", False)
        elif kind == SIDEBAR_QUEUE and len(self.queue_store):
            cell.set_property(
                "text", f"{label} ({len(self.queue_store):,})")
            cell.set_property("sensitive", True)
        else:
            cell.set_property("text", label)
            cell.set_property("sensitive", True)

    # ---- library page ---------------------------------------------------

    def _build_library_page(self):
        self.library_stack = Gtk.Stack()

        # Welcome page, shown until a music folder has been chosen
        welcome = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        welcome.set_valign(Gtk.Align.CENTER)
        welcome.set_halign(Gtk.Align.CENTER)
        image = Gtk.Image.new_from_icon_name("folder-music-symbolic",
                                             Gtk.IconSize.DIALOG)
        image.set_pixel_size(96)
        image.get_style_context().add_class("dim-label")
        title = Gtk.Label()
        title.set_markup("<span size='x-large'><b>Welcome to Spearmint"
                         "</b></span>")
        text = Gtk.Label(label="Choose the folder where you keep your music "
                               "and Spearmint will build your library.")
        text.get_style_context().add_class("dim-label")
        button = Gtk.Button.new_with_mnemonic("_Choose Music Folder…")
        button.get_style_context().add_class("suggested-action")
        button.set_halign(Gtk.Align.CENTER)
        button.connect("clicked", lambda *_: self.choose_first_folder())
        for widget in (image, title, text, button):
            welcome.pack_start(widget, False, False, 0)
        self.library_stack.add_named(welcome, "welcome")

        # The library itself
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # A bar offering to tag new albums that arrived without tags
        self.new_albums_bar = Gtk.InfoBar(
            message_type=Gtk.MessageType.QUESTION)
        self.new_albums_label = Gtk.Label(xalign=0, wrap=True)
        self.new_albums_bar.get_content_area().pack_start(
            self.new_albums_label, True, True, 0)
        self.new_albums_bar.add_button("_Tag Them…", 1)
        self.new_albums_bar.add_button("_Not Now", 2)
        self.new_albums_bar.connect("response", self._on_new_albums_bar)
        self.new_albums_bar.set_no_show_all(True)
        self.new_albums_label.show()
        page.pack_start(self.new_albums_bar, False, False, 0)
        self._new_albums = []
        search_bar = Gtk.Box(spacing=6)
        search_bar.set_border_width(6)
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text(
            "Search titles, artists and albums")
        self.search_entry.set_width_chars(36)
        self.search_entry.connect("search-changed", self._on_search_changed)
        search_bar.pack_start(self.search_entry, False, False, 0)
        page.pack_start(search_bar, False, False, 0)
        page.pack_start(Gtk.Separator(), False, False, 0)

        self.browser_paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        page.pack_start(self.browser_paned, True, True, 0)

        self.browser_hpaned = Gtk.Paned(
            orientation=Gtk.Orientation.HORIZONTAL)
        # Artist list: label, track count, key
        self.artist_store = Gtk.ListStore(str, str, object)
        # heading, store column, width (None = fills the space), number?
        self.artist_view, artist_scroller = self._browser_list(
            self.artist_store, "artists",
            (("Artist", 0, None, False), ("Tracks", 1, 70, True)))
        self.artist_view.get_selection().connect(
            "changed", self._on_artist_selected)
        self.artist_view.connect("row-activated",
                                 lambda *_: self._play_browser_selection())
        self.artist_view.connect("button-press-event",
                                 self._on_browser_press)
        # Album list: album, artist, year, key
        self.album_store = Gtk.ListStore(str, str, str, object)
        self.album_view, album_scroller = self._browser_list(
            self.album_store, "albums",
            (("Album", 0, None, False), ("Artist", 1, 160, False),
             ("Year", 2, 60, True)))
        self.album_artist_column = self.album_view.get_column(1)
        self.album_view.get_selection().connect(
            "changed", self._on_album_selected)
        self.album_view.connect("row-activated",
                                lambda *_: self._play_browser_selection())
        self.album_view.connect("button-press-event",
                                self._on_browser_press)
        self.browser_hpaned.pack1(artist_scroller, True, False)
        self.browser_hpaned.pack2(album_scroller, True, False)
        self.browser_paned.pack1(self.browser_hpaned, False, False)

        self.library_list = TrackList(self.settings, "library")
        self.library_list.connect("track-activated",
                                  self._on_library_activated)
        self.library_list.connect("menu-requested", self._on_track_menu,
                                  "library")
        self.browser_paned.pack2(self.library_list, True, False)
        self.library_stack.add_named(page, "library")
        return self.library_stack

    def _browser_list(self, store, name, columns):
        """A list for the artist or album browser.

        One column fills the space; the others have a width you can drag
        (remembered between sessions). Numbers and their headings are
        right-aligned. An empty column at the end takes up any spare width:
        otherwise GTK gives it to the last real column, which then grows
        instead of following the divider you drag."""
        view = Gtk.TreeView(model=store)
        view.set_enable_search(False)
        # Every column has a set width, so GTK can lay the list out quickly
        # and give the filling column back its spare space when another
        # column is widened.
        view.set_fixed_height_mode(True)
        saved = self.settings.get("browser_column_widths") or {}
        self._browser_columns = getattr(self, "_browser_columns", {})
        self._browser_defaults = getattr(self, "_browser_defaults", {})
        for heading, index, width, numeric in columns:
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            column = Gtk.TreeViewColumn(heading, renderer, text=index)
            column.set_resizable(True)
            column.set_min_width(32)
            if numeric:
                renderer.set_property("xalign", 1.0)
                column.set_alignment(1.0)
            if width is None:
                # Fills the spare space, but can be squeezed down to this
                # width (long names are shortened with "…") so the other
                # columns can be widened.
                column.set_expand(True)
                column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
                column.set_fixed_width(120)
            else:
                key = f"{name}:{heading}"
                column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
                column.set_fixed_width(int(saved.get(key, width)))
                self._browser_columns[key] = column
                self._browser_defaults[key] = width
            view.append_column(column)
        filler = Gtk.TreeViewColumn("", Gtk.CellRendererText())
        filler.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        filler.set_fixed_width(12)      # the narrowest a heading can be
        view.append_column(filler)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC,
                            Gtk.PolicyType.AUTOMATIC)
        scroller.add(view)
        keep_columns_in_view(view, scroller)
        return view, scroller

    # ---- queue and playlist pages ----------------------------------------

    def _page_header(self, title_label, buttons):
        header = Gtk.Box(spacing=6)
        header.set_border_width(6)
        title_label.set_xalign(0)
        title_label.set_margin_start(6)
        header.pack_start(title_label, True, True, 0)
        for label, tooltip, callback in buttons:
            button = Gtk.Button.new_with_mnemonic(label)
            button.set_tooltip_text(tooltip)
            button.connect("clicked", lambda _b, cb=callback: cb())
            header.pack_start(button, False, False, 0)
        return header

    def _build_queue_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.queue_title = Gtk.Label()
        self.queue_title.set_markup("<b>Play Queue</b>")
        header = self._page_header(self.queue_title, (
            ("_Save as Playlist…", "Save the queue as a new playlist",
             self.save_queue_as_playlist),
            ("_Clear", "Remove everything from the queue", self.clear_queue),
        ))
        self.mix_button = Gtk.ToggleButton.new_with_mnemonic("Random _Mix")
        self.mix_button.set_tooltip_text(
            "Fill the queue with random tracks from your library, adding "
            "more as you go (Ctrl+R)")
        self.mix_button.connect(
            "toggled", lambda button: self._syncing or
            self.set_random_mix(button.get_active()))
        header.pack_start(self.mix_button, False, False, 0)
        header.reorder_child(self.mix_button, 1)
        page.pack_start(header, False, False, 0)
        page.pack_start(Gtk.Separator(), False, False, 0)

        self.queue_store = new_store()
        for signal in ("row-inserted", "row-deleted", "rows-reordered"):
            self.queue_store.connect(signal, self._on_queue_changed)
        self.queue_list = TrackList(self.settings, "queue")
        self.queue_list.set_store(self.queue_store)
        self.queue_list.connect("track-activated", self._on_queue_activated)
        self.queue_list.connect("menu-requested", self._on_track_menu,
                                "queue")
        self.queue_list.connect("delete-pressed",
                                lambda *_: self.remove_from_queue())
        page.pack_start(self.queue_list, True, True, 0)
        return page

    def _build_playlist_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.playlist_title = Gtk.Label()
        page.pack_start(self._page_header(self.playlist_title, (
            ("_Play", "Play this playlist", self.play_current_playlist),
        )), False, False, 0)
        page.pack_start(Gtk.Separator(), False, False, 0)
        self.playlist_store = new_store()
        self.playlist_list = TrackList(self.settings, "playlist")
        self.playlist_list.set_store(self.playlist_store)
        self.playlist_list.connect("track-activated",
                                   self._on_playlist_activated)
        self.playlist_list.connect("menu-requested", self._on_track_menu,
                                   "playlist")
        self.playlist_list.connect("delete-pressed",
                                   lambda *_: self.remove_from_playlist())
        page.pack_start(self.playlist_list, True, True, 0)
        return page

    # ---- status bar -----------------------------------------------------

    def _build_statusbar(self):
        bar = Gtk.Box(spacing=6)
        bar.set_border_width(4)
        self.status_label = Gtk.Label(xalign=0)
        self.status_label.set_margin_start(6)
        self.status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.scan_spinner = Gtk.Spinner()
        self.scan_label = Gtk.Label(xalign=1)
        self.scan_label.set_margin_end(6)
        bar.pack_start(self.status_label, True, True, 0)
        bar.pack_start(self.scan_spinner, False, False, 0)
        bar.pack_start(self.scan_label, False, False, 0)
        return bar

    # =====================================================================
    # Window state
    # =====================================================================

    def _restore_window_state(self):
        s = self.settings
        self.set_default_size(s.get("window_width"), s.get("window_height"))
        if s.get("window_maximised"):
            self.maximize()
        self.main_paned.set_position(s.get("sidebar_width"))
        self.browser_paned.set_position(s.get("browser_height"))
        self.browser_hpaned.set_position(s.get("artist_list_width"))
        self.stack.set_visible_child_name("library")
        self.sidebar.get_selection().select_path(Gtk.TreePath.new_first())

    def _save_window_state(self):
        s = self.settings
        if self.get_realized():
            self._save_layout()
        s.set("volume", self.volume_scale.get_value())
        s.set("shuffle", self.shuffle)
        s.set("repeat", self.repeat_mode)
        s.save()

    def _save_layout(self):
        """Remember the window's size, dividers and columns. Only once the
        window has been on screen: if Spearmint started minimised in the
        tray and was never opened, the saved layout is left as it was."""
        s = self.settings
        maximised = self.is_maximized()
        s.set("window_maximised", maximised)
        if not maximised:
            width, height = self.get_size()
            s.set("window_width", width)
            s.set("window_height", height)
        s.set("sidebar_width", self.main_paned.get_position())
        s.set("browser_height", self.browser_paned.get_position())
        s.set("artist_list_width", self.browser_hpaned.get_position())
        widths = s.get("column_widths") or {}
        widths.update(self.library_list.column_widths())
        s.set("column_widths", widths)
        browser = s.get("browser_column_widths") or {}
        for key, column in self._browser_columns.items():
            if column.get_visible() and column.get_width() > 0:
                browser[key] = column.get_width()
        s.set("browser_column_widths", browser)

    def _on_delete(self, *_args):
        self._closed = True             # stops the timers
        if getattr(self, "_restored", False):
            # A backup has just been put in place: saving the settings,
            # window and queue now would overwrite what was restored.
            self.player.stop()
            self.mpris.close()
            return False
        self._save_window_state()
        self._save_queue()
        if self._scanner:
            self._scanner.cancel()
        self.player.stop()
        self.mpris.close()
        self._write_cover_for_desktop(None)    # tidy up the cache
        return False

    def quit_application(self):
        self._on_delete()
        if self.tray:
            self.tray.remove()
        self.destroy()

    def start_minimised(self):
        """Start without showing the window: hidden in the tray if
        minimising goes there, otherwise minimised on the panel."""
        if self.tray and self.settings.get("minimise_to_tray"):
            self._update_tray()
        else:
            self.iconify()               # allowed before the window shows
            self.show()

    def present_window(self):
        self.deiconify()
        self.present()
        self._update_tray()
        # Back on screen: Now Playing may need the current track's lyrics.
        GLib.timeout_add(300, lambda: (self._maybe_find_lyrics(), False)[1])

    # ---- the system tray ------------------------------------------------

    def _apply_tray_settings(self):
        """Show or remove the tray icon to match the settings."""
        wanted = bool(self.settings.get("show_tray_icon")) and tray.available()
        if wanted and self.tray is None:
            self.tray = tray.TrayIcon(self)
            self._update_tray()
        elif not wanted and self.tray is not None:
            self.tray.remove()
            self.tray = None
            if not self.get_visible():
                self.present_window()

    def _update_tray(self):
        if self.tray:
            self.tray.update(self.current_track,
                             self.playback_state == "playing",
                             self.get_visible())

    def toggle_window(self):
        """Show the window, or hide it in the tray."""
        if self.get_visible() and self.is_active():
            self.hide_to_tray()
        else:
            self.present_window()

    def hide_to_tray(self):
        self._save_window_state()
        self.hide()
        self._update_tray()

    def _on_close_request(self, *_args):
        """The window's close button: hide in the tray if that is chosen,
        otherwise quit."""
        if self.tray and self.settings.get("close_to_tray"):
            self.hide_to_tray()
            return True
        if self.tray:
            self.tray.remove()
        return self._on_delete()

    def _on_window_state(self, _window, event):
        """Minimising hides the window in the tray, if that is chosen."""
        iconified = bool(event.new_window_state &
                         Gdk.WindowState.ICONIFIED)
        if iconified and self.tray and \
                self.settings.get("minimise_to_tray"):
            GLib.idle_add(lambda: (self.hide_to_tray(), False)[1])
        elif not iconified and \
                event.changed_mask & Gdk.WindowState.ICONIFIED:
            # Restored from the taskbar: Now Playing may need lyrics.
            GLib.idle_add(lambda: (self._maybe_find_lyrics(), False)[1])
        return False

    def reset_layout(self):
        """Put the window, panes and columns back as they first were."""
        if not confirm(self, "Reset the layout?",
                       "The window size, the dividers between the panes, "
                       "and every column's width and visibility go back to "
                       "how they were at first. Your music, playlists and "
                       "settings are not touched.", "_Reset"):
            return
        from spearmint.config import DEFAULTS
        s = self.settings
        for key in ("window_width", "window_height", "window_maximised",
                    "sidebar_width", "browser_height", "artist_list_width",
                    "hidden_columns", "column_widths",
                    "browser_column_widths"):
            value = DEFAULTS[key]
            s.set(key, list(value) if isinstance(value, list) else
                  dict(value) if isinstance(value, dict) else value)
        self.unmaximize()
        self.resize(s.get("window_width"), s.get("window_height"))
        # Centre the window on its screen.
        display = self.get_display()
        gdk_window = self.get_window()
        monitor = display.get_monitor_at_window(gdk_window) \
            if gdk_window else display.get_primary_monitor()
        if monitor is not None:
            area = monitor.get_workarea()
            self.move(area.x + max(0, (area.width -
                                       s.get("window_width")) // 2),
                      area.y + max(0, (area.height -
                                       s.get("window_height")) // 2))
        # The dividers are set once the window has taken its new size, or
        # GTK moves them in proportion to the resize.
        def place_dividers():
            self.main_paned.set_position(s.get("sidebar_width"))
            self.browser_paned.set_position(s.get("browser_height"))
            self.browser_hpaned.set_position(s.get("artist_list_width"))
            return False
        place_dividers()
        for delay in (300, 1000):
            GLib.timeout_add(delay, place_dividers)
        for track_list in TrackList.instances:
            track_list.reset_columns()
        for key, column in self._browser_columns.items():
            column.set_fixed_width(self._browser_defaults[key])
        s.save()
        self.show_message("The layout has been reset.")

    def _on_key_press(self, _window, event):
        # Space plays or pauses, unless you are typing in a text box.
        if event.keyval == Gdk.KEY_space and not (
                event.state & Gtk.accelerator_get_default_mod_mask()):
            if not isinstance(self.get_focus(), Gtk.Entry):
                self.play_pause()
                return True
        return False

    # =====================================================================
    # Library browsing
    # =====================================================================

    def _update_library_page(self):
        has_folders = bool(self.settings.get("music_folders"))
        self.library_stack.set_visible_child_name(
            "library" if has_folders else "welcome")

    def _refresh_library(self):
        """Reload the artist, album and track lists, keeping selections."""
        search = self.search_entry.get_text().strip()
        self._filling = True
        try:
            artists = self.library.artists(search)
            self.artist_store.clear()
            total = sum(count for _name, count in artists)
            self.artist_store.append([f"All Artists ({len(artists):,})",
                                      f"{total:,}", None])
            for name, count in artists:
                self.artist_store.append([name, f"{count:,}", name])
            if self._artist not in {name for name, _count in artists}:
                self._artist = None
            self._select_key(self.artist_view, self.artist_store,
                             self._artist, 2)
        finally:
            self._filling = False
        self._refresh_albums()

    def _refresh_albums(self):
        search = self.search_entry.get_text().strip()
        self._filling = True
        try:
            albums = self.library.albums(self._artist, search)
            self.album_store.clear()
            self.album_store.append(
                [f"All Albums ({len(albums):,})", "", "", None])
            keys = set()
            for album_artist, album, year, _count in albums:
                key = (album_artist, album)
                keys.add(key)
                self.album_store.append(
                    [album or UNKNOWN_ALBUM, album_artist, year, key])
            if self._album not in keys:
                self._album = None
            self._select_key(self.album_view, self.album_store,
                             self._album, 3)
            self.album_artist_column.set_visible(self._artist is None)
        finally:
            self._filling = False
        self._refresh_tracks()

    def _refresh_tracks(self):
        search = self.search_entry.get_text().strip()
        tracks = self.library.tracks(self._artist, self._album, search)
        store = new_store()
        fill_store(store, (track_to_row(track) for track in tracks))
        self.library_list.set_store(store)
        self._mark_playing_rows()
        self._update_status()

    @staticmethod
    def _select_key(view, store, key, column):
        for row in store:
            if row[column] == key:
                view.get_selection().select_iter(row.iter)
                view.scroll_to_cell(row.path, None, False, 0, 0)
                return

    def _on_search_changed(self, _entry):
        self._refresh_library()

    def focus_search(self):
        self._show_sidebar_kind(SIDEBAR_LIBRARY)
        self.search_entry.grab_focus()

    def _on_artist_selected(self, selection):
        if self._filling:
            return
        model, it = selection.get_selected()
        self._artist = model[it][2] if it else None
        self._album = None
        self._refresh_albums()

    def _on_album_selected(self, selection):
        if self._filling:
            return
        model, it = selection.get_selected()
        self._album = model[it][3] if it else None
        self._refresh_tracks()

    def _on_library_activated(self, _list, index):
        """Double-clicking a track plays the tracks shown, from that one."""
        self.play_rows(self.library_list.all_rows(), index)

    def _play_browser_selection(self):
        rows = self.library_list.all_rows()
        if rows:
            self.play_rows(rows, 0)

    def _on_browser_press(self, view, event):
        if event.type != Gdk.EventType.BUTTON_PRESS or event.button != 3:
            return False
        hit = view.get_path_at_pos(int(event.x), int(event.y))
        if not hit:
            return True
        view.get_selection().select_path(hit[0])
        menu = Gtk.Menu()
        self._add_menu_item(menu, "_Play", self._play_browser_selection)
        self._add_menu_item(
            menu, "Add to _Queue",
            lambda: self.add_to_queue(self.library_list.all_rows()))
        self._add_playlist_submenu(menu, self.library_list.all_rows)
        menu.append(Gtk.SeparatorMenuItem())
        self._add_menu_item(
            menu, "Edit _Tags…",
            lambda: self.edit_tags(self.library_list.all_rows()))
        self._add_menu_item(
            menu, "Re_name Files…",
            lambda: self.rename_tracks(self.library_list.all_rows()))
        self._add_menu_item(
            menu, "Look Up on _MusicBrainz…",
            lambda: self.look_up(self.library_list.all_rows()))
        self._add_menu_item(
            menu, "Set _Cover from File…",
            lambda: self.set_cover_from_file(self.library_list.all_rows()))
        self._add_menu_item(
            menu, "Find _Lyrics…",
            lambda: self.find_lyrics(self.library_list.all_rows()))
        if view is self.artist_view and self._artist is not None:
            artist = self._artist
            menu.append(Gtk.SeparatorMenuItem())
            self._add_menu_item(
                menu, "Leave Artist _Out of Random Mix",
                lambda: self.leave_out_of_mix(
                    [{"kind": "artist", "artist": artist}], artist))
        elif view is self.album_view and self._album is not None:
            album_artist, album = self._album
            menu.append(Gtk.SeparatorMenuItem())
            self._add_menu_item(
                menu, "Leave Album _Out of Random Mix",
                lambda: self.leave_out_of_mix(
                    [{"kind": "album", "artist": album_artist,
                      "album": album}], f"“{album or UNKNOWN_ALBUM}”"))
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    # =====================================================================
    # Sidebar and playlists
    # =====================================================================

    def _refresh_sidebar_playlists(self, select=None):
        store = self.sidebar_store
        while store.iter_has_child(self.playlists_header):
            store.remove(store.iter_children(self.playlists_header))
        for name in playlists.list_playlists():
            it = store.append(self.playlists_header,
                              ["audio-x-generic-symbolic", name,
                               SIDEBAR_PLAYLIST, name])
            if name == select:
                self.sidebar.expand_all()
                self.sidebar.get_selection().select_iter(it)
        self.sidebar.expand_all()

    def _show_sidebar_kind(self, kind):
        for row in self.sidebar_store:
            if row[2] == kind:
                self.sidebar.get_selection().select_iter(row.iter)
                return

    def _on_sidebar_changed(self, selection):
        model, it = selection.get_selected()
        if it is None:
            return
        kind, name = model[it][2], model[it][3]
        if kind == SIDEBAR_LIBRARY:
            self.stack.set_visible_child_name("library")
        elif kind == SIDEBAR_QUEUE:
            self.stack.set_visible_child_name("queue")
            self._reveal_playing_soon(self.queue_list)
        elif kind == SIDEBAR_NOW_PLAYING:
            self.stack.set_visible_child_name("nowplaying")
            self._maybe_find_lyrics()
        elif kind == SIDEBAR_PLAYLIST:
            self._open_playlist(name)
            self.stack.set_visible_child_name("playlist")
            self._reveal_playing_soon(self.playlist_list)
        self._update_status()

    def _on_sidebar_activated(self, view, path, _column):
        row = self.sidebar_store[path]
        if row[2] == SIDEBAR_PLAYLIST:
            self.play_current_playlist()

    def _on_sidebar_press(self, view, event):
        if event.type != Gdk.EventType.BUTTON_PRESS or event.button != 3:
            return False
        hit = view.get_path_at_pos(int(event.x), int(event.y))
        if not hit:
            return False
        row = self.sidebar_store[hit[0]]
        if row[2] != SIDEBAR_PLAYLIST:
            return False
        view.get_selection().select_path(hit[0])
        name = row[3]
        menu = Gtk.Menu()
        self._add_menu_item(menu, "_Play", self.play_current_playlist)
        self._add_menu_item(menu, "_Rename…",
                            lambda: self.rename_playlist(name))
        self._add_menu_item(menu, "_Delete",
                            lambda: self.delete_playlist(name))
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    def _open_playlist(self, name):
        self._flush_playlist_save()
        self._current_playlist = name
        self.playlist_title.set_markup(
            f"<b>{GLib.markup_escape_text(name)}</b>")
        tracks = self.library.tracks_by_paths(playlists.load(name))
        store = new_store()
        fill_store(store, (track_to_row(track) for track in tracks))
        for signal in ("row-inserted", "row-deleted", "rows-reordered"):
            store.connect(signal, self._on_playlist_changed)
        self.playlist_store = store
        self.playlist_list.set_store(store)
        self._mark_playing_rows()

    def _on_playlist_changed(self, *_args):
        if self._playlist_save_timeout:
            GLib.source_remove(self._playlist_save_timeout)
        self._playlist_save_timeout = GLib.timeout_add(
            700, self._flush_playlist_save)
        self._update_status()

    def _flush_playlist_save(self):
        if self._playlist_save_timeout:
            GLib.source_remove(self._playlist_save_timeout)
            self._playlist_save_timeout = 0
            if self._current_playlist:
                playlists.save(self._current_playlist,
                               [row_to_track(r) for r in self.playlist_store])
        return False

    def new_playlist(self, rows=None):
        """Create a playlist, optionally starting with some tracks."""
        name = ask_text(self, "New Playlist", "Name of the new playlist:",
                        playlists.unique_name(), "C_reate")
        if not name:
            return None
        if playlists.exists(name):
            self.show_message(f"There is already a playlist called “{name}”.")
            return None
        name = playlists.save(name, [row_to_track(r) for r in rows or []])
        self._refresh_sidebar_playlists(select=None if rows else name)
        return name

    def save_queue_as_playlist(self):
        rows = [list(r) for r in self.queue_store]
        if not rows:
            self.show_message("The queue is empty.")
            return
        name = self.new_playlist(rows)
        if name:
            self.show_message(f"Saved the queue as “{name}”.")

    def add_to_playlist(self, name, rows):
        if not rows:
            return
        existing = self.library.tracks_by_paths(playlists.load(name))
        playlists.save(name, existing + [row_to_track(r) for r in rows])
        if name == self._current_playlist:
            self._open_playlist(name)
        count = len(rows)
        self.show_message(
            f"Added {count:,} track{'s' if count != 1 else ''} to “{name}”.")

    def rename_playlist(self, name):
        new_name = ask_text(self, "Rename Playlist", "New name:", name,
                            "_Rename")
        if not new_name or new_name == name:
            return
        if playlists.exists(new_name):
            self.show_message(
                f"There is already a playlist called “{new_name}”.")
            return
        self._flush_playlist_save()
        new_name = playlists.rename(name, new_name)
        if self._current_playlist == name:
            self._current_playlist = new_name
        self._refresh_sidebar_playlists(select=new_name)

    def delete_playlist(self, name):
        if not confirm(self, f"Delete the playlist “{name}”?",
                       "The music itself will not be touched.", "_Delete"):
            return
        if self._current_playlist == name:
            if self._playlist_save_timeout:
                GLib.source_remove(self._playlist_save_timeout)
                self._playlist_save_timeout = 0
            self._current_playlist = None
        playlists.delete(name)
        self._refresh_sidebar_playlists()
        self._show_sidebar_kind(SIDEBAR_LIBRARY)

    def play_current_playlist(self):
        rows = self.playlist_list.all_rows()
        if rows:
            self.play_rows(rows, 0)

    def _on_playlist_activated(self, _list, index):
        self.play_rows(self.playlist_list.all_rows(), index)

    def remove_from_playlist(self):
        self.playlist_list.remove_selected()

    # =====================================================================
    # Context menus for tracks
    # =====================================================================

    @staticmethod
    def _add_menu_item(menu, label, callback):
        item = Gtk.MenuItem.new_with_mnemonic(label)
        item.connect("activate", lambda *_: callback())
        menu.append(item)
        return item

    def _add_playlist_submenu(self, menu, get_rows, exclude=None):
        item = Gtk.MenuItem.new_with_mnemonic("Add to P_laylist")
        submenu = Gtk.Menu()
        self._add_menu_item(submenu, "_New Playlist…",
                            lambda: self.new_playlist(get_rows()))
        names = [n for n in playlists.list_playlists() if n != exclude]
        if names:
            submenu.append(Gtk.SeparatorMenuItem())
        for name in names:
            entry = Gtk.MenuItem(label=name)
            entry.connect("activate",
                          lambda _i, n=name: self.add_to_playlist(
                              n, get_rows()))
            submenu.append(entry)
        item.set_submenu(submenu)
        menu.append(item)

    def _on_track_menu(self, track_list, event, kind):
        rows = track_list.selected_rows()
        if not rows:
            return
        menu = Gtk.Menu()
        if kind == "queue":
            index = track_list.selected_paths()[0].get_indices()[0]
            self._add_menu_item(
                menu, "_Play",
                lambda: self.play_queue_row(self.queue_store[index].iter))
            self._add_menu_item(menu, "Play _Next",
                                lambda: self.move_to_play_next())
            self._add_menu_item(menu, "_Remove from Queue",
                                self.remove_from_queue)
        else:
            self._add_menu_item(menu, "_Play",
                                lambda: self.play_rows(rows, 0))
            self._add_menu_item(menu, "Play _Next",
                                lambda: self.add_to_queue(rows, play_next=True))
            self._add_menu_item(menu, "Add to _Queue",
                                lambda: self.add_to_queue(rows))
            if kind == "playlist":
                self._add_menu_item(menu, "_Remove from Playlist",
                                    self.remove_from_playlist)
        self._add_playlist_submenu(
            menu, lambda: rows,
            exclude=self._current_playlist if kind == "playlist" else None)
        menu.append(Gtk.SeparatorMenuItem())
        self._add_menu_item(menu, "Edit _Tags…",
                            lambda: self.edit_tags(rows, track_list))
        self._add_menu_item(menu, "Re_name Files…",
                            lambda: self.rename_tracks(rows))
        self._add_menu_item(menu, "Look Up on _MusicBrainz…",
                            lambda: self.look_up(rows))
        self._add_menu_item(menu, "Set _Cover from File…",
                            lambda: self.set_cover_from_file(rows))
        self._add_menu_item(menu, "Find _Lyrics…",
                            lambda: self.find_lyrics(rows))
        self._add_menu_item(menu, "Search for L_yrics…",
                            lambda: self.search_lyrics(rows))
        self._add_menu_item(menu, "Open Containing _Folder",
                            lambda: self.open_folder(rows[0][COL_PATH]))
        menu.append(Gtk.SeparatorMenuItem())
        self._add_menu_item(menu, "Leave _Out of Random Mix",
                            lambda: self._leave_tracks_out(rows))
        if kind == "queue":
            self._add_menu_item(menu, "_Clear Queue", self.clear_queue)
        menu.show_all()
        menu.popup_at_pointer(event)

    # =====================================================================
    # Editing tags
    # =====================================================================

    def _list_on_page(self):
        lists = {"library": self.library_list, "queue": self.queue_list,
                 "playlist": self.playlist_list}
        return lists.get(self.stack.get_visible_child_name())

    def _selected_rows_on_page(self):
        track_list = self._list_on_page()
        return track_list.selected_rows() if track_list else []

    def edit_selected_tags(self):
        rows = self._selected_rows_on_page()
        if rows:
            self.edit_tags(rows, self._list_on_page())
        else:
            self.show_message("Select the tracks you want to edit first.")

    def _with_selection(self, action):
        rows = self._selected_rows_on_page()
        if rows:
            action(rows)
        else:
            self.show_message("Select some tracks (or an album) first.")

    def look_up(self, rows, parent=None):
        """Look an album up on MusicBrainz, review, then write. If asked
        to in the review, Rename Files opens afterwards. Returns what was
        moved, as {old path: new path} (empty if nothing was)."""
        paths = list(dict.fromkeys(row[COL_PATH] for row in rows))
        files, unreadable = renamer.read_files(paths)
        if unreadable:
            self._show_error("Some files cannot be read",
                             "\n".join(unreadable[:20]))
        if not files:
            return {}
        dialog = LookupDialog(parent or self, files, self.settings)
        chosen = None
        while dialog.run() == Gtk.ResponseType.OK:
            changes = dialog.changes()
            if not changes:
                self._show_error("Nothing would change",
                                 "Your tags already match this release.",
                                 parent=dialog, kind=Gtk.MessageType.INFO)
                continue
            review = ReviewDialog(dialog, changes, originals=dict(files))
            rename = review.add_option(
                "Then open Re_name Files…",
                bool(self.settings.get("rename_after_lookup")),
                "After writing the tags, choose whether to rename the files "
                "and folders to match them. Nothing is renamed until you "
                "have seen the preview.")
            confirmed = review.run() == Gtk.ResponseType.OK
            corrected = review.changes()
            self.settings.set("rename_after_lookup", rename.get_active())
            review.destroy()
            if confirmed and corrected:
                chosen = (corrected, dialog.cover)
                break
        dialog.destroy()
        self.settings.save()
        if chosen and self._write_tag_changes(*chosen) and \
                self.settings.get("rename_after_lookup"):
            return self._rename_paths([path for path, _tags in files],
                                      parent)
        return {}

    def set_cover_from_file(self, rows):
        """Use an image of your own as the cover."""
        paths = list(dict.fromkeys(row[COL_PATH] for row in rows))
        chooser = Gtk.FileChooserNative.new(
            "Choose a Cover Image", self, Gtk.FileChooserAction.OPEN,
            "_Use", "_Cancel")
        images = Gtk.FileFilter()
        images.set_name("JPEG and PNG images")
        for mime in ("image/jpeg", "image/png"):
            images.add_mime_type(mime)
        chooser.add_filter(images)
        chooser.set_current_folder(os.path.dirname(paths[0]))
        image_path = chooser.get_filename() \
            if chooser.run() == Gtk.ResponseType.ACCEPT else None
        chooser.destroy()
        if not image_path:
            return
        try:
            with open(image_path, "rb") as handle:
                data = handle.read()
        except OSError as error:
            self._show_error("Cannot read that image", str(error))
            return
        if tags.image_mime(data) not in ("image/jpeg", "image/png"):
            self._show_error("Not a JPEG or PNG image",
                             "Covers need to be JPEG or PNG images.")
            return
        changes = add_cover_changes({}, paths, data,
                                    os.path.basename(image_path),
                                    self.settings)
        if not changes:
            self._show_error(
                "Covers are switched off",
                "Turn on embedding covers or saving them in the album "
                "folder in Edit → Preferences → Tags & Covers.")
            return
        review = ReviewDialog(self, changes, action_label="_Use This Cover")
        confirmed = review.run() == Gtk.ResponseType.OK
        corrected = review.changes()
        review.destroy()
        if confirmed and corrected:
            self._write_tag_changes(corrected, data)

    def rename_selected_tracks(self):
        rows = self._selected_rows_on_page()
        if rows:
            self.rename_tracks(rows)
        else:
            self.show_message("Select the tracks you want to rename first.")

    def rename_tracks(self, rows):
        """Rename files and/or album folders from a pattern."""
        self._rename_paths(list(dict.fromkeys(
            row[COL_PATH] for row in rows)))

    def _rename_paths(self, paths, parent=None):
        """Show Rename Files for some paths and carry it out. Returns what
        was moved, as {old path: new path}."""
        files, unreadable = renamer.read_files(paths)
        if unreadable:
            self._show_error("Some files cannot be read",
                             "\n".join(unreadable[:20]), parent=parent)
        if not files:
            return {}
        roots = self.settings.get("music_folders") or []
        dialog = RenameDialog(parent or self, files, self.settings, roots)
        plan = None
        if dialog.run() == Gtk.ResponseType.OK:
            dialog.remember_patterns()
            plan = dialog.plan
        dialog.destroy()
        if not plan or not plan.has_changes or plan.problems:
            return {}

        moved, failures = renamer.carry_out(plan, keep_folders=roots)
        self.library.rename_paths(moved)
        playlists.rename_paths(moved)
        self._after_files_moved(moved)
        renamed = sum(1 for old, new in plan.rows
                      if renamer.map_path(old, moved) != old)
        if renamed:
            self.show_message(f"Renamed {renamed:,} file"
                              f"{'s' if renamed != 1 else ''}.")
        if failures:
            self._show_error("Some files could not be renamed",
                             "\n".join(failures[:20]) + "\n\nA record of "
                             "every rename is kept in " + renamer.RENAME_LOG,
                             parent=parent)
        return moved

    def _after_files_moved(self, moved):
        """Point the queue, player and lists at the files' new names."""
        if not moved:
            return
        for row in self.queue_store:
            new_path = renamer.map_path(row[COL_PATH], moved)
            if new_path != row[COL_PATH]:
                row[COL_PATH] = new_path
        if self.current_track:
            self.current_track["path"] = renamer.map_path(
                self.current_track["path"], moved)
            self.mpris.notify("Metadata")
        if self.player.current_path:
            # The file keeps playing (it is already open); this just makes
            # sure Spearmint knows its new name.
            self.player.current_path = renamer.map_path(
                self.player.current_path, moved)
        randommix.follow_moved_files(
            self.settings, lambda path: renamer.map_path(path, moved))
        self.settings.save()
        self._refresh_library()
        if self._current_playlist:
            self._open_playlist(self._current_playlist)
        self._schedule_queue_save()

    def edit_tags(self, rows, source=None, parent=None):
        """Open the tag editor for some tracks, review, then write.

        When one track is edited from a list ('source'), the editor has
        Previous and Next buttons for moving through that list."""
        paths = list(dict.fromkeys(row[COL_PATH] for row in rows))
        neighbours, index = None, 0
        if len(paths) == 1 and source is not None:
            neighbours = list(dict.fromkeys(
                row[COL_PATH] for row in source.all_rows()))
            if paths[0] in neighbours and len(neighbours) > 1:
                index = neighbours.index(paths[0])
            else:
                neighbours = None

        # One editor window is used throughout; moving to another track
        # loads that track's tags into it.
        editor = None
        while True:
            if neighbours:
                paths = [neighbours[index]]
                self._highlight_track(source, paths[0])
            originals, unreadable = [], []
            for path in paths:
                try:
                    originals.append((path, tags.read_editable(path)))
                except tags.TagError as error:
                    unreadable.append(f"{os.path.basename(path)}: {error}")
            if unreadable:
                self._show_error("Some files cannot be edited",
                                 "\n".join(unreadable[:20]), parent=editor)
            if not originals:
                break

            position = (index, len(neighbours)) if neighbours else None
            if editor is None:
                editor = TagEditorDialog(parent or self, originals,
                                         self.library.genres(),
                                         position=position,
                                         settings=self.settings)
            else:
                editor.load(originals, position, editor.current_tab)
            move = self._run_tag_editor(editor, originals)
            if move is None:
                break
            index += move
        if editor is not None:
            editor.destroy()

    def _run_tag_editor(self, editor, originals):
        """Run one tag editor until it is done. Returns -1 or +1 to move to
        the previous or next track, or None when finished."""
        while True:
            response = editor.run()
            if response == RESPONSE_PREVIOUS:
                step = -1
            elif response == RESPONSE_NEXT:
                step = 1
            elif response == Gtk.ResponseType.OK:
                step = None
            else:
                # Cancel, or the window was closed: check for unsaved edits.
                if editor.validate() or not editor.changes():
                    return None
                choice = self._ask_save_changes(editor)
                if choice == "discard":
                    return None
                if choice == "keep-editing":
                    continue
                step = None                       # save them
            problem = editor.validate()
            if problem:
                self._show_error("Please check the numbers", problem,
                                 parent=editor)
                continue
            proposed = editor.changes()
            if not proposed:
                if step is not None:
                    return step                   # nothing to save: move on
                self._show_error("Nothing has changed",
                                 "The tags are the same as before.",
                                 parent=editor, kind=Gtk.MessageType.INFO)
                continue
            review = ReviewDialog(
                editor, proposed, originals=dict(originals),
                action_label="_Write Tags" if step is None
                else "_Save and Continue")
            confirmed = review.run() == Gtk.ResponseType.OK
            corrected = review.changes()
            review.destroy()
            if not confirmed:
                continue                          # back to the editor
            if corrected:
                self._write_tag_changes(corrected)
            return step

    @staticmethod
    def _ask_save_changes(parent):
        """'save', 'discard' or 'keep-editing'."""
        dialog = Gtk.MessageDialog(
            transient_for=parent, modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text="Save your changes to the tags?")
        dialog.format_secondary_text(
            "You have changed some tags but not saved them.")
        dialog.add_buttons("Close _Without Saving", 1, "_Cancel", 2,
                           "_Save…", 3)
        dialog.set_default_response(3)
        answer = dialog.run()
        dialog.destroy()
        return {1: "discard", 3: "save"}.get(answer, "keep-editing")

    def _highlight_track(self, track_list, path):
        """Select a track in a list and scroll to it."""
        store = track_list.store
        if store is None:
            return
        for row in store:
            if row[COL_PATH] == path:
                selection = track_list.view.get_selection()
                selection.unselect_all()
                selection.select_path(row.path)
                track_list.view.scroll_to_cell(row.path, None, True, 0.5, 0)
                return

    def _write_tag_changes(self, changes, cover_data=None):
        """Write reviewed changes. Returns True if every one succeeded."""
        # A file that is playing is stopped while it is rewritten, then
        # carries on from the same point.
        resume = None
        if self.playback_state != "stopped" and \
                self.player.current_path in changes:
            resume = (self.player.position(), self.playback_state)
            self.player.stop()

        self.get_window().set_cursor(Gdk.Cursor.new_from_name(
            self.get_display(), "wait"))
        written, failures = [], []
        for count, (path, differences) in enumerate(changes.items(), 1):
            try:
                if "lrc_file" in differences:
                    # Time-synced lyrics saved as a .lrc file
                    lyrics.write_lrc_file(path, differences["lrc_file"][1])
                    continue
                if "folder_cover" in differences:
                    # A cover image saved in the album folder
                    tags.save_folder_cover(
                        os.path.dirname(path), cover_data,
                        os.path.splitext(os.path.basename(path))[0])
                    continue
                fields = {field: new for field, (_old, new)
                          in differences.items() if field != "cover"}
                if fields:
                    tags.write_tags(path, fields)
                if "cover" in differences:
                    tags.embed_cover(path, cover_data)
                written.append(path)
            except (tags.TagError, OSError) as error:
                failures.append(f"{os.path.basename(path)}: {error}")
            if count % 10 == 0:
                self.status_label.set_text(
                    f"Writing tags… {count:,} of {len(changes):,}")
                while Gtk.events_pending():
                    Gtk.main_iteration()
        self.get_window().set_cursor(None)

        self.library.refresh_files(written)
        self._after_tags_changed(written)
        if resume:
            it = self._find_uid(self.current_uid)
            if it is not None:
                position, state = resume
                self.play_queue_row(it, position, remember=False)
                if state == "paused":
                    self.pause()
        if written:
            self.show_message(f"Updated {len(written):,} "
                              f"file{'s' if len(written) != 1 else ''}.")
        if cover_data and self.current_track:
            self._show_cover()          # the player bar shows the new cover
        if failures:
            self._show_error(
                f"{len(failures):,} file{'s' if len(failures) != 1 else ''}"
                " could not be changed", "\n".join(failures[:20]))
        return not failures

    def _after_tags_changed(self, paths):
        """Show new tags everywhere: library, queue, playlist, player bar
        and the Cinnamon sound applet."""
        if not paths:
            return
        tracks = {t["path"]: t for t in self.library.tracks_by_paths(paths)}
        for row in self.queue_store:
            track = tracks.get(row[COL_PATH])
            if track is None:
                continue
            new = track_to_row(track)
            for column in (COL_ICON, COL_PLAYED, COL_UID):
                new[column] = row[column]
            self.queue_store.set(row.iter, ALL_COLUMNS, new)
        if self.current_track and self.current_track["path"] in tracks:
            self.current_track = row_to_track(
                track_to_row(tracks[self.current_track["path"]]))
            self._show_now_playing()
            self.mpris.notify("Metadata")
        self._refresh_library()
        if self._current_playlist:
            self._open_playlist(self._current_playlist)
        self._schedule_queue_save()
        if self.current_track:
            self.now_playing.set_track(self.current_track,
                                       self._cover_pixbuf)

    def _show_error(self, message, detail, parent=None,
                    kind=Gtk.MessageType.WARNING):
        dialog = Gtk.MessageDialog(
            transient_for=parent or self, modal=True, message_type=kind,
            buttons=Gtk.ButtonsType.CLOSE, text=message)
        dialog.format_secondary_text(detail)
        dialog.run()
        dialog.destroy()

    # =====================================================================
    # Lyrics
    # =====================================================================

    def _follow_lyrics(self):
        """Keeps time-synced lyrics in step with the music."""
        if self._closed:
            return False
        if self.playback_state == "playing" and \
                self.stack.get_visible_child_name() == "nowplaying":
            self.now_playing.follow(self.player.position())
        return True

    def _tidy_found(self, found):
        if found and self.settings.get("mb_plain_punctuation"):
            for key in ("plain", "synced"):
                found[key] = plain_punctuation(found[key])
        return found

    def _window_on_screen(self):
        """True unless the window is hidden in the tray or minimised."""
        gdk_window = self.get_window()
        return self.get_visible() and gdk_window is not None and not (
            gdk_window.get_state() & Gdk.WindowState.ICONIFIED)

    def _maybe_find_lyrics(self):
        """Look for lyrics automatically when the Now Playing page is on
        screen and shows a track that has none (they are only saved if you
        choose). Nothing is looked up while the window is hidden or
        minimised, or for a track already looked up."""
        track = self.current_track
        if (track and self.settings.get("lyrics_auto_find") and
                self._window_on_screen() and
                self.stack.get_visible_child_name() == "nowplaying" and
                not self.now_playing.file_has_lyrics and
                self._lyrics_looked_up != track["path"]):
            self._find_current_lyrics()

    def _find_current_lyrics(self):
        track = self.current_track
        if not track:
            return
        self._lyrics_looked_up = track["path"]
        self._lyrics_generation += 1
        generation = self._lyrics_generation
        self.now_playing.show_busy("Looking for lyrics online…")

        def done(found, error):
            if generation != self._lyrics_generation:
                return                       # the track has changed since
            if error:
                self.now_playing.show_message(error)
            else:
                self.now_playing.show_fetched(self._tidy_found(found))

        run_in_background(lambda: lyrics.find(
            track.get("artist"), track.get("title"), track.get("album"),
            track.get("duration")), done)

    def _lyrics_changes(self, found_by_path):
        """Changes for saving lyrics found online, following the settings:
        {path: {"lyrics": (old, new)}}, plus .lrc files if wanted."""
        changes = {}
        for path, found in found_by_path.items():
            if not found or not (found["plain"] or found["synced"]):
                continue
            synced = found["synced"]
            if synced and self.settings.get("lyrics_embed_synced"):
                text = synced
            else:
                text = found["plain"] or lyrics.to_plain(synced)
            old = lyrics.read_embedded(path)
            if text and text != old:
                changes[path] = {"lyrics": (old, text)}
            if synced and self.settings.get("lyrics_save_lrc"):
                old_lrc = lyrics.read_lrc_file(path)
                if synced != old_lrc:
                    changes[lyrics.lrc_path(path)] = {
                        "lrc_file": (old_lrc, synced)}
        return changes

    def _review_and_write(self, changes, originals=None):
        review = ReviewDialog(self, changes, originals=originals)
        confirmed = review.run() == Gtk.ResponseType.OK
        corrected = review.changes()
        review.destroy()
        if confirmed and corrected:
            self._write_tag_changes(corrected)

    def _save_fetched_lyrics(self, found):
        track = self.current_track
        if not track or not found:
            return
        changes = self._lyrics_changes({track["path"]: found})
        if not changes:
            self.show_message("Those lyrics are already in the file.")
            return
        self._review_and_write(changes)

    def search_lyrics(self, rows):
        """Search for one track's lyrics by hand and pick the right ones."""
        if not rows:
            return
        track = row_to_track(rows[0])
        dialog = LyricsSearchDialog(self, track)
        chosen = None
        if dialog.run() == Gtk.ResponseType.OK:
            chosen = self._tidy_found(dict(dialog.chosen)) \
                if dialog.chosen else None
        dialog.destroy()
        if not chosen:
            return
        changes = self._lyrics_changes({track["path"]: chosen})
        if not changes:
            self.show_message("Those lyrics are already in the file.")
            return
        self._review_and_write(changes)

    def _edit_current_lyrics(self):
        if self.current_track:
            self.edit_tags([track_to_row(self.current_track)])

    def find_lyrics(self, rows):
        """Find lyrics online for some tracks (an album, say), then review
        and save them."""
        tracks = list({row[COL_PATH]: row_to_track(row)
                       for row in rows}.values())
        skip_existing = self.settings.get("lyrics_only_missing") and \
            len(tracks) > 1
        progress = Gtk.Dialog(title="Finding Lyrics", transient_for=self,
                              modal=True)
        progress.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        box = progress.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)
        label = Gtk.Label(xalign=0)
        bar = Gtk.ProgressBar()
        bar.set_size_request(380, -1)
        box.pack_start(label, False, False, 0)
        box.pack_start(bar, False, False, 0)
        progress.show_all()
        state = {"cancelled": False, "found": {}, "missing": 0,
                 "skipped": 0, "error": None}
        progress.connect("response", lambda *_: state.update(cancelled=True))

        def update(index, title):
            label.set_text(f"Looking for the lyrics of “{title}”… "
                           f"({index + 1} of {len(tracks)})")
            bar.set_fraction(index / max(len(tracks), 1))
            return False

        def work():
            for index, track in enumerate(tracks):
                if state["cancelled"]:
                    break
                GLib.idle_add(update, index, track["title"])
                if skip_existing and lyrics.read_embedded(track["path"]):
                    state["skipped"] += 1
                    continue
                def waiting(seconds, index=index):
                    GLib.idle_add(label.set_text,
                                  f"The lyrics service asked Spearmint to "
                                  f"slow down, so it is waiting "
                                  f"{seconds:.0f} seconds… "
                                  f"({index + 1} of {len(tracks)})")
                try:
                    found = lyrics.find(track["artist"], track["title"],
                                        track["album"], track["duration"],
                                        on_wait=waiting)
                except lyrics.LyricsError as error:
                    state["error"] = str(error)
                    break
                if found and (found["plain"] or found["synced"]):
                    state["found"][track["path"]] = self._tidy_found(found)
                else:
                    state["missing"] += 1
            return state

        def done(_result, error):
            progress.destroy()
            if state["cancelled"] and not state["found"]:
                return
            if state["error"] or error:
                detail = state["error"] or error
                if state["found"]:
                    detail += (f"\n\nThe lyrics found before this "
                               f"({len(state['found']):,} track"
                               f"{'s' if len(state['found']) != 1 else ''}) "
                               f"are shown next so you can save them.")
                self._show_error("Could not finish finding lyrics", detail)
            summary = [f"Found lyrics for {len(state['found']):,} of "
                       f"{len(tracks):,} track"
                       f"{'s' if len(tracks) != 1 else ''}"]
            if state["skipped"]:
                summary.append(f"{state['skipped']:,} already had lyrics")
            if state["missing"]:
                summary.append(f"{state['missing']:,} not found – right-click "
                               f"one and choose Search for Lyrics… to "
                               f"search by hand")
            self.show_message(", ".join(summary) + ".", seconds=10)
            changes = self._lyrics_changes(state["found"])
            if changes:
                self._review_and_write(changes)

        run_in_background(work, done)

    def open_folder(self, path):
        uri = Gio.File.new_for_path(os.path.dirname(path)).get_uri()
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
        except GLib.Error as error:
            self.show_message(f"Could not open the folder: {error.message}")

    # =====================================================================
    # The play queue
    # =====================================================================

    def _new_queue_row(self, row):
        row = list(row)
        row[COL_ICON] = ""
        row[COL_PLAYED] = False
        row[COL_UID] = next(self._uids)
        return row

    def _find_uid(self, uid):
        """Find a queue row by its unique number. Recently used rows are
        remembered, so this does not have to search a long queue often."""
        if uid is None:
            return None
        store = self.queue_store
        ref = self._uid_refs.get(uid)
        if ref is not None and ref.valid():
            it = store.get_iter(ref.get_path())
            if store[it][COL_UID] == uid:
                return it
        for row in store:
            if row[COL_UID] == uid:
                if len(self._uid_refs) > 50:
                    self._uid_refs.clear()
                self._uid_refs[uid] = Gtk.TreeRowReference.new(
                    store, row.path)
                return row.iter
        return None

    def _current_index(self):
        it = self._find_uid(self.current_uid)
        return self.queue_store.get_path(it).get_indices()[0] if it else None

    @contextlib.contextmanager
    def _queue_batch(self):
        """Make several changes to the queue, running the 'queue changed'
        handler once at the end rather than once per row."""
        self._bulk_queue_change = True
        try:
            yield
        finally:
            self._bulk_queue_change = False
            self._on_queue_changed()

    def _schedule_queue_save(self):
        if self._queue_save_timeout:
            GLib.source_remove(self._queue_save_timeout)
        self._queue_save_timeout = GLib.timeout_add_seconds(
            2, self._save_queue)

    def _replace_queue(self, rows):
        """Swap the whole queue for new rows in one go."""
        with self._queue_batch():
            self.queue_store.clear()
            fill_store(self.queue_store,
                       (self._new_queue_row(row) for row in rows))
        self._shuffle_history = []
        self._next_hint = None

    def open_paths(self, paths, mode="play"):
        """Play or queue files, folders or playlists given from outside
        Spearmint (the file manager, or a command). 'mode' is "play"
        (replace the queue), "enqueue" (add to the end) or "next" (after
        the current track)."""
        from spearmint.library import expand_paths
        files = expand_paths(paths)
        tracks = self.library.tracks_by_paths(files) if files else []
        if not tracks:
            names = ", ".join(os.path.basename(p.rstrip("/")) or p
                              for p in paths[:3])
            self.show_message(f"No music found in {names}.")
            return
        rows = [track_to_row(track) for track in tracks]
        idle = self.playback_state == "stopped"
        if mode == "play":
            self.play_rows(rows, 0)
            return
        first_new = len(self.queue_store) if mode == "enqueue" else \
            (self._current_index() + 1 if self._current_index() is not None
             else 0)
        self.add_to_queue(rows, play_next=(mode == "next"))
        # Nothing was playing: start with the first of the new tracks.
        if idle and first_new < len(self.queue_store):
            self.play_queue_row(self.queue_store[first_new].iter)

    def play_rows(self, rows, start_index):
        """Replace the queue with these rows and start playing one. (This
        ends a random mix: you have chosen something to play.)"""
        self.set_random_mix(False, quietly=True)
        self._replace_queue(rows)
        if len(self.queue_store) > start_index:
            self.play_queue_row(self.queue_store[start_index].iter)

    def add_to_queue(self, rows, play_next=False):
        if not rows:
            return
        position = -1
        if play_next:
            index = self._current_index()
            position = 0 if index is None else index + 1
        with self._queue_batch():
            insert = self.queue_store.insert_with_valuesv
            for offset, row in enumerate(rows):
                insert(position if position < 0 else position + offset,
                       ALL_COLUMNS, self._new_queue_row(row))
        count = len(rows)
        where = "to play next" if play_next else "to the queue"
        self.show_message(
            f"Added {count:,} track{'s' if count != 1 else ''} {where}.")

    def move_to_play_next(self):
        """Move the selected queue rows to just after the current track."""
        rows = self.queue_list.selected_rows()
        if not rows:
            return
        current = self.current_uid
        moving = {row[COL_UID] for row in rows}
        if current in moving:
            return
        with self._queue_batch():
            self.queue_list.remove_selected()
            index = self._current_index()
            position = 0 if index is None else index + 1
            insert = self.queue_store.insert_with_valuesv
            for offset, row in enumerate(rows):
                insert(position + offset, ALL_COLUMNS, row)

    def remove_from_queue(self):
        current_index = self._current_index()
        with self._queue_batch():
            removed = self.queue_list.remove_selected()
        if current_index is not None and self._find_uid(
                self.current_uid) is None:
            # The playing track was removed: carry on from the row that
            # has moved into its place.
            earlier = sum(1 for i in removed if i < current_index)
            self._next_hint = current_index - earlier

    def clear_queue(self):
        self.set_random_mix(False, quietly=True)
        self._replace_queue([])

    def _on_queue_changed(self, *_args):
        if self._bulk_queue_change:
            return
        if self.mix_on:
            self._schedule_mix_top_up()
        self._recheck_lined_up_track()
        self.sidebar.queue_draw()
        if self.stack.get_visible_child_name() == "queue":
            self._update_status()
        self._schedule_queue_save()

    def _on_queue_activated(self, _list, index):
        self.play_queue_row(self.queue_store[index].iter)

    def _save_queue(self):
        if self._queue_save_timeout:
            GLib.source_remove(self._queue_save_timeout)
            self._queue_save_timeout = 0
        position = self._resume_position
        if self.playback_state != "stopped":
            position = self.player.position()
        data = {
            "paths": [row[COL_PATH] for row in self.queue_store],
            "current": self._current_index(),
            "position": position,
        }
        try:
            write_json_atomically(QUEUE_FILE, data)
        except OSError as error:
            print(f"Spearmint: could not save the queue: {error}")
        return False

    def _load_queue(self):
        data = read_json(QUEUE_FILE, {})
        paths = data.get("paths") or []
        if not paths:
            return
        current = data.get("current")
        current_path = paths[current] if isinstance(current, int) and \
            0 <= current < len(paths) else None
        self._replace_queue(
            track_to_row(track)
            for track in self.library.tracks_by_paths(paths))
        if current_path:
            for row in self.queue_store:
                if row[COL_PATH] == current_path:
                    self.current_uid = row[COL_UID]
                    self.current_track = row_to_track(row)
                    self._resume_position = float(data.get("position") or 0)
                    break
        if self._queue_save_timeout:
            GLib.source_remove(self._queue_save_timeout)
            self._queue_save_timeout = 0
        self._show_now_playing()
        self._show_cover()
        self.now_playing.set_track(self.current_track, self._cover_pixbuf)

    # =====================================================================
    # Choosing what plays next
    # =====================================================================

    def _next_iter(self, automatic):
        store = self.queue_store
        count = len(store)
        if count == 0:
            return None
        current = self._current_index()

        if automatic and self.repeat_mode == "one" and current is not None:
            return store[current].iter

        if self.shuffle:
            unplayed = [i for i in range(count)
                        if not store[i][COL_PLAYED] and i != current]
            if not unplayed:
                if self.repeat_mode == "off" and automatic:
                    return None
                for row in store:
                    row[COL_PLAYED] = False
                unplayed = [i for i in range(count) if i != current] or \
                    [current]
            return store[random.choice(unplayed)].iter

        if current is None:
            index = self._next_hint or 0
            if index < count:
                return store[index].iter
            return store[0].iter if self.repeat_mode == "all" else None
        if current + 1 < count:
            return store[current + 1].iter
        if self.mix_on and self._top_up_mix() and \
                current + 1 < len(store):
            return store[current + 1].iter
        if self.repeat_mode == "all":
            return store[0].iter
        return None

    # =====================================================================
    # Random Mix
    # =====================================================================

    def set_random_mix(self, on, quietly=False):
        """Start or end a random mix. Starting one keeps the track that is
        playing and replaces the rest of the queue with random tracks."""
        on = bool(on)
        if on == self.mix_on:
            self._show_mix_state()
            return
        if on:
            allowed, total = self.random_mix.counts()
            if not allowed:
                self._show_mix_state()
                self.show_message(
                    "There is nothing for Random Mix to choose from." if
                    not total else "Every track is left out of Random Mix "
                    "(see Edit → Preferences → Random Mix).")
                return
        self.mix_on = on
        self.settings.set("random_mix", on)
        self._show_mix_state()
        if on:
            self._start_mix()
        elif not quietly:
            self.show_message("Random Mix is off. The tracks already in the "
                              "queue stay there.")

    def _show_mix_state(self):
        self._syncing = True
        self.mix_menu_item.set_active(self.mix_on)
        self.mix_button.set_active(self.mix_on)
        self._syncing = False
        if self.mix_on:
            self.queue_title.set_markup(
                "<b>Play Queue</b>   <small>Random Mix: more tracks are "
                "added as you go</small>")
        else:
            self.queue_title.set_markup("<b>Play Queue</b>")

    def _start_mix(self):
        store = self.queue_store
        current = self._current_index()
        playing = self.playback_state != "stopped" and current is not None
        keep = [store[current][COL_PATH]] if playing else []
        last_artist = store[current][COL_ARTIST] if playing else None
        previous = self._mix_tail(current + 1) if playing else []
        rows = [track_to_row(track) for track in self.random_mix.choose(
            randommix.MIX_AHEAD, avoid=keep, last_artist=last_artist,
            previous=previous)]
        if playing:
            # Keep the playing track; everything else makes way.
            with self._queue_batch():
                for index in range(len(store) - 1, -1, -1):
                    if store[index][COL_UID] != self.current_uid:
                        store.remove(store[index].iter)
                insert = store.insert_with_valuesv
                for row in rows:
                    insert(-1, ALL_COLUMNS, self._new_queue_row(row))
            self._shuffle_history = []
        else:
            self._replace_queue(rows)
            if len(store):
                self.play_queue_row(store[0].iter)
        self.show_message("Random Mix is on. More tracks are added as you "
                          "get near the end of the queue.")

    def _mix_tail(self, end):
        """The last few queue tracks before position 'end', which Random
        Mix uses to keep Christmas songs apart."""
        start = max(0, end - randommix.LOOK_BACK)
        return [row_to_track(self.queue_store[index])
                for index in range(start, end)]

    def _schedule_mix_top_up(self):
        """Top the mix up shortly (after a drag or a burst of changes has
        finished, rather than in the middle of one)."""
        if self._mix_timeout:
            GLib.source_remove(self._mix_timeout)

        def run():
            self._mix_timeout = 0
            self._top_up_mix()
            return False
        self._mix_timeout = GLib.timeout_add(300, run)

    def _top_up_mix(self):
        """Add more random tracks when the queue is running low, and tidy
        away tracks played a while ago. Returns True if tracks were added."""
        if not self.mix_on or self._closed:
            return False
        store = self.queue_store
        current = self._current_index()
        start = current + 1 if current is not None else \
            min(self._next_hint or 0, len(store))
        ahead = len(store) - start
        added = False
        if ahead < randommix.TOP_UP_BELOW:
            last_artist = store[len(store) - 1][COL_ARTIST] \
                if len(store) else None
            tracks = self.random_mix.choose(
                randommix.MIX_AHEAD - ahead,
                avoid=[row[COL_PATH] for row in store],
                last_artist=last_artist,
                previous=self._mix_tail(len(store)))
            if tracks:
                with self._queue_batch():
                    insert = store.insert_with_valuesv
                    for track in tracks:
                        insert(-1, ALL_COLUMNS,
                               self._new_queue_row(track_to_row(track)))
                added = True
        if current is not None and current > randommix.KEEP_PLAYED:
            with self._queue_batch():
                for _ in range(current - randommix.KEEP_PLAYED):
                    store.remove(store.get_iter_first())
        return added

    def leave_out_of_mix(self, items, description):
        """Add artists, albums or tracks to those Random Mix leaves out."""
        excluded = list(self.settings.get("mix_excluded") or [])
        for item in items:
            if item not in excluded:
                excluded.append(item)
        self.settings.set("mix_excluded", excluded)
        self.settings.save()
        self._drop_left_out_from_mix()
        self.show_message(f"{description} will be left out of Random Mix. "
                          f"To undo this, see Edit → Preferences → Random "
                          f"Mix.", seconds=10)

    def _leave_tracks_out(self, rows):
        items = [{"kind": "track", "path": row[COL_PATH],
                  "title": row_to_track(row).get("title") or "",
                  "artist": row[COL_ARTIST] or ""} for row in rows]
        count = len(items)
        title = items[0]["title"] or os.path.basename(items[0]["path"])
        self.leave_out_of_mix(items, f"“{title}”" if count == 1
                              else f"{count:,} tracks")

    def _drop_left_out_from_mix(self):
        """Take tracks that are now left out off the upcoming part of a
        random mix (the playing track and those already played stay)."""
        if not self.mix_on:
            return
        exclusions = randommix.Exclusions(self.settings)
        store = self.queue_store
        current = self._current_index()
        start = current + 1 if current is not None else 0
        doomed = [store[i].iter for i in range(start, len(store))
                  if randommix.is_left_out(
                      exclusions.reason(row_to_track(store[i])))]
        if doomed:
            with self._queue_batch():
                for it in doomed:
                    store.remove(it)

    def _recheck_lined_up_track(self):
        """If the next track was already lined up for gapless playback
        and the queue has changed since (Play Next, say), line up the
        right one instead."""
        if self._pending_uid is None:
            return
        it = self._next_iter(automatic=True)
        if it is not None and self.queue_store[it][COL_UID] != \
                self._pending_uid:
            self._pending_uid = self.queue_store[it][COL_UID]
            self.player.change_next(self.queue_store[it][COL_PATH])

    def _provide_next_track(self):
        """Called just before a track ends, for gapless playback."""
        it = self._next_iter(automatic=True)
        if it is None:
            return None
        if not self.reachability.quick(self.queue_store[it][COL_PATH]):
            # Not answering quickly (perhaps on a server that is off):
            # let this track end, then check it properly (and skip it if
            # need be) rather than make the music wait.
            self._continue_after_end = True
            return None
        self._pending_uid = self.queue_store[it][COL_UID]
        return self.queue_store[it][COL_PATH]

    # =====================================================================
    # Playback controls (also used by MPRIS)
    # =====================================================================

    def play_queue_row(self, it, start_position=0, remember=True):
        """Play a queue row, once its file has been checked: a track whose
        folder cannot be reached (a server that is switched off) is
        skipped rather than left to hang."""
        store = self.queue_store
        uid, path = store[it][COL_UID], store[it][COL_PATH]
        self._play_request += 1
        request = self._play_request

        def checked(ok):
            if request != self._play_request:
                return                  # something else was chosen since
            row = self._find_uid(uid)
            if row is None:
                return                  # taken off the queue meanwhile
            if ok:
                self._start_queue_row(row, start_position, remember)
            else:
                self._skip_unreachable(row, remember)

        def waiting():
            # You have moved on, so the old track stops while we wait (and
            # cannot reach its end and ask for this one all over again).
            self._continue_after_end = False
            self.player.stop()
            self.show_message(
                f"Waiting for {os.path.basename(os.path.dirname(path))}…")
        self.reachability.check(path, checked, waiting)

    def _skip_unreachable(self, it, remember):
        """Treat a track that cannot be reached like one that cannot be
        played: say so and move on to the next."""
        store = self.queue_store
        if remember and self.shuffle and self.current_uid is not None:
            self._shuffle_history.append(self.current_uid)
        self.player.stop()
        self.current_uid = store[it][COL_UID]
        store[it][COL_PLAYED] = True
        self._pending_uid = None
        self._next_hint = None
        self._resume_position = 0
        self._mark_playing_rows()
        self._on_playback_error(None, store[it][COL_PATH],
                                "its folder cannot be reached")

    def _start_queue_row(self, it, start_position=0, remember=True):
        store = self.queue_store
        if remember and self.shuffle and self.current_uid is not None:
            self._shuffle_history.append(self.current_uid)
        self.current_uid = store[it][COL_UID]
        store[it][COL_PLAYED] = True
        self.current_track = row_to_track(store[it])
        self._pending_uid = None
        self._next_hint = None
        self._resume_position = 0
        self._continue_after_end = False
        self.player.play(store[it][COL_PATH], start_position)
        self._on_track_changed()

    def play(self):
        if self.playback_state == "paused":
            self.player.resume()
            return
        if self.playback_state == "playing":
            return
        it = self._find_uid(self.current_uid)
        if it is not None:
            self.play_queue_row(it, self._resume_position, remember=False)
            return
        it = self._next_iter(automatic=False)
        if it is not None:
            self.play_queue_row(it)
            return
        rows = self.library_list.all_rows()
        if rows:
            self.play_rows(rows, 0)

    def pause(self):
        self.player.pause()

    def play_pause(self):
        if self.playback_state == "playing":
            self.pause()
        else:
            self.play()

    def stop(self):
        self._play_request += 1         # forget a track still being checked
        self._continue_after_end = False
        if self.playback_state != "stopped":
            self._resume_position = 0
        self.player.stop()

    def next_track(self):
        it = self._next_iter(automatic=False)
        if it is not None:
            self.play_queue_row(it)
        else:
            self.stop()

    def previous_track(self):
        if self.playback_state != "stopped" and \
                self.player.position() > RESTART_THRESHOLD:
            self.seek_to(0)
            return
        store = self.queue_store
        if self.shuffle:
            while self._shuffle_history:
                it = self._find_uid(self._shuffle_history.pop())
                if it is not None:
                    self.play_queue_row(it, remember=False)
                    return
        current = self._current_index()
        if current is None:
            return
        if current > 0:
            self.play_queue_row(store[current - 1].iter, remember=False)
        elif self.repeat_mode == "all" and len(store):
            self.play_queue_row(store[len(store) - 1].iter, remember=False)
        else:
            self.seek_to(0)

    def rewind(self):
        self.skip_by(-SKIP_SECONDS)

    def fast_forward(self):
        self.skip_by(SKIP_SECONDS)

    def skip_by(self, seconds):
        """Jump forwards or backwards within the current track. Going past
        the end moves on to the next track."""
        if self.playback_state == "stopped":
            return
        position = self.player.position() + seconds
        duration = self.player.duration()
        if duration and position >= duration:
            self.next_track()
        else:
            self.seek_to(max(0.0, position))
            self.position_label.set_text(format_time(max(0.0, position)))

    def seek_to(self, seconds):
        self.player.seek(seconds)
        self.mpris.seeked(seconds)

    def get_position(self):
        if self.playback_state == "stopped":
            return 0.0
        return self.player.position()

    # ---- volume ---------------------------------------------------------

    def get_volume(self):
        return self.volume_scale.get_value()

    def set_volume(self, volume):
        self.volume_scale.set_value(max(0.0, min(1.0, volume)))

    def _on_volume_scale(self, scale):
        # Moving the slider while muted unmutes (as in the sound applet).
        if self.settings.get("muted") and not self._muting:
            self.settings.set("muted", False)
        self.player.set_volume(scale.get_value())
        self._show_volume_icon()
        self.mpris.notify("Volume")

    def toggle_mute(self):
        """Mute: the slider drops to zero, remembering where it was.
        Unmute: it goes back there."""
        if self.settings.get("muted"):
            level = self.settings.get("volume_before_mute") or 0
            self.settings.set("muted", False)
            # Muted from zero, there is nothing to go back to: use half.
            self.volume_scale.set_value(level if level > 0 else 0.5)
        else:
            self.settings.set("volume_before_mute",
                              self.volume_scale.get_value())
            self.settings.set("muted", True)
            self._muting = True
            self.volume_scale.set_value(0)
            self._muting = False
        self._show_volume_icon()

    def _show_volume_icon(self):
        volume = self.volume_scale.get_value()
        if self.settings.get("muted") or volume == 0:
            icon = "audio-volume-muted-symbolic"
        elif volume < 0.34:
            icon = "audio-volume-low-symbolic"
        elif volume < 0.67:
            icon = "audio-volume-medium-symbolic"
        else:
            icon = "audio-volume-high-symbolic"
        self.mute_button.set_image(
            Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        self.mute_button.set_tooltip_text(
            "Unmute" if self.settings.get("muted") else "Mute")

    # ---- shuffle and repeat ------------------------------------------

    def set_shuffle(self, shuffle):
        self.shuffle = bool(shuffle)
        self.settings.set("shuffle", self.shuffle)
        self._syncing = True
        self.shuffle_button.set_active(self.shuffle)
        self.shuffle_menu_item.set_active(self.shuffle)
        self._syncing = False
        if self.shuffle:
            # Start a fresh shuffle from the current track.
            for row in self.queue_store:
                row[COL_PLAYED] = row[COL_UID] == self.current_uid
        self._shuffle_history = []
        self.mpris.notify("Shuffle")

    def set_repeat(self, mode):
        self.repeat_mode = mode
        self.settings.set("repeat", mode)
        self._syncing = True
        self.repeat_menu_items[mode].set_active(True)
        self._syncing = False
        self._show_repeat_mode()
        self.mpris.notify("LoopStatus")

    def _on_repeat_button(self, _button):
        if self._syncing:
            return
        following = {"off": "all", "all": "one", "one": "off"}
        self.set_repeat(following[self.repeat_mode])

    def _on_repeat_menu_toggled(self, item, mode):
        if item.get_active() and not self._syncing:
            self.set_repeat(mode)

    def _show_repeat_mode(self):
        icon = "media-playlist-repeat-song-symbolic" \
            if self.repeat_mode == "one" else "media-playlist-repeat-symbolic"
        tooltip = {"off": "Repeat: off", "all": "Repeat: all tracks",
                   "one": "Repeat: current track"}[self.repeat_mode]
        self._syncing = True
        self.repeat_button.set_icon_name(icon)
        self.repeat_button.set_active(self.repeat_mode != "off")
        self.repeat_button.set_tooltip_text(tooltip)
        self._syncing = False

    # =====================================================================
    # Reacting to the player
    # =====================================================================

    def _on_track_started(self, _player, path):
        self._failed_in_a_row = 0
        # A gapless switch to the next track in the queue
        if self._pending_uid is not None:
            it = self._find_uid(self._pending_uid)
            self._pending_uid = None
            if it is not None and self.queue_store[it][COL_PATH] == path:
                if self.shuffle and self.current_uid is not None:
                    self._shuffle_history.append(self.current_uid)
                self.current_uid = self.queue_store[it][COL_UID]
                self.queue_store[it][COL_PLAYED] = True
                self.current_track = row_to_track(self.queue_store[it])
                self._on_track_changed()

    def _on_state_changed(self, _player, state):
        self.playback_state = state
        self._update_tray()
        playing = state == "playing"
        self.play_button.set_icon_name(
            "media-playback-pause-symbolic" if playing
            else "media-playback-start-symbolic")
        self.play_button.set_tooltip_text("Pause" if playing else "Play")
        self.seek_scale.set_sensitive(state != "stopped")
        for button in (self.rewind_button, self.stop_button,
                       self.forward_button):
            button.set_sensitive(state != "stopped")
        self._mark_playing_rows()
        self.mpris.notify("PlaybackStatus", "CanSeek")
        if state == "stopped":
            self._tick()

    def _on_playback_finished(self, _player):
        """The end of the queue was reached."""
        if self._continue_after_end:
            # Not the end: the next track was not lined up because its file
            # did not answer at once. Try it now.
            self._continue_after_end = False
            it = self._next_iter(automatic=True)
            if it is not None:
                self.play_queue_row(it)
                return
        self.current_uid = None
        self._next_hint = None
        self._resume_position = 0
        for row in self.queue_store:
            row[COL_PLAYED] = False
        self._mark_playing_rows()

    def _on_playback_error(self, _player, path, message):
        name = os.path.basename(path) if path else "the track"
        self.show_message(f"Could not play {name}: {message}")
        self._failed_in_a_row += 1
        if self._failed_in_a_row < MAX_FAILED_IN_A_ROW:
            GLib.timeout_add(300, self._skip_after_error)

    def _skip_after_error(self):
        it = self._next_iter(automatic=True)
        if it is not None:
            self.play_queue_row(it)
        return False

    def _on_track_changed(self):
        # Which lists were showing the track that was playing? Those
        # follow on to the new one; a list you have scrolled elsewhere in
        # is left where it is.
        following = [track_list for track_list in self._track_lists()
                     if track_list.row_on_screen(
                         self._playing_path_in(track_list))]
        self._show_now_playing()
        self._show_cover()
        self._lyrics_looked_up = None
        self.now_playing.set_track(self.current_track, self._cover_pixbuf)
        self._maybe_find_lyrics()
        self._mark_playing_rows()
        for track_list in following:
            track_list.reveal(self._playing_path_in(track_list))
        self.mpris.notify("Metadata", "CanSeek")
        self._notify_track()
        self._update_tray()
        self._schedule_queue_save()
        if self.mix_on:
            self._schedule_mix_top_up()

    def _notify_track(self):
        """Pop up a desktop notification for the new track, if wanted.
        Nothing is shown while Spearmint is the window you are using, as
        you can already see what is playing."""
        track = self.current_track
        if not track or not self.settings.get("notify_track_change"):
            return
        if self.is_active():
            return
        details = " — ".join(part for part in
                             (track.get("artist"), track.get("album"))
                             if part)
        self.notifier.show(track["title"] or "", details,
                           self.current_cover_file)

    # ---- showing what is playing --------------------------------------

    def _show_now_playing(self):
        track = self.current_track
        if not track:
            self.now_playing_label.set_markup(
                f"<b>{APP_NAME}</b>\n<small>Not playing</small>")
            self.set_title(APP_NAME)
            return
        title = GLib.markup_escape_text(track["title"] or "")
        details = " — ".join(
            part for part in (track.get("artist"), track.get("album"))
            if part)
        self.now_playing_label.set_markup(
            f"<b>{title}</b>\n<small>{GLib.markup_escape_text(details)}"
            f"</small>")
        self.now_playing_label.set_tooltip_text(
            f"{track['title']}\n{details}\n\nClick to show it in the list "
            f"(Ctrl+J)")
        self.set_title(f"{track['title']} – {track.get('artist') or ''}"
                       .rstrip(" –"))
        self.duration_label.set_text(format_time(track.get("duration")))

    def _show_cover(self):
        track = self.current_track
        data = tags.find_cover(track["path"]) if track else None
        pixbuf = pixbuf_from_bytes(data, COVER_POPOVER_SIZE)
        self._set_cover(pixbuf)
        self._write_cover_for_desktop(data if pixbuf else None)

    def _set_cover(self, pixbuf):
        """Show a cover in the player bar (or a music note if none)."""
        self._cover_pixbuf = pixbuf
        if hasattr(self, "now_playing"):
            self.now_playing.set_cover(pixbuf)
        if pixbuf is None:
            self.cover_thumbnail.set_from_icon_name(
                "audio-x-generic-symbolic", Gtk.IconSize.DND)
            self.cover_button.set_sensitive(False)
            self.cover_popover.popdown()
            return
        scale = THUMBNAIL_SIZE / max(pixbuf.get_width(), pixbuf.get_height())
        self.cover_thumbnail.set_from_pixbuf(pixbuf.scale_simple(
            max(1, int(pixbuf.get_width() * scale)),
            max(1, int(pixbuf.get_height() * scale)),
            GdkPixbuf.InterpType.BILINEAR))
        self.cover_large.set_from_pixbuf(pixbuf)
        self.cover_button.set_sensitive(True)

    def _show_cover_popover(self, _button):
        if self._cover_pixbuf is not None:
            self.cover_popover.popup()

    @staticmethod
    def _remove_old_cover_files():
        """Tidy up covers left behind if Spearmint did not close properly."""
        try:
            for name in os.listdir(CACHE_DIR):
                if name.startswith("now-playing-"):
                    os.remove(os.path.join(CACHE_DIR, name))
        except OSError:
            pass

    def _write_cover_for_desktop(self, data):
        """Save the cover where the Cinnamon sound applet can read it."""
        if self.current_cover_file:
            try:
                os.remove(self.current_cover_file)
            except OSError:
                pass
            self.current_cover_file = None
        if not data:
            return
        extension = ".png" if data[:4] == b"\x89PNG" else ".jpg"
        # A new name each time makes the applet notice the change.
        path = os.path.join(CACHE_DIR,
                            f"now-playing-{int(time.time() * 1000)}"
                            f"{extension}")
        try:
            with open(path, "wb") as handle:
                handle.write(data)
            self.current_cover_file = path
        except OSError:
            pass

    def _mark_playing_rows(self):
        """Put a play (or pause) symbol next to the playing track.

        The rows that have the symbol are remembered, so most of the time
        nothing needs searching - which matters with thousands of tracks.
        """
        icon = ""
        if self.playback_state == "playing":
            icon = ICON_PLAYING
        elif self.playback_state == "paused":
            icon = ICON_PAUSED
        playing_path = self.current_track["path"] \
            if self.current_track and icon else None
        queue_uid = self.current_uid if icon else None

        targets = [(self.queue_store, COL_UID, queue_uid),
                   (self.library_list.store, COL_PATH, playing_path),
                   (self.playlist_store, COL_PATH, playing_path)]
        marked = {}
        for store, column, key in targets:
            if store is None:
                continue
            previous = self._marked.get(store)
            if previous and previous[0] == key and \
                    all(ref.valid() for ref in previous[1]):
                refs = previous[1]
            else:
                if previous:
                    for ref in previous[1]:
                        if ref.valid():
                            store[ref.get_path()][COL_ICON] = ""
                refs = self._rows_matching(store, column, key)
            for ref in refs:
                row = store[ref.get_path()]
                if row[COL_ICON] != icon:
                    row[COL_ICON] = icon
            marked[store] = (key, refs)
        self._marked = marked

    def _track_lists(self):
        return [self.queue_list, self.library_list, self.playlist_list]

    def _playing_path_in(self, track_list):
        """Where the playing track is in a list (or None)."""
        store = track_list.store
        marked = self._marked.get(store) if store is not None else None
        if not marked:
            return None
        for ref in marked[1]:
            if ref.valid():
                return ref.get_path()
        return None

    def _reveal_playing_soon(self, track_list, select=False):
        """Bring the playing track into view once a page has been shown.
        GTK lays a list out again when it is shown, and that resets its
        scroll position, so wait until it is on screen and laid out, then
        scroll (and once more a moment later, in case of a late reset)."""
        tries = {"left": 30}

        def attempt():
            view = track_list.view
            if not (view.get_mapped() and view.get_visible_range()):
                tries["left"] -= 1
                return tries["left"] > 0          # try again shortly
            track_list.reveal(self._playing_path_in(track_list), select)
            GLib.timeout_add(250, lambda: (track_list.reveal(
                self._playing_path_in(track_list)), False)[1])
            return False

        GLib.timeout_add(50, attempt)

    def show_playing_track(self):
        """Scroll to the playing track and select it, in the list being
        looked at if it is there, otherwise in the play queue."""
        if not self.current_track:
            self.show_message("Nothing is playing.")
            return
        track_list = self._list_on_page()
        if track_list is None or self._playing_path_in(track_list) is None:
            self._show_sidebar_kind(SIDEBAR_QUEUE)
            track_list = self.queue_list
        self._reveal_playing_soon(track_list, select=True)

    def _rows_matching(self, store, column, key):
        if key is None:
            return []
        if store is self.queue_store:
            it = self._find_uid(key)
            return [Gtk.TreeRowReference.new(store, store.get_path(it))] \
                if it is not None else []
        refs = []
        for row in store:
            if row[COL_ICON]:
                row[COL_ICON] = ""       # a stale symbol, e.g. after a drag
            if row[column] == key:
                refs.append(Gtk.TreeRowReference.new(store, row.path))
        return refs

    # ---- the seek bar ---------------------------------------------------

    def _tick(self):
        """Runs twice a second to move the seek bar along."""
        if self._closed:
            return False
        if self.playback_state == "stopped":
            if not self._dragging_seek:
                self.seek_scale.set_range(0, 1)
                self.seek_scale.set_value(0)
                self.position_label.set_text(
                    format_time(self._resume_position))
            return True
        duration = self.player.duration() or \
            (self.current_track or {}).get("duration") or 0
        if not self._dragging_seek and self._seek_target is None:
            position = self.player.position()
            self.seek_scale.set_range(0, max(duration, 1))
            self.seek_scale.set_value(position)
            self.position_label.set_text(format_time(position))
        self.duration_label.set_text(format_time(duration))
        if time.monotonic() - self._last_position_save > 60:
            self._last_position_save = time.monotonic()
            self._save_queue()
        return True

    def _on_seek_changed(self, scale, _scroll, value):
        if self.playback_state == "stopped":
            return True
        self._seek_target = value
        self.position_label.set_text(format_time(value))
        if not self._seek_timeout:
            self._seek_timeout = GLib.timeout_add(120, self._do_seek)
        return False

    def _do_seek(self):
        self._seek_timeout = 0
        if self._seek_target is not None:
            self.seek_to(self._seek_target)
            self._seek_target = None
        return False

    def _on_seek_press(self, *_args):
        self._dragging_seek = True
        return False

    def _on_seek_release(self, *_args):
        self._dragging_seek = False
        return False

    # =====================================================================
    # Scanning the library
    # =====================================================================

    def start_scan(self):
        folders = self.settings.get("music_folders") or []
        if not folders:
            self._update_library_page()
            return False
        if self._scanner is not None:
            self._rescan_requested = True
            self._scanner.cancel()
            return False
        self._scan_started_empty = self.library.track_count() == 0
        self._last_scan_refresh = time.monotonic()
        self.scan_spinner.start()
        self.scan_label.set_text("Looking for music…")
        self._scanner = Scanner(folders, self._on_scan_progress,
                                self._on_scan_finished)
        self._scanner.start()
        return False

    def _on_scan_progress(self, done, total):
        if total:
            self.scan_label.set_text(
                f"Scanning library… {done:,} of {total:,}")
        # On the very first scan, show music as it is found.
        if self._scan_started_empty and \
                time.monotonic() - self._last_scan_refresh > 5:
            self._last_scan_refresh = time.monotonic()
            self._refresh_library()
        return False

    def _on_scan_finished(self, summary):
        self._scanner = None
        self.scan_spinner.stop()
        self.scan_label.set_text("")
        if self._rescan_requested:
            self._rescan_requested = False
            self.start_scan()
            return False
        if summary.get("error"):
            self.show_message(f"The library scan failed: {summary['error']}")
        changes = summary["added"] + summary["updated"] + summary["removed"]
        if summary.get("removed_paths"):
            self._forget_removed_tracks(summary["removed_paths"])
        if changes or self._scan_started_empty:
            self._refresh_library()
        if changes:
            parts = [f"{summary[key]:,} {label}" for key, label in
                     (("added", "added"), ("updated", "updated"),
                      ("removed", "removed")) if summary[key]]
            self.show_message("Library updated: " + ", ".join(parts) + ".")
        if summary.get("bad_names"):
            count = len(summary["bad_names"])
            print("Spearmint: file names that are not valid text: " +
                  ", ".join(ascii(p) for p in summary["bad_names"]))
            self.show_message(
                f"{count:,} file{'s' if count != 1 else ''} could not be "
                f"added because of odd characters in the file name.",
                seconds=15)
        for folder in summary.get("skipped_folders", []):
            self.show_message(
                f"No music found in {folder} – is the drive or server "
                f"connected? Its tracks are kept in the library.")
        if summary.get("added_paths") and not self._scan_started_empty:
            self._offer_new_albums(summary["added_paths"])
        return False

    def _forget_removed_tracks(self, paths):
        """Tracks have left the library (their music folder was taken off
        the list, or the files were deleted): take them off the queue too,
        apart from the one playing, and out of Random Mix's choices. The
        files themselves are never touched, and playlists keep them in case
        the folder comes back."""
        removed = set(paths)
        store = self.queue_store
        doomed = [row.iter for row in store if row[COL_PATH] in removed and
                  row[COL_UID] != self.current_uid]
        if doomed:
            with self._queue_batch():
                for it in doomed:
                    store.remove(it)
        randommix.forget_removed(self.settings, removed,
                                 self.settings.get("music_folders") or [])
        self.settings.save()

    # =====================================================================
    # Albums that arrive without tags
    # =====================================================================

    def _albums_to_offer(self, paths=None):
        ignored = set(self.settings.get("tagging_ignored_folders") or [])
        return [album for album in self.library.albums_needing_tags(paths)
                if album[0] not in ignored]

    def _offer_new_albums(self, added_paths):
        """Offer to tag new albums that are missing basic tags."""
        if not self.settings.get("offer_new_album_tagging"):
            return
        albums = self._albums_to_offer(added_paths)
        known = {album[0] for album in self._new_albums}
        self._new_albums += [a for a in albums if a[0] not in known]
        count = len(self._new_albums)
        if not count:
            return
        self.new_albums_label.set_markup(
            f"<b>{count:,} new album{'s' if count != 1 else ''} arrived "
            f"without proper tags.</b> Spearmint can look "
            f"{'them' if count != 1 else 'it'} up on MusicBrainz and fetch "
            f"the cover{'s' if count != 1 else ''}.")
        self.new_albums_bar.show()
        self._show_sidebar_kind(SIDEBAR_LIBRARY)

    def _on_new_albums_bar(self, bar, response):
        bar.hide()
        albums, self._new_albums = self._new_albums, []
        if response == 1:
            self.show_albums_needing_tags(albums)

    def show_albums_needing_tags(self, albums=None):
        """List albums with missing tags, to look them up one by one."""
        if albums is None:
            albums = self._albums_to_offer()
            self.new_albums_bar.hide()
            self._new_albums = []
        else:
            # Some may have been tagged since they were offered.
            albums = self._albums_to_offer(
                [t["path"] for _folder, tracks, _m in albums for t in tracks])
        if not albums:
            self.show_message("Every album has its basic tags.")
            return

        def recheck(tracks):
            found = self.library.albums_needing_tags(
                [t["path"] for t in tracks])
            return found[0][2] if found else []

        def look_up(tracks, parent):
            moved = self.look_up([track_to_row(t) for t in tracks],
                                 parent=parent)
            for track in tracks:        # the files may have been renamed
                track["path"] = renamer.map_path(track["path"], moved)

        def ignore(folder):
            ignored = list(self.settings.get("tagging_ignored_folders") or [])
            if folder not in ignored:
                ignored.append(folder)
                self.settings.set("tagging_ignored_folders", ignored)
                self.settings.save()

        dialog = AlbumsNeedingTagsDialog(
            self, albums, self.settings.get("music_folders") or [],
            types.SimpleNamespace(
                look_up=look_up,
                edit=lambda tracks, parent: self.edit_tags(
                    [track_to_row(t) for t in tracks], parent=parent),
                ignore=ignore, recheck=recheck))
        dialog.run()
        dialog.destroy()

    # =====================================================================
    # Backups
    # =====================================================================

    def back_up_now(self, automatic=False):
        """Back up Spearmint's settings, library, queue and playlists."""
        if getattr(self, "_backing_up", False):
            return
        self._backing_up = True
        folder = backup.folder_from(self.settings)
        prefix = backup.AUTOMATIC_PREFIX if automatic else \
            backup.MANUAL_PREFIX
        self._save_window_state()
        self._save_queue()
        values = self.settings.values()
        if not automatic:
            self.show_message("Backing up…")

        def done(path, error):
            self._backing_up = False
            if error:
                self._show_error("The backup failed", error) \
                    if not automatic else \
                    self.show_message(f"Automatic backup failed: {error}",
                                      seconds=15)
                return
            self.settings.set("backup_last", time.time())
            self.settings.save()
            if automatic:
                backup.prune(folder, int(self.settings.get("backup_keep")
                                         or 5))
            self.show_message(f"Backed up to {path}", seconds=10)

        run_in_background(
            lambda: backup.make_backup(folder, prefix, values), done)

    def _automatic_backup(self):
        if self._closed:
            return False
        if backup.is_due(self.settings):
            self.back_up_now(automatic=True)
        GLib.timeout_add_seconds(3600, self._automatic_backup)
        return False

    def restore_from_backup(self):
        """Put a backup back, then restart Spearmint."""
        chooser = Gtk.FileChooserNative.new(
            "Restore from Backup", self, Gtk.FileChooserAction.OPEN,
            "_Restore", "_Cancel")
        zips = Gtk.FileFilter()
        zips.set_name("Spearmint backups")
        zips.add_pattern("*.zip")
        chooser.add_filter(zips)
        folder = backup.folder_from(self.settings)
        if os.path.isdir(folder):
            chooser.set_current_folder(folder)
        path = chooser.get_filename() \
            if chooser.run() == Gtk.ResponseType.ACCEPT else None
        chooser.destroy()
        if not path:
            return
        try:
            created = backup.describe(path)
        except backup.BackupError as error:
            self._show_error("Cannot restore that file", str(error))
            return
        if not confirm(
                self, "Restore this backup?",
                f"The backup from {created} replaces your current settings, "
                f"library, queue and playlists. A backup of them is made "
                f"first, in case you change your mind. Your music files are "
                f"not touched. Spearmint then restarts.", "_Restore"):
            return
        try:
            self._save_window_state()
            self._save_queue()
            backup.make_backup(backup.folder_from(self.settings),
                               backup.SAFETY_PREFIX, self.settings.values())
            self.player.stop()
            if self._scanner:
                self._scanner.cancel()
            self.library.db.close()
            backup.restore(path)
        except (backup.BackupError, OSError) as error:
            self._show_error("The restore failed", str(error))
            return
        self._restored = True
        _restart_spearmint()
        self.quit_application()

    def choose_first_folder(self):
        path = choose_folder(self)
        if path:
            self.settings.set("music_folders", [path])
            self.settings.save()
            self._update_library_page()
            self.start_scan()

    def show_equaliser(self):
        if self._equaliser_window is None:
            self._equaliser_window = equaliser.EqualiserWindow(
                self, self.settings, self.player)
        self._equaliser_window.present()

    def show_preferences(self):
        dialog = PreferencesDialog(self, self.settings)
        dialog.run()
        self.settings.save()
        self._apply_tray_settings()
        self._drop_left_out_from_mix()
        if dialog.changed():
            self.settings.set("music_folders", dialog.folders)
            self.settings.save()
            self._update_library_page()
            self.start_scan()
        dialog.destroy()

    # =====================================================================
    # Status bar and messages
    # =====================================================================

    def _update_status(self):
        if self._message_timeout:
            return
        page = self.stack.get_visible_child_name()
        store = {"library": self.library_list.store,
                 "queue": self.queue_store,
                 "playlist": self.playlist_store}.get(page)
        if store is None:
            self.status_label.set_text("")
            return
        total = sum(row[COL_DURATION] for row in store)
        text = track_count_text(len(store), total)
        if page == "queue":
            text += " in the queue"
        self.status_label.set_text(text)

    def show_message(self, text, seconds=6):
        """Show a message in the status bar for a few seconds."""
        if self._message_timeout:
            GLib.source_remove(self._message_timeout)
        self.status_label.set_text(text)
        self._message_timeout = GLib.timeout_add_seconds(
            seconds, self._clear_message)

    def _clear_message(self):
        self._message_timeout = 0
        self._update_status()
        return False

    # =====================================================================
    # About
    # =====================================================================

    def show_about(self):
        from spearmint import APP_DESCRIPTION, APP_WEBSITE, BUILD
        dialog = Gtk.AboutDialog(transient_for=self, modal=True)
        dialog.set_program_name(APP_NAME)
        dialog.set_version(f"Build {BUILD}")
        dialog.set_comments(APP_DESCRIPTION)
        dialog.set_website(APP_WEBSITE)
        dialog.set_website_label("Spearmint on GitHub")
        dialog.set_license_type(Gtk.License.MIT_X11)
        dialog.set_logo_icon_name("spearmint")
        dialog.run()
        dialog.destroy()


def _restart_spearmint():
    """Start Spearmint again once this copy has closed. (Started straight
    away, the new copy would just hand over to this one and stop.)"""
    import subprocess
    import sys
    launcher = os.path.join(os.path.dirname(os.path.dirname(
        os.path.realpath(__file__))), "spearmint-player")
    subprocess.Popen(["sh", "-c", 'sleep 2; exec "$0" "$1"',
                      sys.executable, launcher],
                     start_new_session=True)
