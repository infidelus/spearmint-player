"""The Spearmint application: starts up, and makes sure only one copy runs.

If you launch Spearmint while it is already open, the existing window is
brought to the front instead of a second copy starting.

Music files, folders and playlists can be given when starting it (this is
how "Open With Spearmint" and the file manager's right-click items work).
If Spearmint is already running, they are passed to it:

    spearmint FILE...              play these (replacing the queue)
    spearmint --enqueue FILE...    add them to the end of the queue
    spearmint --play-next FILE...  play them after the current track
"""

USAGE = """Usage: spearmint [--play | --enqueue | --play-next] [FILE or FOLDER...]

  --play, -p        play the files, replacing the queue (the default)
  --enqueue, -e     add the files to the end of the queue
  --play-next, -n   play the files after the current track
  --version, -v     show the build number (of the copy that is running,
                    if Spearmint is already open)
  --help, -h        show this message
"""

import os
import signal
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from spearmint import APP_ID, APP_NAME, BUILD  # noqa: E402
from spearmint.config import Settings  # noqa: E402

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(
    os.path.realpath(__file__))), "data")
ICON_FILE = os.path.join(DATA_DIR, "icons", "hicolor", "scalable", "apps",
                         "spearmint.svg")


class SpearmintApp(Gtk.Application):

    def __init__(self):
        # Handling the command line ourselves lets a second launch pass its
        # files to the copy that is already running.
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.settings = None
        self.window = None
        self._start_hidden = False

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
            if self._start_hidden:
                self._start_hidden = False
                self.window.start_minimised()
                return
        self.window.present()

    def _on_window_destroyed(self, _window):
        self.window = None

    def do_command_line(self, command_line):
        """Runs in the first copy of Spearmint, for its own start-up and for
        every later launch (with that launch's arguments)."""
        mode, paths = "play", []
        for argument in command_line.get_arguments()[1:]:
            if argument in ("--play", "-p"):
                mode = "play"
            elif argument in ("--enqueue", "--queue", "-e", "-a"):
                mode = "enqueue"
            elif argument in ("--play-next", "-n"):
                mode = "next"
            elif argument in ("--help", "-h"):
                command_line.print_literal(USAGE)
                return 0
            elif argument in ("--version", "-v"):
                command_line.print_literal(f"{APP_NAME} build {BUILD}\n")
                return 0
            elif argument.startswith("-") and argument != "-":
                command_line.printerr_literal(
                    f"Unknown option {argument}\n{USAGE}")
                return 1
            else:
                # Arguments can be file names (relative to where that
                # launch was started) or file:// addresses.
                path = command_line.create_file_for_arg(argument).get_path()
                if path:
                    paths.append(path)

        new_window = self.window is None
        shown = False
        if new_window:
            # "Start minimised" applies to an ordinary start. When files
            # are opened with Spearmint, its window is shown as usual.
            self._start_hidden = not paths and \
                bool(self.settings.get("start_minimised"))
            shown = not self._start_hidden
            self.activate()
        if paths:
            self.window.open_paths(paths, mode)
            if mode == "play" and not new_window:
                self.window.present_window()
                shown = True
        elif not new_window:
            self.window.present_window()
            shown = True
        if not shown:
            self._finish_startup(command_line, new_window)
        return 0

    def _finish_startup(self, command_line, new_window):
        """The desktop shows a busy cursor from launch until the program
        says it has started. Showing a window does that automatically; when
        Spearmint stays hidden (start minimised, or tracks added to the
        queue from the file manager) it has to be said here."""
        display = Gdk.Display.get_default()
        if display is None or display.__gtype__.name != "GdkWaylandDisplay":
            Gdk.notify_startup_complete()      # X11
            return
        # Wayland: find the launch's token. This launch's own tokens come
        # with its command line; Spearmint's first launch also has them in
        # its environment.
        tokens = []
        data = command_line.get_platform_data()
        if data is not None:
            for key in ("activation-token", "desktop-startup-id"):
                value = data.lookup_value(key, GLib.VariantType("s"))
                if value is not None:
                    tokens.append(value.get_string())
        if new_window:
            for key in ("XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID"):
                tokens.append(os.environ.get(key))
        from spearmint.wlstartup import finish_startup
        finish_startup(tokens)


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
