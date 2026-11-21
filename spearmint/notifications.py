"""Desktop notifications ("Now playing" pop-ups).

These talk directly to the desktop's notification service
(org.freedesktop.Notifications), which Cinnamon provides. Each new
notification replaces the previous one, and they are marked 'transient' so
a long listening session does not fill up Cinnamon's notification list.
"""

from gi.repository import Gio, GLib

from spearmint import APP_NAME

BUS_NAME = "org.freedesktop.Notifications"
OBJECT_PATH = "/org/freedesktop/Notifications"
INTERFACE = "org.freedesktop.Notifications"


class Notifier:

    def __init__(self):
        self._last_id = 0
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error as error:
            print(f"Spearmint: notifications unavailable: {error.message}")
            self._bus = None

    def show(self, title, body, image_path=None):
        """Show (or replace) the 'now playing' notification."""
        if self._bus is None:
            return
        hints = {
            "desktop-entry": GLib.Variant("s", "spearmint"),
            "transient": GLib.Variant("b", True),
            "category": GLib.Variant("s", "x-spearmint.now-playing"),
        }
        # The cover is used as the notification's icon if there is one.
        icon = Gio.File.new_for_path(image_path).get_uri() \
            if image_path else "spearmint"
        parameters = GLib.Variant("(susssasa{sv}i)", (
            APP_NAME, self._last_id, icon,
            title, GLib.markup_escape_text(body), [], hints, -1,
        ))
        self._bus.call(
            BUS_NAME, OBJECT_PATH, INTERFACE, "Notify", parameters,
            GLib.VariantType.new("(u)"), Gio.DBusCallFlags.NONE, 5000,
            None, self._on_sent)

    def _on_sent(self, bus, result):
        try:
            self._last_id = bus.call_finish(result).unpack()[0]
        except GLib.Error as error:
            print(f"Spearmint: could not show a notification: "
                  f"{error.message}")
