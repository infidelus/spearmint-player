"""Reusable pieces of the user interface: the track list and cover view."""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, GObject, Gtk, Pango  # noqa: E402

from spearmint.library import UNKNOWN_ALBUM, UNKNOWN_ARTIST  # noqa: E402

# ---- the columns of every track list's data store ------------------------
(
    COL_ID, COL_ICON, COL_TRACKNO, COL_TITLE, COL_ARTIST, COL_ALBUM,
    COL_YEAR, COL_GENRE, COL_LENGTH, COL_FORMAT, COL_BITRATE, COL_PATH,
    COL_DURATION, COL_SORT_TRACK, COL_BITRATE_NUM, COL_PLAYED, COL_UID,
    COL_ALBUMARTIST,
) = range(18)

STORE_TYPES = (
    GObject.TYPE_INT64, str, str, str, str, str,
    str, str, str, str, str, str,
    float, int, int, bool, GObject.TYPE_INT64,
    str,
)

# key, heading, text column, sort column, default width, right-aligned
COLUMNS = (
    ("track", "#", COL_TRACKNO, COL_SORT_TRACK, 44, True),
    ("title", "Title", COL_TITLE, COL_TITLE, 200, False),
    ("artist", "Artist", COL_ARTIST, COL_ARTIST, 180, False),
    ("album", "Album", COL_ALBUM, COL_ALBUM, 200, False),
    ("year", "Year", COL_YEAR, COL_YEAR, 60, False),
    ("genre", "Genre", COL_GENRE, COL_GENRE, 110, False),
    ("length", "Length", COL_LENGTH, COL_DURATION, 70, True),
    ("format", "Format", COL_FORMAT, COL_FORMAT, 90, False),
    ("bitrate", "Bitrate", COL_BITRATE, COL_BITRATE_NUM, 85, True),
)

MIN_COLUMN_WIDTH = 32
ICON_PLAYING = "media-playback-start-symbolic"
ICON_PAUSED = "media-playback-pause-symbolic"
GRIP_ICON = "spearmint-drag-handle-symbolic"


# ---- formatting helpers ---------------------------------------------------

def format_time(seconds):
    """3:07, or 1:02:45 for anything over an hour."""
    seconds = int(seconds or 0)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_total(seconds):
    """A friendly total, such as '2 hours 5 minutes' or '3 days 4 hours'."""
    seconds = int(seconds or 0)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60

    def plural(number, word):
        return f"{number} {word}{'' if number == 1 else 's'}"

    if days:
        return f"{plural(days, 'day')} {plural(hours, 'hour')}"
    if hours:
        return f"{plural(hours, 'hour')} {plural(minutes, 'minute')}"
    return plural(minutes, "minute")


def track_count_text(count, seconds):
    word = "track" if count == 1 else "tracks"
    return f"{count:,} {word}, {format_total(seconds)}"


# ---- converting between track dictionaries and store rows ---------------

def track_to_row(track, uid=0):
    number = track.get("tracknumber") or 0
    disc = track.get("discnumber") or 0
    bitrate = track.get("bitrate") or 0
    return [
        track.get("id") or 0,
        "",
        str(number) if number else "",
        track.get("title") or "",
        track.get("artist") or UNKNOWN_ARTIST,
        track.get("album") or UNKNOWN_ALBUM,
        track.get("year") or "",
        track.get("genre") or "",
        format_time(track.get("duration")),
        track.get("format") or "",
        f"{bitrate // 1000} kbps" if bitrate else "",
        track["path"],
        float(track.get("duration") or 0),
        disc * 1000 + number,
        bitrate,
        False,
        uid,
        track.get("albumartist") or "",
    ]


def row_to_track(row):
    """Turn a store row back into a track dictionary."""
    return {
        "id": row[COL_ID],
        "path": row[COL_PATH],
        "title": row[COL_TITLE],
        "artist": row[COL_ARTIST],
        "albumartist": row[COL_ALBUMARTIST],
        "album": row[COL_ALBUM],
        "year": row[COL_YEAR],
        "genre": row[COL_GENRE],
        "tracknumber": row[COL_SORT_TRACK] % 1000,
        "duration": row[COL_DURATION],
        "format": row[COL_FORMAT],
    }


def new_store():
    return Gtk.ListStore(*STORE_TYPES)


ALL_COLUMNS = list(range(len(STORE_TYPES)))


def fill_store(store, rows):
    """Add many rows quickly (much faster than store.append for big
    lists, which matters with a library of thousands of tracks)."""
    insert = store.insert_with_valuesv
    for row in rows:
        insert(-1, ALL_COLUMNS, row)


def pixbuf_from_bytes(data, size=None):
    """Load an image from bytes, or return None if it cannot be read."""
    if not data:
        return None
    loader = GdkPixbuf.PixbufLoader()
    try:
        if size:
            loader.connect("size-prepared", _keep_within, size)
        loader.write(data)
        loader.close()
        return loader.get_pixbuf()
    except GLib.Error:
        try:
            loader.close()
        except GLib.Error:
            pass
        return None


def _keep_within(loader, width, height, size):
    scale = min(size / max(width, 1), size / max(height, 1), 1.0)
    loader.set_size(max(1, int(width * scale)), max(1, int(height * scale)))


# How near the top or bottom of a list a drag starts it scrolling
DRAG_SCROLL_EDGE = 30


# ---- the track list -------------------------------------------------------

class TrackList(Gtk.ScrolledWindow):
    """A scrolling list of tracks with Spearmint's standard columns.

    In 'library' mode the columns can be clicked to sort. In 'queue' and
    'playlist' mode rows can instead be dragged to change their order,
    one at a time or several selected together.

    Signals:
        track-activated(index)  a row was double-clicked or Enter pressed
        menu-requested(event)   the user right-clicked
        delete-pressed()        the Delete key was pressed
    """

    __gsignals__ = {
        "track-activated": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        "menu-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "delete-pressed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    # Every track list, so a column hidden in one is hidden in all.
    instances = []

    def __init__(self, settings, mode="library"):
        super().__init__()
        self.settings = settings
        self.mode = mode
        self._sort = None
        self.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.set_shadow_type(Gtk.ShadowType.NONE)

        self.view = Gtk.TreeView()
        self.view.set_fixed_height_mode(True)   # much faster for big lists
        self.view.set_enable_search(False)
        # Drag-to-select is handy in the library, but in the queue and
        # playlists it would stop rows being dragged to a new position.
        self.view.set_rubber_banding(mode == "library")
        self.view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        self.view.connect("row-activated", self._on_row_activated)
        self.view.connect("button-press-event", self._on_button_press)
        self.view.connect("key-press-event", self._on_key_press)
        self._grip_column = None
        if mode != "library":
            self._set_up_dragging()
            self._add_grip_column()
            self.view.connect("motion-notify-event", self._on_motion)
            self.view.connect("leave-notify-event", self._on_leave)
        self.add(self.view)

        self.columns = {}
        widths = settings.get("column_widths") or {}
        hidden = set(settings.get("hidden_columns") or [])

        icon_renderer = Gtk.CellRendererPixbuf()
        icon_column = Gtk.TreeViewColumn("", icon_renderer, icon_name=COL_ICON)
        icon_column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        icon_column.set_fixed_width(28)
        self.view.append_column(icon_column)

        for key, heading, text_col, sort_col, width, right in COLUMNS:
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            if right:
                renderer.set_property("xalign", 1.0)
            column = Gtk.TreeViewColumn(heading, renderer, text=text_col)
            column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
            column.set_fixed_width(int(widths.get(key, width)))
            column.set_resizable(True)
            column.set_expand(key == "title")
            if right:
                column.set_alignment(1.0)
            if mode == "library":
                column.set_sort_column_id(sort_col)
            column.set_visible(key not in hidden)
            # Right-clicking a heading offers to show or hide columns.
            column.set_clickable(True)
            label = Gtk.Label(label=heading)
            label.show()
            column.set_widget(label)
            self.view.append_column(column)
            column.get_button().connect(
                "button-press-event", self._on_header_press)
            self.columns[key] = column
            # Never so narrow that the divider cannot be grabbed again.
            column.set_min_width(MIN_COLUMN_WIDTH)

        # An empty column at the end takes up any spare width. Without it
        # GTK gives that width to the last real column (Format), which
        # quietly grows whenever another column is made narrower.
        filler = Gtk.TreeViewColumn("", Gtk.CellRendererText())
        filler.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        filler.set_fixed_width(FILLER_WIDTH)
        self.view.append_column(filler)
        keep_columns_in_view(self.view, self)

        TrackList.instances.append(self)
        self.connect("destroy", lambda *_: TrackList.instances.remove(self))

    # ---- the drag handle ----------------------------------------------

    def _add_grip_column(self):
        """A column of drag handles, so it is obvious rows can be moved."""
        renderer = Gtk.CellRendererPixbuf()
        renderer.set_property("icon-name", GRIP_ICON)
        renderer.set_property("sensitive", False)     # drawn faintly
        column = Gtk.TreeViewColumn("", renderer)
        column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        column.set_fixed_width(26)
        self.view.append_column(column)
        self._grip_column = column
        self._cursor_name = None

    def _set_cursor(self, name):
        if name == self._cursor_name:
            return
        self._cursor_name = name
        window = self.view.get_bin_window()
        if window is None:
            return
        cursor = Gdk.Cursor.new_from_name(window.get_display(), name) \
            if name else None
        window.set_cursor(cursor)

    def _on_motion(self, view, event):
        """Show the 'grab' hand when the pointer is over a drag handle."""
        hit = view.get_path_at_pos(int(event.x), int(event.y))
        over_grip = hit is not None and hit[1] is self._grip_column
        self._set_cursor("grab" if over_grip else None)
        return False

    def _on_leave(self, _view, _event):
        self._set_cursor(None)
        return False

    # ---- dragging rows to a new position --------------------------------
    # GTK can do this by itself (set_reorderable), but only one row at a
    # time, so it is done here instead.

    def _set_up_dragging(self):
        view = self.view
        targets = [Gtk.TargetEntry.new("application/x-spearmint-rows",
                                       Gtk.TargetFlags.SAME_WIDGET, 0)]
        view.enable_model_drag_source(Gdk.ModifierType.BUTTON1_MASK, targets,
                                      Gdk.DragAction.MOVE)
        view.drag_dest_set(0, targets, Gdk.DragAction.MOVE)
        self._pressed_row = None        # a selected row that was pressed
        self._dragged = []              # references to the rows on the move
        self._drag_y = 0
        self._scroll_timeout = 0
        view.connect("button-release-event", self._on_button_release)
        view.connect_after("drag-begin", self._on_drag_begin)
        view.connect("drag-motion", self._on_drag_motion)
        view.connect("drag-leave", lambda *_: self._stop_drag_scroll())
        view.connect("drag-drop", self._on_drag_drop)
        view.connect("drag-end", self._on_drag_end)
        view.connect("destroy", lambda *_: self._stop_drag_scroll())

    def _hold_selection(self, view, event):
        """Pressing the mouse on one of several selected rows may be the
        start of a drag, so keep them all selected until it is clear."""
        self._release_selection()
        hit = view.get_path_at_pos(int(event.x), int(event.y))
        selection = view.get_selection()
        modifiers = event.state & Gtk.accelerator_get_default_mod_mask()
        if event.window == view.get_bin_window() and hit and \
                not modifiers and selection.count_selected_rows() > 1 and \
                selection.path_is_selected(hit[0]):
            self._pressed_row = hit[0]
            selection.set_select_function(lambda *_: False)

    def _release_selection(self):
        """Let the selection change again. Returns the row pressed."""
        pressed, self._pressed_row = self._pressed_row, None
        if pressed is not None:
            self.view.get_selection().set_select_function(lambda *_: True)
        return pressed

    def _on_button_release(self, view, event):
        if event.button == 1:
            pressed = self._release_selection()
            if pressed is not None:
                # Only a click after all: select just that row, as usual.
                selection = view.get_selection()
                selection.unselect_all()
                selection.select_path(pressed)
        return False

    def _on_drag_begin(self, _view, context):
        self._release_selection()
        paths = self.selected_paths()
        self._dragged = [Gtk.TreeRowReference.new(self.store, path)
                         for path in paths]
        if len(paths) > 1:
            label = Gtk.Label(label=f"{len(paths):,} tracks")
            for side in ("start", "end", "top", "bottom"):
                getattr(label, f"set_margin_{side}")(8)
            frame = Gtk.Frame()
            frame.get_style_context().add_class("background")
            frame.add(label)
            frame.show_all()
            Gtk.drag_set_icon_widget(context, frame, -12, -12)

    def _drop_position(self, x, y):
        """Where rows dropped here would go, as (row, before or after)."""
        spot = self.view.get_dest_row_at_pos(x, y)
        if spot is None:                # the empty space under the rows
            return Gtk.TreePath(len(self.store) - 1), \
                Gtk.TreeViewDropPosition.AFTER
        path, position = spot
        if position in (Gtk.TreeViewDropPosition.AFTER,
                        Gtk.TreeViewDropPosition.INTO_OR_AFTER):
            return path, Gtk.TreeViewDropPosition.AFTER
        return path, Gtk.TreeViewDropPosition.BEFORE

    def _on_drag_motion(self, view, context, x, y, when):
        if not self._dragged or not len(self.store):
            Gdk.drag_status(context, 0, when)
            return True
        self._drag_y = y
        view.set_drag_dest_row(*self._drop_position(x, y))
        Gdk.drag_status(context, Gdk.DragAction.MOVE, when)
        if not self._scroll_timeout and self._drag_scroll_step():
            self._scroll_timeout = GLib.timeout_add(40, self._drag_scroll)
        return True

    def _drag_scroll_step(self):
        """How far to scroll while dragging near the top or bottom edge:
        the nearer the edge, the faster."""
        _x, top = self.view.convert_bin_window_to_widget_coords(0, 0)
        above = top + DRAG_SCROLL_EDGE - self._drag_y
        below = self._drag_y - (self.view.get_allocated_height() -
                                DRAG_SCROLL_EDGE)
        if above > 0:
            return -min(above, DRAG_SCROLL_EDGE)
        return min(max(below, 0), DRAG_SCROLL_EDGE)

    def _drag_scroll(self):
        step = self._drag_scroll_step()
        if not step or not len(self.store):
            self._scroll_timeout = 0
            return False
        adjustment = self.get_vadjustment()
        adjustment.set_value(adjustment.get_value() + step)
        self.view.set_drag_dest_row(*self._drop_position(1, self._drag_y))
        return True

    def _stop_drag_scroll(self):
        if self._scroll_timeout:
            GLib.source_remove(self._scroll_timeout)
            self._scroll_timeout = 0

    def _on_drag_drop(self, view, context, x, y, when):
        self._stop_drag_scroll()
        moving = [ref.get_path().get_indices()[0] for ref in self._dragged
                  if ref.valid() and ref.get_model() is self.store]
        self._dragged = []
        if moving:
            path, position = self._drop_position(x, y)
            before = path.get_indices()[0] + \
                (position == Gtk.TreeViewDropPosition.AFTER)
            self.move_rows(moving, before)
        view.set_drag_dest_row(None, Gtk.TreeViewDropPosition.BEFORE)
        Gtk.drag_finish(context, bool(moving), False, when)
        return True

    def _on_drag_end(self, _view, _context):
        self._stop_drag_scroll()
        self._dragged = []

    def move_rows(self, indices, before):
        """Move rows, keeping them in their present order, so they come
        just before the row now at 'before' (or at the end)."""
        moving = sorted(set(indices))
        chosen = set(moving)
        rest = [i for i in range(len(self.store)) if i not in chosen]
        place = sum(1 for i in rest if i < before)
        order = rest[:place] + moving + rest[place:]
        if order != list(range(len(order))):
            self.store.reorder(order)

    # ---- store handling -----------------------------------------------

    @property
    def store(self):
        return self.view.get_model()

    def set_store(self, store):
        """Show a new store, keeping the user's chosen sort order."""
        if self.mode == "library" and self._sort is not None:
            store.set_sort_column_id(*self._sort)
        if self.mode == "library":
            store.connect("sort-column-changed", self._remember_sort)
        self.view.set_model(store)

    def _remember_sort(self, store):
        column, order = store.get_sort_column_id()
        if column is not None:
            self._sort = (column, order)

    def selected_paths(self):
        model, paths = self.view.get_selection().get_selected_rows()
        return paths

    def selected_rows(self):
        """Copies of the selected rows, in display order."""
        store = self.store
        return [list(store[path]) for path in self.selected_paths()]

    def all_rows(self):
        return [list(row) for row in self.store] if self.store else []

    def remove_selected(self):
        """Remove the selected rows from the store; returns their indices."""
        store = self.store
        paths = self.selected_paths()
        indices = [path.get_indices()[0] for path in paths]
        for path in reversed(paths):
            store.remove(store.get_iter(path))
        return indices

    # ---- events -------------------------------------------------------

    def _on_row_activated(self, view, path, column):
        self.emit("track-activated", path.get_indices()[0])

    def _on_button_press(self, view, event):
        if event.type == Gdk.EventType.BUTTON_PRESS and event.button == 3:
            hit = view.get_path_at_pos(int(event.x), int(event.y))
            selection = view.get_selection()
            if hit and not selection.path_is_selected(hit[0]):
                selection.unselect_all()
                selection.select_path(hit[0])
            if hit:
                self.emit("menu-requested", event)
            return True
        if self.mode != "library" and event.button == 1 and \
                event.type == Gdk.EventType.BUTTON_PRESS:
            self._hold_selection(view, event)
        return False

    def _on_key_press(self, view, event):
        if event.keyval == Gdk.KEY_Delete:
            self.emit("delete-pressed")
            return True
        if event.keyval == Gdk.KEY_Menu:
            self.emit("menu-requested", event)
            return True
        return False

    def _on_header_press(self, button, event):
        if event.button != 3:
            return False
        menu = Gtk.Menu()
        for key, heading, *_rest in COLUMNS:
            item = Gtk.CheckMenuItem(label=heading if key != "track"
                                     else "Track Number")
            item.set_active(self.columns[key].get_visible())
            item.connect("toggled", self._on_column_toggled, key)
            menu.append(item)
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    def _on_column_toggled(self, item, key):
        hidden = set(self.settings.get("hidden_columns") or [])
        if item.get_active():
            hidden.discard(key)
        else:
            hidden.add(key)
        self.settings.set("hidden_columns", sorted(hidden))
        for track_list in TrackList.instances:
            track_list.columns[key].set_visible(key not in hidden)

    def row_on_screen(self, path):
        """True if a row is in the part of the list that can be seen."""
        if path is None or self.store is None:
            return False
        # GTK gives (first row, last row) on screen, or nothing for an
        # empty list.
        visible = self.view.get_visible_range()
        if not visible or visible[-1] is None or \
                not isinstance(visible[-1], Gtk.TreePath):
            return False
        start, end = visible[-2], visible[-1]
        index = path.get_indices()[0]
        return start.get_indices()[0] <= index <= end.get_indices()[0]

    def reveal(self, path, select=False):
        """Scroll so a row can be seen (a third of the way down, so the
        tracks after it show too), unless it already can."""
        if path is None:
            return
        if not self.row_on_screen(path):
            self._scroll_to(path)
        if select:
            selection = self.view.get_selection()
            selection.unselect_all()
            selection.select_path(path)
            self.view.set_cursor(path, None, False)

    def _scroll_to(self, path, fraction=0.3):
        """Scroll so a row sits 'fraction' of the way down the list. (Done
        by hand: GTK's own scroll_to_cell does nothing for these lists.)"""
        area = self.view.get_background_area(path, None)
        _x, top = self.view.convert_bin_window_to_tree_coords(0, area.y)
        adjustment = self.get_vadjustment()
        page = adjustment.get_page_size()
        target = top - page * fraction
        adjustment.set_value(max(adjustment.get_lower(), min(
            target, adjustment.get_upper() - page)))

    def reset_columns(self):
        """Every column back to its first width and visibility."""
        from spearmint.config import DEFAULTS
        hidden = set(DEFAULTS["hidden_columns"])
        for key, _heading, _text, _sort, width, _right in COLUMNS:
            column = self.columns[key]
            column.set_visible(key not in hidden)
            column.set_fixed_width(width)

    def column_widths(self):
        """The widths to remember. For the column that fills the space
        (Title) that is the width it was given, not however far it happens
        to be stretched, or it could never shrink back next time."""
        widths = {}
        for key, column in self.columns.items():
            if not column.get_visible() or column.get_width() <= 0:
                continue
            widths[key] = column.get_fixed_width() if column.get_expand() \
                else column.get_width()
        return widths


# ---- keeping columns within the visible area -----------------------------

FILLER_WIDTH = 12


def keep_columns_in_view(view, scroller):
    """Stop columns being dragged wider than the space they have, so none
    can be pushed off the edge or behind a neighbouring list.

    While a divider is being dragged, GTK freezes every other column at
    its current width, so the dragged column can only grow off the edge.
    Once the drag has finished (no width changes for a moment), the column
    that was dragged is trimmed to the space actually free, and the other
    columns are released again: the one that fills the space goes back to
    filling it. Columns that were not dragged are never changed, and
    nothing happens when the window itself is resized (if it is made
    narrower than the columns, the scroll bar appears as it should)."""
    columns = view.get_columns()
    expands = {column: column.get_expand() for column in columns}
    base = {column: column.get_fixed_width() for column in columns
            if column.get_expand()}
    seen = {column: column.get_fixed_width() for column in columns}
    pending = {"id": 0}

    def settle():
        pending["id"] = 0
        available = view.get_visible_rect().width
        visible = [c for c in columns if c.get_visible()]
        filler = visible[-1] if visible and not visible[-1].get_title() \
            else None
        dragged = [c for c in visible if c is not filler and
                   c.get_fixed_width() != seen.get(c)]
        if dragged and available > 1:
            for column in dragged:
                others = 0
                for other in visible:
                    if other is column or other is filler:
                        continue
                    others += base.get(other, 0) if expands[other] \
                        else other.get_width()
                fit = available - others - FILLER_WIDTH
                width = max(column.get_min_width(),
                            min(column.get_fixed_width(), fit))
                if expands[column]:
                    base[column] = width
                column.set_fixed_width(width)
            # The column that fills the space was frozen at its width as it
            # was when the drag began; release it so it fills what is left.
            for other in visible:
                if other not in dragged and expands[other]:
                    _release(view, other)
                    other.set_fixed_width(base[other])
            if filler:
                filler.set_fixed_width(FILLER_WIDTH)
        for column in columns:
            seen[column] = column.get_fixed_width()
        return False

    def fit(*_args):
        """If the columns are wider than the space (a narrow window, or the
        queue's extra drag-handle column), let the column that fills the
        space give up width first, down to 120 pixels, rather than cut off
        the columns at the right."""
        available = view.get_visible_rect().width
        visible = [c for c in columns if c.get_visible()]
        if available <= 1 or not visible:
            return False
        filler = visible[-1] if not visible[-1].get_title() else None
        needed = sum(c.get_width() for c in visible if c is not filler) + \
            (FILLER_WIDTH if filler else 0)
        over = needed - available
        for column in visible:
            if over <= 0:
                break
            if expands.get(column) and column in base:
                spare = column.get_fixed_width() - 120
                if spare > 0:
                    cut = min(spare, over)
                    column.set_fixed_width(column.get_fixed_width() - cut)
                    seen[column] = base[column] = column.get_fixed_width()
                    over -= cut
        return False

    scroller.connect("size-allocate",
                     lambda *_: GLib.timeout_add(50, fit) and None)

    def changed(*_args):
        # Wait until the drag has finished before tidying up.
        if pending["id"]:
            GLib.source_remove(pending["id"])
        pending["id"] = GLib.timeout_add(250, settle)

    for column in columns:
        column.connect("notify::width", changed)


def _release(view, column):
    """Undo GTK's freezing of a column's width after a drag. Taking the
    column out and putting it straight back is the only way GTK 3 offers."""
    index = view.get_columns().index(column)
    view.remove_column(column)
    view.insert_column(column, index)
