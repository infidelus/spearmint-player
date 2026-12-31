"""Dialogue boxes: preferences, naming a playlist and confirmations."""

import os

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402


def ask_text(parent, title, prompt, default="", ok_label="_OK"):
    """Ask for a line of text. Returns the text, or None if cancelled."""
    dialog = Gtk.Dialog(title=title, transient_for=parent, modal=True)
    dialog.add_buttons("_Cancel", Gtk.ResponseType.CANCEL,
                       ok_label, Gtk.ResponseType.OK)
    dialog.set_default_response(Gtk.ResponseType.OK)
    box = dialog.get_content_area()
    box.set_spacing(6)
    box.set_border_width(12)
    label = Gtk.Label(label=prompt, xalign=0)
    entry = Gtk.Entry(text=default, activates_default=True)
    entry.set_width_chars(32)
    box.pack_start(label, False, False, 0)
    box.pack_start(entry, False, False, 0)
    dialog.show_all()
    response = dialog.run()
    text = entry.get_text().strip()
    dialog.destroy()
    if response == Gtk.ResponseType.OK and text:
        return text
    return None


def confirm(parent, message, detail, action_label):
    dialog = Gtk.MessageDialog(
        transient_for=parent, modal=True,
        message_type=Gtk.MessageType.QUESTION,
        buttons=Gtk.ButtonsType.NONE, text=message,
    )
    dialog.format_secondary_text(detail)
    dialog.add_buttons("_Cancel", Gtk.ResponseType.CANCEL,
                       action_label, Gtk.ResponseType.OK)
    response = dialog.run()
    dialog.destroy()
    return response == Gtk.ResponseType.OK


def choose_folder(parent, title="Choose Music Folder"):
    """Show the standard folder chooser. Returns a path or None."""
    chooser = Gtk.FileChooserNative.new(
        title, parent, Gtk.FileChooserAction.SELECT_FOLDER, "_Add", "_Cancel")
    music = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_MUSIC)
    if music and os.path.isdir(music):
        chooser.set_current_folder(music)
    response = chooser.run()
    path = chooser.get_filename() if response == Gtk.ResponseType.ACCEPT \
        else None
    chooser.destroy()
    return path


class PreferencesDialog(Gtk.Dialog):
    """Lets you choose which folders make up the library."""

    def __init__(self, parent, settings):
        super().__init__(title="Preferences", transient_for=parent,
                         modal=True)
        self.settings = settings
        self.folders = list(settings.get("music_folders") or [])
        self.set_default_size(820, 560)
        self.add_button("_Close", Gtk.ResponseType.CLOSE)

        notebook = Gtk.Notebook()
        notebook.set_border_width(6)
        self.get_content_area().pack_start(notebook, True, True, 0)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        page.set_border_width(12)
        notebook.append_page(page, Gtk.Label(label="Library"))

        heading = Gtk.Label(xalign=0)
        heading.set_markup("<b>Music folders</b>")
        page.pack_start(heading, False, False, 0)
        explanation = Gtk.Label(
            label="Spearmint keeps track of all the music in these folders "
                  "and their subfolders.",
            xalign=0, wrap=True)
        page.pack_start(explanation, False, False, 0)

        self.store = Gtk.ListStore(str)
        self.view = Gtk.TreeView(model=self.store, headers_visible=False)
        self.view.append_column(Gtk.TreeViewColumn(
            "Folder", Gtk.CellRendererText(), text=0))
        scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        scroller.add(self.view)
        page.pack_start(scroller, True, True, 0)

        buttons = Gtk.Box(spacing=6)
        add_button = Gtk.Button.new_with_mnemonic("_Add Folder…")
        add_button.connect("clicked", self._on_add)
        self.remove_button = Gtk.Button.new_with_mnemonic("_Remove")
        self.remove_button.connect("clicked", self._on_remove)
        buttons.pack_start(add_button, False, False, 0)
        buttons.pack_start(self.remove_button, False, False, 0)
        page.pack_start(buttons, False, False, 0)

        # Playback page
        playback = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        playback.set_border_width(12)
        notebook.append_page(playback, Gtk.Label(label="Playback"))
        heading = Gtk.Label(xalign=0)
        heading.set_markup("<b>Notifications</b>")
        playback.pack_start(heading, False, False, 0)
        self.notify_check = Gtk.CheckButton.new_with_mnemonic(
            "Show a _notification when a new track starts while "
            "Spearmint is in the background")
        self.notify_check.set_active(
            bool(settings.get("notify_track_change")))
        self.notify_check.connect(
            "toggled", lambda button: settings.set(
                "notify_track_change", button.get_active()))
        playback.pack_start(self.notify_check, False, False, 0)

        heading = Gtk.Label(xalign=0)
        heading.set_markup("<b>System tray</b>")
        heading.set_margin_top(12)
        playback.pack_start(heading, False, False, 0)
        tray_check = self._check(
            "Show an icon in the system _tray (click it to show or hide "
            "Spearmint, middle-click to play or pause, scroll for volume)",
            "show_tray_icon")
        minimise_check = self._check(
            "_Minimising hides the window in the tray", "minimise_to_tray")
        close_check = self._check(
            "_Closing the window keeps Spearmint playing in the tray (quit "
            "from the tray's menu or with Ctrl+Q)", "close_to_tray")
        for check in (minimise_check, close_check):
            check.set_margin_start(24)
        for check in (tray_check, minimise_check, close_check):
            playback.pack_start(check, False, False, 0)

        def follow(button):
            for check in (minimise_check, close_check):
                check.set_sensitive(button.get_active())
        tray_check.connect("toggled", follow)
        follow(tray_check)
        playback.pack_start(self._check(
            "_Start minimised (in the tray if minimising hides the window "
            "there, otherwise on the panel)", "start_minimised"),
            False, False, 0)

        # Tags & Covers page
        covers = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        covers.set_border_width(12)
        covers_scroller = Gtk.ScrolledWindow()
        covers_scroller.set_policy(Gtk.PolicyType.NEVER,
                                   Gtk.PolicyType.AUTOMATIC)
        covers_scroller.add(covers)
        notebook.append_page(covers_scroller,
                             Gtk.Label(label="Tags & Covers"))
        heading = Gtk.Label(xalign=0)
        heading.set_markup("<b>Cover art</b>")
        covers.pack_start(heading, False, False, 0)
        covers.pack_start(self._check(
            "_Embed covers in the music files", "cover_embed"),
            False, False, 0)
        folder_row = Gtk.Box(spacing=6)
        folder_row.pack_start(self._check(
            "Also save the cover in the album _folder as", "cover_save_folder"),
            False, False, 0)
        name_entry = Gtk.Entry(text=settings.get("cover_folder_name") or
                               "folder")
        name_entry.set_width_chars(12)
        name_entry.connect("changed", lambda entry: settings.set(
            "cover_folder_name", entry.get_text().strip() or "folder"))
        folder_row.pack_start(name_entry, False, False, 0)
        folder_row.pack_start(Gtk.Label(label=".jpg"), False, False, 0)
        covers.pack_start(folder_row, False, False, 0)
        size_row = Gtk.Box(spacing=6)
        size_row.pack_start(Gtk.Label.new_with_mnemonic(
            "Size of covers from the Cover Art Archive:"), False, False, 0)
        size_combo = Gtk.ComboBoxText()
        for size, label in (("500", "500 × 500 (smaller files)"),
                            ("1200", "1200 × 1200 (sharper)")):
            size_combo.append(size, label)
        size_combo.set_active_id(str(settings.get("cover_size") or 1200))
        size_combo.connect("changed", lambda combo: settings.set(
            "cover_size", int(combo.get_active_id())))
        size_row.pack_start(size_combo, False, False, 0)
        covers.pack_start(size_row, False, False, 0)

        heading = Gtk.Label(xalign=0)
        heading.set_markup("<b>MusicBrainz</b>")
        heading.set_margin_top(12)
        covers.pack_start(heading, False, False, 0)
        covers.pack_start(self._check(
            "Use the _original release date (e.g. 1969 rather than the "
            "date of a reissue)", "mb_original_year"), False, False, 0)
        covers.pack_start(self._check(
            "Put the full date in Year (1969-09-26), not just the year",
            "mb_full_date"), False, False, 0)
        covers.pack_start(self._check(
            "Add the release's _comment to the album name, e.g. "
            "“Abbey Road (2019 mix)”", "mb_album_disambiguation"),
            False, False, 0)
        covers.pack_start(self._check(
            "Only fill in fields that are _empty", "mb_only_empty"),
            False, False, 0)
        covers.pack_start(self._check(
            "Use _plain apostrophes and quotes (' and \" rather than ’ and "
            "“ ”), for lyrics too", "mb_plain_punctuation"), False, False, 0)
        covers.pack_start(self._mb_fields(), True, True, 0)

        covers.pack_start(self._check(
            "_Offer to tag new albums that arrive without proper tags",
            "offer_new_album_tagging"), False, False, 0)

        heading = Gtk.Label(xalign=0)
        heading.set_markup("<b>Lyrics</b>")
        heading.set_margin_top(12)
        covers.pack_start(heading, False, False, 0)
        for label, key in (
                ("Look for lyrics _online when Now Playing shows a track "
                 "without any (they are only saved if you choose)",
                 "lyrics_auto_find"),
                ("Keep the _time stamps when saving synced lyrics in the "
                 "file, so Spearmint can follow them (players that do not "
                 "support synced lyrics show them as text)",
                 "lyrics_embed_synced"),
                ("Also save synced lyrics as a ._lrc file next to the track",
                 "lyrics_save_lrc"),
                ("When finding lyrics for several tracks, _skip tracks "
                 "that already have them", "lyrics_only_missing")):
            covers.pack_start(self._check(label, key), False, False, 0)

        if getattr(parent, "library", None) is not None:
            mix_scroller = Gtk.ScrolledWindow()
            mix_scroller.set_policy(Gtk.PolicyType.NEVER,
                                    Gtk.PolicyType.AUTOMATIC)
            mix_scroller.add(self._mix_page(parent))
            notebook.append_page(mix_scroller, Gtk.Label(label="Random Mix"))
        notebook.append_page(self._backup_page(parent),
                             Gtk.Label(label="Backup"))

        self.view.get_selection().connect(
            "changed", lambda *_: self._update_buttons())
        self._fill()
        self.show_all()

    def _fill(self):
        self.store.clear()
        for folder in self.folders:
            self.store.append([folder])
        self._update_buttons()

    def _update_buttons(self):
        _model, it = self.view.get_selection().get_selected()
        self.remove_button.set_sensitive(it is not None)

    def _on_add(self, _button):
        path = choose_folder(self)
        if path and path not in self.folders:
            self.folders.append(path)
            self._fill()

    def _on_remove(self, _button):
        model, it = self.view.get_selection().get_selected()
        if it is not None:
            self.folders.remove(model[it][0])
            self._fill()

    def _backup_page(self, window):
        """Where backups go, and automatic backups."""
        import time as clock
        from spearmint import backup
        settings = self.settings
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        page.set_border_width(12)
        heading = Gtk.Label(xalign=0)
        heading.set_markup("<b>Backups</b>")
        page.pack_start(heading, False, False, 0)
        about = Gtk.Label(
            label="A backup holds Spearmint's settings (including the "
                  "equaliser), the library database, the play queue and "
                  "your playlists, in one .zip file. Your music files are "
                  "not included.", xalign=0, wrap=True)
        about.get_style_context().add_class("dim-label")
        page.pack_start(about, False, False, 0)

        row = Gtk.Box(spacing=6)
        row.pack_start(Gtk.Label(label="Save backups in:"), False, False, 0)
        folder = backup.folder_from(settings)
        os.makedirs(folder, exist_ok=True)
        chooser = Gtk.FileChooserButton.new(
            "Choose a Folder for Backups", Gtk.FileChooserAction.SELECT_FOLDER)
        chooser.set_filename(folder)
        chooser.set_hexpand(True)
        chooser.connect("file-set", lambda button: settings.set(
            "backup_folder", button.get_filename() or ""))
        row.pack_start(chooser, True, True, 0)
        page.pack_start(row, False, False, 0)

        automatic = self._check("Make _automatic backups", "backup_automatic")
        automatic.set_margin_top(6)
        page.pack_start(automatic, False, False, 0)
        options = Gtk.Box(spacing=6)
        options.set_margin_start(24)
        frequency = Gtk.ComboBoxText()
        for key, label in (("daily", "every day"), ("weekly", "every week"),
                           ("monthly", "every month")):
            frequency.append(key, label)
        frequency.set_active_id(settings.get("backup_frequency") or "weekly")
        frequency.connect("changed", lambda combo: settings.set(
            "backup_frequency", combo.get_active_id()))
        keep = Gtk.SpinButton.new_with_range(1, 50, 1)
        keep.set_value(int(settings.get("backup_keep") or 5))
        keep.connect("value-changed", lambda spin: settings.set(
            "backup_keep", spin.get_value_as_int()))
        for widget in (frequency, Gtk.Label(label=", keeping the last"),
                       keep, Gtk.Label(label="automatic backups")):
            options.pack_start(widget, False, False, 0)
        page.pack_start(options, False, False, 0)
        automatic.connect("toggled", lambda button: options.set_sensitive(
            button.get_active()))
        options.set_sensitive(automatic.get_active())
        note = Gtk.Label(
            label="Backups you make yourself are never deleted.",
            xalign=0)
        note.set_margin_start(24)
        note.get_style_context().add_class("dim-label")
        page.pack_start(note, False, False, 0)

        last = float(settings.get("backup_last") or 0)
        status = Gtk.Label(xalign=0)
        status.set_margin_top(12)
        status.set_text("Last backup: " + (clock.strftime(
            "%-d %B %Y at %H:%M", clock.localtime(last)) if last else
            "none yet"))
        page.pack_start(status, False, False, 0)
        buttons = Gtk.Box(spacing=6)
        for label, action in (("_Back Up Now", "back_up_now"),
                              ("_Restore from Backup…",
                               "restore_from_backup")):
            button = Gtk.Button.new_with_mnemonic(label)
            button.connect("clicked", lambda _b, a=action: (
                self.response(Gtk.ResponseType.CLOSE),
                GLib.idle_add(lambda: (getattr(window, a)(), False)[1])))
            buttons.pack_start(button, False, False, 0)
        page.pack_start(buttons, False, False, 0)
        return page

    def _mix_page(self, window):
        """What Random Mix leaves out: Christmas music, and artists,
        albums, tracks and folders you choose."""
        from spearmint import randommix
        settings = self.settings
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        page.set_border_width(12)
        about = Gtk.Label(
            label="Playback → Random Mix (Ctrl+R) fills the queue with random "
                  "tracks from your library, and keeps adding more as you go.",
            xalign=0, wrap=True)
        about.get_style_context().add_class("dim-label")
        page.pack_start(about, False, False, 0)

        heading = Gtk.Label(xalign=0)
        heading.set_markup("<b>Christmas music</b>")
        heading.set_margin_top(6)
        page.pack_start(heading, False, False, 0)
        skip = self._check("Leave out _Christmas music", "mix_skip_christmas")
        december = self._check("…but play it in _December",
                               "mix_christmas_december")
        december.set_margin_start(24)
        page.pack_start(skip, False, False, 0)
        page.pack_start(december, False, False, 0)
        build_up = self._check(
            "Christmas _build-up: a Christmas song now and then from 1 "
            "December, slowly more often, mostly Christmas music on "
            "Christmas Day, then less and less until New Year's Day",
            "mix_christmas_build_up")
        page.pack_start(build_up, False, False, 0)
        peak_row = Gtk.Box(spacing=6)
        peak_row.set_margin_start(24)
        peak_row.pack_start(Gtk.Label(label="On Christmas Day, up to"),
                            False, False, 0)
        peak = Gtk.SpinButton.new_with_range(10, 100, 5)
        peak.set_value(int(settings.get("mix_christmas_peak") or
                           randommix.DEFAULT_PEAK_PERCENT))
        peak.connect("value-changed", lambda spin: (settings.set(
            "mix_christmas_peak", spin.get_value_as_int()), show_today()))
        peak_row.pack_start(peak, False, False, 0)
        peak_row.pack_start(Gtk.Label(
            label="% of the mix is Christmas music"), False, False, 0)
        page.pack_start(peak_row, False, False, 0)
        today_label = Gtk.Label(xalign=0, wrap=True)
        today_label.set_margin_start(24)
        today_label.get_style_context().add_class("dim-label")
        page.pack_start(today_label, False, False, 0)

        def show_today():
            import datetime
            today = datetime.date.today()
            share = randommix.build_up_share(settings, today)
            date = f"{today.day} {today:%B}"
            if not randommix.in_build_up(today):
                text = (f"Today is {date}: the build-up starts on 1 "
                        f"December.")
            elif share is None:            # switched off
                text = ""
            elif randommix.christmas_every(today) is None:
                text = (f"Today ({date}) up to {share:.0%} of the mix is "
                        f"Christmas music. A small collection is spread out "
                        f"so the same songs do not come round too often.")
            else:
                every = round(randommix.christmas_every(today))
                text = (f"Today ({date}) about one track in {every} is a "
                        f"Christmas song.")
            today_label.set_text(text)
        show_today()
        words_label = Gtk.Label(
            label="Christmas music is recognised by these words in a "
                  "track's title, album or genre (whole words, separated by "
                  "commas). Giving your Christmas albums the genre "
                  "“Christmas” catches every track on them.",
            xalign=0, wrap=True)
        words_label.set_margin_start(24)
        page.pack_start(words_label, False, False, 0)
        words_view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD)
        words_view.set_left_margin(6)
        words_view.set_right_margin(6)
        stored = settings.get("mix_christmas_words")
        words_view.get_buffer().set_text(", ".join(
            randommix.CHRISTMAS_WORDS if stored is None else stored))
        words_scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        words_scroller.set_size_request(-1, 64)
        words_scroller.add(words_view)
        reset_words = Gtk.Button.new_with_mnemonic("Default _Words")
        reset_words.set_tooltip_text("Go back to Spearmint's own list")
        reset_words.set_valign(Gtk.Align.START)
        words_row = Gtk.Box(spacing=6)
        words_row.set_margin_start(24)
        words_row.pack_start(words_scroller, True, True, 0)
        words_row.pack_start(reset_words, False, False, 0)
        page.pack_start(words_row, False, False, 0)

        def words_changed(buffer):
            text = buffer.get_text(buffer.get_start_iter(),
                                   buffer.get_end_iter(), False)
            words = randommix.parse_words(text)
            settings.set("mix_christmas_words",
                         None if words == randommix.CHRISTMAS_WORDS
                         else words)
            recount()
        words_view.get_buffer().connect("changed", words_changed)
        reset_words.connect("clicked", lambda *_: words_view.get_buffer()
                            .set_text(", ".join(randommix.CHRISTMAS_WORDS)))

        def follow(*_args):
            december.set_sensitive(skip.get_active())
            peak_row.set_sensitive(build_up.get_active())
            today_label.set_sensitive(build_up.get_active())
            words_used = skip.get_active() or build_up.get_active()
            words_label.set_sensitive(words_used)
            words_row.set_sensitive(words_used)
        for check in (skip, december, build_up):
            check.connect("toggled", follow)
            check.connect("toggled", lambda *_: (recount(), show_today()))
        follow()

        heading = Gtk.Label(xalign=0)
        heading.set_markup("<b>Always left out</b>")
        heading.set_margin_top(12)
        page.pack_start(heading, False, False, 0)
        hint = Gtk.Label(
            label="To add an artist, album or track, right-click it and "
                  "choose Leave Out of Random Mix.",
            xalign=0, wrap=True)
        hint.get_style_context().add_class("dim-label")
        page.pack_start(hint, False, False, 0)
        store = Gtk.ListStore(str, object)
        view = Gtk.TreeView(model=store, headers_visible=False)
        view.append_column(Gtk.TreeViewColumn(
            "", Gtk.CellRendererText(), text=0))
        view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        scroller.set_size_request(-1, 110)
        scroller.add(view)
        page.pack_start(scroller, True, True, 0)

        def fill():
            store.clear()
            for item in settings.get("mix_excluded") or []:
                store.append([randommix.describe_exclusion(item), item])
            recount()

        def add_folder(_button):
            path = choose_folder(self, "Choose a Folder to Leave Out")
            if path:
                items = list(settings.get("mix_excluded") or [])
                item = {"kind": "folder", "path": path}
                if item not in items:
                    items.append(item)
                settings.set("mix_excluded", items)
                fill()

        def remove(_button):
            model, paths = view.get_selection().get_selected_rows()
            going = [model[path][1] for path in paths]
            settings.set("mix_excluded", [
                item for item in settings.get("mix_excluded") or []
                if item not in going])
            fill()

        buttons = Gtk.Box(spacing=6)
        add_button = Gtk.Button.new_with_mnemonic("_Add Folder…")
        add_button.connect("clicked", add_folder)
        remove_button = Gtk.Button.new_with_mnemonic("_Remove")
        remove_button.connect("clicked", remove)
        remove_button.set_sensitive(False)
        view.get_selection().connect(
            "changed", lambda selection: remove_button.set_sensitive(
                selection.count_selected_rows() > 0))
        buttons.pack_start(add_button, False, False, 0)
        buttons.pack_start(remove_button, False, False, 0)
        page.pack_start(buttons, False, False, 0)

        status_row = Gtk.Box(spacing=6)
        status_row.set_margin_top(6)
        status = Gtk.Label(xalign=0, wrap=True)
        show_button = Gtk.Button.new_with_mnemonic("_Show Left-Out Tracks…")
        show_button.connect("clicked", lambda *_: (LeftOutDialog(
            self, window.library, settings).run_and_close(), recount()))
        status_row.pack_start(status, True, True, 0)
        status_row.pack_start(show_button, False, False, 0)
        page.pack_start(status_row, False, False, 0)
        pending = {"id": 0}

        def recount():
            # Wait for typing to pause before counting.
            if pending["id"]:
                GLib.source_remove(pending["id"])

            def count():
                pending["id"] = 0
                allowed, total = window.random_mix.counts()
                left = total - allowed
                status.set_text(
                    f"Random Mix chooses from {allowed:,} of your {total:,} "
                    f"tracks ({left:,} left out)." if total else
                    "Your library is empty.")
                show_button.set_sensitive(total > 0)
                return False
            pending["id"] = GLib.timeout_add(400, count)

        fill()
        return page

    def _mb_fields(self):
        """Tick boxes for each extra field MusicBrainz can fill in."""
        from spearmint.extratags import DEFAULT_OFF, FIELD_LABELS, GROUPS
        groups = GROUPS
        stored = self.settings.get("mb_fields_off")
        switched_off = set(DEFAULT_OFF if stored is None else stored)

        def toggled(button, key):
            if button.get_active():
                switched_off.discard(key)
            else:
                switched_off.add(key)
            self.settings.set("mb_fields_off", sorted(switched_off))

        expander = Gtk.Expander.new_with_mnemonic(
            "Extra _fields to fill in from MusicBrainz")
        expander.set_margin_top(6)
        note = Gtk.Label(
            label="Title, artist, album artist, album, date, composer, and "
                  "track and disc numbers are always filled in.",
            xalign=0, wrap=True)
        note.get_style_context().add_class("dim-label")
        grid = Gtk.Grid(column_spacing=24, row_spacing=2)
        for column, (heading, keys) in enumerate(groups):
            title = Gtk.Label(xalign=0)
            title.set_markup(f"<b>{heading}</b>")
            grid.attach(title, column, 0, 1, 1)
            for row, key in enumerate(keys, start=1):
                check = Gtk.CheckButton(label=FIELD_LABELS[key])
                check.set_active(key not in switched_off)
                check.connect("toggled", toggled, key)
                grid.attach(check, column, row, 1, 1)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        inner.set_margin_top(6)
        inner.pack_start(note, False, False, 0)
        inner.pack_start(grid, False, False, 0)
        expander.add(inner)
        return expander

    def _check(self, label, key):
        """A tick box that switches a setting on and off."""
        check = Gtk.CheckButton.new_with_mnemonic(label)
        check.set_active(bool(self.settings.get(key)))
        check.connect("toggled", lambda button: self.settings.set(
            key, button.get_active()))
        return check

    def changed(self):
        return self.folders != list(self.settings.get("music_folders") or [])


class LeftOutDialog(Gtk.Dialog):
    """Lists the tracks Random Mix leaves out, and why. Untick a track the
    Christmas words have caught by mistake to keep it in the mix."""

    def __init__(self, parent, library, settings):
        from spearmint import randommix
        super().__init__(title="Left Out of Random Mix",
                         transient_for=parent, modal=True)
        self.settings = settings
        self.set_default_size(900, 540)
        self.add_button("_Close", Gtk.ResponseType.CLOSE)
        box = self.get_content_area()
        box.set_border_width(12)
        box.set_spacing(6)
        found = randommix.left_out(library, settings)
        # Christmas music first: that is what is worth checking.
        found.sort(key=lambda pair: (
            pair[1] == "Chosen", (pair[0].get("albumartist") or
                                  pair[0].get("artist") or "").casefold(),
            (pair[0].get("album") or "").casefold(),
            pair[0].get("discnumber") or 0, pair[0].get("tracknumber") or 0))
        self.note = Gtk.Label(xalign=0, wrap=True)
        box.pack_start(self.note, False, False, 0)
        hint = Gtk.Label(
            label="Untick a track that is not Christmas music: it then "
                  "stays in the mix all year, and the Christmas build-up "
                  "leaves it alone. Tracks you chose to leave out are "
                  "managed in Preferences.", xalign=0, wrap=True)
        hint.get_style_context().add_class("dim-label")
        box.pack_start(hint, False, False, 0)

        # left out?, can be changed?, title, artist, album, why, path
        self.store = Gtk.ListStore(bool, bool, str, str, str, str, str)
        for track, why in found:
            self.store.append([
                why != "Kept", why != "Chosen",
                track.get("title") or "", track.get("artist") or "",
                track.get("album") or "", self._why(why), track["path"]])
        view = Gtk.TreeView(model=self.store)
        toggle = Gtk.CellRendererToggle()
        toggle.connect("toggled", self._on_toggled)
        view.append_column(Gtk.TreeViewColumn(
            "Christmas", toggle, active=0, activatable=1, visible=1))
        for index, (heading, width) in enumerate((
                ("Title", 250), ("Artist", 160), ("Album", 200),
                ("Why", 150)), start=2):
            renderer = Gtk.CellRendererText(ellipsize=3)   # at the end
            column = Gtk.TreeViewColumn(heading, renderer, text=index)
            column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
            column.set_fixed_width(width)
            column.set_resizable(True)
            column.set_sort_column_id(index)
            view.append_column(column)
        scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        scroller.add(view)
        box.pack_start(scroller, True, True, 0)
        self._update_note()
        self.show_all()

    @staticmethod
    def _why(reason):
        return {"Christmas": "Christmas music",
                "Kept": "Not Christmas music",
                "Chosen": "Chosen by you"}[reason]

    def _on_toggled(self, _renderer, path_text):
        row = self.store[Gtk.TreePath(path_text)]
        row[0] = not row[0]
        row[5] = self._why("Christmas" if row[0] else "Kept")
        kept = set(self.settings.get("mix_not_christmas") or [])
        if row[0]:
            kept.discard(row[6])
        else:
            kept.add(row[6])
        self.settings.set("mix_not_christmas", sorted(kept))
        self._update_note()

    def _update_note(self):
        rows = list(self.store)
        christmas = sum(1 for r in rows if r[1] and r[0])
        kept = sum(1 for r in rows if r[1] and not r[0])
        chosen = sum(1 for r in rows if not r[1])
        text = (f"{christmas + chosen:,} tracks are left out: "
                f"{christmas:,} as Christmas music and {chosen:,} that you "
                f"chose.")
        if kept:
            text += (f" {kept:,} caught by the Christmas words "
                     f"{'is' if kept == 1 else 'are'} marked as not "
                     f"Christmas music, and "
                     f"{'stays' if kept == 1 else 'stay'} in the mix.")
        if not self.settings.get("mix_skip_christmas"):
            text = (f"{christmas:,} tracks are recognised as Christmas "
                    f"music. They are not left out (that is switched off), "
                    f"but the Christmas build-up gives them more room. "
                    f"{chosen:,} tracks are left out because you chose.")
        else:
            times = []
            if self.settings.get("mix_christmas_december"):
                times.append("in December")
            if self.settings.get("mix_christmas_build_up"):
                times.append("from 1 December to New Year's Day")
            if times:
                text += (f" (Christmas music is played "
                         f"{' and '.join(times)}.)")
        self.note.set_text(text)

    def run_and_close(self):
        self.run()
        self.destroy()
