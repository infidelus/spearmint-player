"""Spearmint's icon in the panel's system tray.

Uses XApp's StatusIcon, which is how Linux Mint's own applications put an
icon in the Cinnamon panel (it also works on other desktops).

* Left-click shows or hides the window.
* Middle-click plays or pauses.
* Scrolling over the icon turns the volume up or down.
* Right-click gives a menu: Play/Pause, Previous, Next, Show/Hide, Quit.
* Hovering shows what is playing.
"""

import os

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

try:
    gi.require_version("XApp", "1.0")
    from gi.repository import XApp  # noqa: E402
except (ValueError, ImportError):     # XApp is not installed
    XApp = None

ICON_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.realpath(__file__))),
    "data", "icons", "hicolor", "scalable", "apps", "spearmint.svg")

VOLUME_STEP = 0.05


def available():
    return XApp is not None


class TrayIcon:
    """'controller' is the main window, which provides toggle_window(),
    play_pause(), previous_track(), next_track(), quit_application(),
    get_volume() and set_volume()."""

    def __init__(self, controller):
        self.controller = controller
        self.icon = XApp.StatusIcon()
        self.icon.set_name("spearmint")
        self.icon.set_icon_name(ICON_FILE)
        self.icon.set_tooltip_text("Spearmint")
        self.icon.connect("activate", self._on_activate)
        self.icon.connect("scroll-event", self._on_scroll)

        menu = Gtk.Menu()
        self.play_item = self._item(menu, "Play", controller.play_pause)
        self._item(menu, "Previous", controller.previous_track)
        self._item(menu, "Next", controller.next_track)
        menu.append(Gtk.SeparatorMenuItem())
        self.window_item = self._item(menu, "Hide Spearmint",
                                      controller.toggle_window)
        menu.append(Gtk.SeparatorMenuItem())
        self._item(menu, "Quit", controller.quit_application)
        menu.show_all()
        self.icon.set_secondary_menu(menu)
        self.icon.set_visible(True)

    @staticmethod
    def _item(menu, label, callback):
        item = Gtk.MenuItem(label=label)
        item.connect("activate", lambda *_: callback())
        menu.append(item)
        return item

    # ---- reacting to the user ---------------------------------------------

    def _on_activate(self, _icon, button, _time):
        if button == 1:
            self.controller.toggle_window()
        elif button == 2:
            self.controller.play_pause()

    def _on_scroll(self, _icon, _amount, direction, _time):
        step = {XApp.ScrollDirection.UP: VOLUME_STEP,
                XApp.ScrollDirection.DOWN: -VOLUME_STEP}.get(direction)
        if step:
            self.controller.set_volume(self.controller.get_volume() + step)

    # ---- keeping it up to date --------------------------------------------

    def update(self, track, playing, window_visible):
        if track:
            details = " — ".join(part for part in
                                 (track.get("artist"), track.get("album"))
                                 if part)
            state = "" if playing else " (paused)"
            self.icon.set_tooltip_text(
                f"{track.get('title') or ''}{state}\n{details}".strip())
        else:
            self.icon.set_tooltip_text("Spearmint")
        self.play_item.set_label("Pause" if playing else "Play")
        self.window_item.set_label("Hide Spearmint" if window_visible
                                   else "Show Spearmint")

    def remove(self):
        self.icon.set_visible(False)
