"""The Spearmint application: starts up, and makes sure only one copy runs.

If you launch Spearmint while it is already open, the existing window is
brought to the front instead of a second copy starting.
"""

import os
import signal
import sys

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from spearmint import APP_ID, APP_NAME  # noqa: E402
from spearmint.config import Settings  # noqa: E402

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(
    os.path.realpath(__file__))), "data")
ICON_FILE = os.path.join(DATA_DIR, "icons", "hicolor", "scalable", "apps",
                         "spearmint.svg")


class SpearmintApp(Gtk.Application):

    def __init__(self):
        flags = getattr(Gio.ApplicationFlags, "DEFAULT_FLAGS",
                        Gio.ApplicationFlags.FLAGS_NONE)
        super().__init__(application_id=APP_ID, flags=flags)
        self.settings = None
        self.window = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.settings = Settings()
        # Spearmint's own small icons (such as the drag handle)
        Gtk.IconTheme.get_default().append_search_path(
            os.path.join(DATA_DIR, "icons"))
        # Use the installed icon if there is one, otherwise the copy in the
        # project folder.
        if Gtk.IconTheme.get_default().has_icon("spearmint"):
            Gtk.Window.set_default_icon_name("spearmint")
        elif os.path.exists(ICON_FILE):
            Gtk.Window.set_default_icon_from_file(ICON_FILE)

    def do_activate(self):
        if self.window is None:
            from spearmint.window import MainWindow
            self.window = MainWindow(self)
            self.window.connect("destroy", self._on_window_destroyed)
        self.window.present()

    def _on_window_destroyed(self, _window):
        self.window = None


def main():
    GLib.set_prgname("spearmint")
    GLib.set_application_name(APP_NAME)
    app = SpearmintApp()

    # Let Ctrl+C in a terminal close Spearmint tidily.
    def on_interrupt():
        if app.window is not None:
            app.window.quit_application()
        app.quit()
        return False

    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, on_interrupt)
    sys.exit(app.run(sys.argv))
