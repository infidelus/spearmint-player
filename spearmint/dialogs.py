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
        self.set_default_size(520, 360)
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
            "Show a _notification when a new track starts")
        self.notify_check.set_active(
            bool(settings.get("notify_track_change")))
        playback.pack_start(self.notify_check, False, False, 0)

        self.background_check = Gtk.CheckButton.new_with_mnemonic(
            "Only while Spearmint is in the _background")
        self.background_check.set_margin_start(24)
        self.background_check.set_active(
            bool(settings.get("notify_only_in_background")))
        self.background_check.set_sensitive(self.notify_check.get_active())
        self.background_check.connect(
            "toggled", lambda button: settings.set(
                "notify_only_in_background", button.get_active()))
        playback.pack_start(self.background_check, False, False, 0)

        def on_notify_toggled(button):
            settings.set("notify_track_change", button.get_active())
            self.background_check.set_sensitive(button.get_active())
        self.notify_check.connect("toggled", on_notify_toggled)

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

    def changed(self):
        return self.folders != list(self.settings.get("music_folders") or [])
