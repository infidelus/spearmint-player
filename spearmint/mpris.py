"""MPRIS support.

MPRIS is the standard way for Linux music players to talk to the desktop.
It lets the Cinnamon sound applet show what is playing (with the cover) and
offer play/pause/next/previous buttons, and makes the media keys on your
keyboard work.
"""

from gi.repository import Gio, GLib

from spearmint import APP_NAME

BUS_NAME = "org.mpris.MediaPlayer2.spearmint"
OBJECT_PATH = "/org/mpris/MediaPlayer2"
TRACK_PATH = "/io/github/infidelus/Spearmint/Track/"

INTERFACE_XML = """
<node>
  <interface name="org.mpris.MediaPlayer2">
    <method name="Raise"/>
    <method name="Quit"/>
    <property name="CanQuit" type="b" access="read"/>
    <property name="CanRaise" type="b" access="read"/>
    <property name="HasTrackList" type="b" access="read"/>
    <property name="Identity" type="s" access="read"/>
    <property name="DesktopEntry" type="s" access="read"/>
    <property name="SupportedUriSchemes" type="as" access="read"/>
    <property name="SupportedMimeTypes" type="as" access="read"/>
  </interface>
  <interface name="org.mpris.MediaPlayer2.Player">
    <method name="Next"/>
    <method name="Previous"/>
    <method name="Pause"/>
    <method name="PlayPause"/>
    <method name="Stop"/>
    <method name="Play"/>
    <method name="Seek"><arg direction="in" name="Offset" type="x"/></method>
    <method name="SetPosition">
      <arg direction="in" name="TrackId" type="o"/>
      <arg direction="in" name="Position" type="x"/>
    </method>
    <method name="OpenUri"><arg direction="in" name="Uri" type="s"/></method>
    <signal name="Seeked"><arg name="Position" type="x"/></signal>
    <property name="PlaybackStatus" type="s" access="read"/>
    <property name="LoopStatus" type="s" access="readwrite"/>
    <property name="Rate" type="d" access="readwrite"/>
    <property name="Shuffle" type="b" access="readwrite"/>
    <property name="Metadata" type="a{sv}" access="read"/>
    <property name="Volume" type="d" access="readwrite"/>
    <property name="Position" type="x" access="read"/>
    <property name="MinimumRate" type="d" access="read"/>
    <property name="MaximumRate" type="d" access="read"/>
    <property name="CanGoNext" type="b" access="read"/>
    <property name="CanGoPrevious" type="b" access="read"/>
    <property name="CanPlay" type="b" access="read"/>
    <property name="CanPause" type="b" access="read"/>
    <property name="CanSeek" type="b" access="read"/>
    <property name="CanControl" type="b" access="read"/>
  </interface>
</node>
"""

ROOT_IFACE = "org.mpris.MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"

LOOP_TO_MPRIS = {"off": "None", "all": "Playlist", "one": "Track"}
LOOP_FROM_MPRIS = {value: key for key, value in LOOP_TO_MPRIS.items()}


class MprisService:
    """Publishes Spearmint on the session bus.

    'controller' is the main window, which provides the playback methods
    used below (play, pause, next_track and so on).
    """

    def __init__(self, controller):
        self.controller = controller
        self.connection = None
        self._registrations = []
        self._node = Gio.DBusNodeInfo.new_for_xml(INTERFACE_XML)
        self._owner_id = Gio.bus_own_name(
            Gio.BusType.SESSION, BUS_NAME, Gio.BusNameOwnerFlags.NONE,
            self._on_bus_acquired, None, None,
        )

    def close(self):
        if self.connection:
            for registration in self._registrations:
                self.connection.unregister_object(registration)
        Gio.bus_unown_name(self._owner_id)

    def _on_bus_acquired(self, connection, _name):
        self.connection = connection
        for interface in self._node.interfaces:
            self._registrations.append(connection.register_object(
                OBJECT_PATH, interface, self._on_method_call,
                self._on_get_property, self._on_set_property,
            ))

    # ---- method calls from the desktop --------------------------------

    def _on_method_call(self, _connection, _sender, _path, _interface,
                        method, params, invocation):
        c = self.controller
        args = params.unpack()
        actions = {
            "Raise": c.present_window,
            "Quit": c.quit_application,
            "Next": c.next_track,
            "Previous": c.previous_track,
            "Pause": c.pause,
            "PlayPause": c.play_pause,
            "Stop": c.stop,
            "Play": c.play,
        }
        if method in actions:
            actions[method]()
        elif method == "Seek":
            c.seek_to(c.get_position() + args[0] / 1_000_000)
        elif method == "OpenUri":
            path = Gio.File.new_for_uri(args[0]).get_path()
            if path:
                c.open_paths([path], "play")
        elif method == "SetPosition":
            track_id, position = args
            if track_id == self._track_id():
                c.seek_to(position / 1_000_000)
        invocation.return_value(None)

    # ---- properties ---------------------------------------------------

    def _track_id(self):
        track = self.controller.current_track
        if track and track.get("id"):
            return TRACK_PATH + str(track["id"])
        return "/org/mpris/MediaPlayer2/TrackList/NoTrack"

    def _metadata(self):
        track = self.controller.current_track
        if not track:
            return GLib.Variant("a{sv}", {})
        data = {
            "mpris:trackid": GLib.Variant("o", self._track_id()),
            "mpris:length": GLib.Variant(
                "x", int((track.get("duration") or 0) * 1_000_000)),
            "xesam:title": GLib.Variant("s", track.get("title") or ""),
            "xesam:album": GLib.Variant("s", track.get("album") or ""),
            "xesam:artist": GLib.Variant("as", [track.get("artist") or ""]),
            "xesam:url": GLib.Variant(
                "s", Gio.File.new_for_path(track["path"]).get_uri()),
        }
        if track.get("albumartist"):
            data["xesam:albumArtist"] = GLib.Variant(
                "as", [track["albumartist"]])
        if track.get("tracknumber"):
            data["xesam:trackNumber"] = GLib.Variant(
                "i", int(track["tracknumber"]))
        art = self.controller.current_cover_file
        if art:
            data["mpris:artUrl"] = GLib.Variant(
                "s", Gio.File.new_for_path(art).get_uri())
        return GLib.Variant("a{sv}", data)

    def _value(self, interface, name):
        c = self.controller
        if interface == ROOT_IFACE:
            values = {
                "CanQuit": GLib.Variant("b", True),
                "CanRaise": GLib.Variant("b", True),
                "HasTrackList": GLib.Variant("b", False),
                "Identity": GLib.Variant("s", APP_NAME),
                "DesktopEntry": GLib.Variant("s", "spearmint"),
                "SupportedUriSchemes": GLib.Variant("as", ["file"]),
                "SupportedMimeTypes": GLib.Variant("as", [
                    "audio/mpeg", "audio/flac", "audio/ogg", "audio/opus",
                    "audio/mp4", "audio/x-ms-wma", "audio/x-wav",
                ]),
            }
            return values.get(name)
        status = {"playing": "Playing", "paused": "Paused"}.get(
            c.playback_state, "Stopped")
        has_track = c.current_track is not None
        values = {
            "PlaybackStatus": GLib.Variant("s", status),
            "LoopStatus": GLib.Variant("s", LOOP_TO_MPRIS[c.repeat_mode]),
            "Rate": GLib.Variant("d", 1.0),
            "MinimumRate": GLib.Variant("d", 1.0),
            "MaximumRate": GLib.Variant("d", 1.0),
            "Shuffle": GLib.Variant("b", c.shuffle),
            "Metadata": self._metadata(),
            "Volume": GLib.Variant("d", c.get_volume()),
            "Position": GLib.Variant("x", int(c.get_position() * 1_000_000)),
            "CanGoNext": GLib.Variant("b", True),
            "CanGoPrevious": GLib.Variant("b", True),
            "CanPlay": GLib.Variant("b", True),
            "CanPause": GLib.Variant("b", True),
            "CanSeek": GLib.Variant("b", has_track),
            "CanControl": GLib.Variant("b", True),
        }
        return values.get(name)

    def _on_get_property(self, _connection, _sender, _path, interface, name):
        return self._value(interface, name)

    def _on_set_property(self, _connection, _sender, _path, _interface,
                         name, value):
        c = self.controller
        if name == "Volume":
            c.set_volume(value.unpack())
        elif name == "Shuffle":
            c.set_shuffle(value.unpack())
        elif name == "LoopStatus":
            c.set_repeat(LOOP_FROM_MPRIS.get(value.unpack(), "off"))
        return True

    # ---- telling the desktop about changes ----------------------------

    def notify(self, *names):
        """Tell listeners that some Player properties have changed."""
        if not self.connection:
            return
        changed = {name: self._value(PLAYER_IFACE, name) for name in names}
        self.connection.emit_signal(
            None, OBJECT_PATH, "org.freedesktop.DBus.Properties",
            "PropertiesChanged",
            GLib.Variant("(sa{sv}as)", (PLAYER_IFACE, changed, [])),
        )

    def seeked(self, seconds):
        if self.connection:
            self.connection.emit_signal(
                None, OBJECT_PATH, PLAYER_IFACE, "Seeked",
                GLib.Variant("(x)", (int(seconds * 1_000_000),)),
            )
