"""Audio playback, using GStreamer.

GStreamer's 'playbin' element does the hard work: it opens a file, picks
the right decoder for its format and sends the sound to your speakers.
Spearmint adds a 10-band graphic equaliser in the middle, and supports
gapless playback by handing playbin the next track just before the current
one ends.
"""

import threading
import urllib.parse

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstAudio", "1.0")
from gi.repository import GLib, GObject, Gst, GstAudio  # noqa: E402

Gst.init(None)

# playbin 'flags': play audio only, and use software volume.
PLAY_FLAG_AUDIO = 0x2
PLAY_FLAG_SOFT_VOLUME = 0x10

EQ_BANDS = 10
EQ_FREQUENCIES = (29, 59, 119, 237, 474, 947, 1900, 3800, 7500, 15000)


def path_to_uri(path):
    return Gst.filename_to_uri(path)


def uri_to_path(uri):
    if uri and uri.startswith("file://"):
        return urllib.parse.unquote(urllib.parse.urlparse(uri).path)
    return uri


class Player(GObject.Object):
    """Plays one track at a time and reports what it is doing via signals.

    Signals:
        state-changed(state)  'playing', 'paused' or 'stopped'
        track-started(path)   a track has really started (including the
                              gapless switch to the next one)
        finished()            the last track ended and nothing follows
        error(path, message)  a track could not be played
    """

    __gsignals__ = {
        "state-changed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "track-started": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "finished": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "error": (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
    }

    def __init__(self):
        super().__init__()
        self.state = "stopped"
        self.current_path = None
        self._pending_path = None     # the track playbin is about to start
        self._start_position = 0      # seconds to jump to once loaded
        self._volume = 1.0
        self._next_provider = None
        self._error_reported = False  # one failure can post several errors

        self.playbin = Gst.ElementFactory.make("playbin", "player")
        self.playbin.set_property(
            "flags", PLAY_FLAG_AUDIO | PLAY_FLAG_SOFT_VOLUME
        )

        # audioconvert ! volume (preamp) ! equalizer-10bands ! audioconvert,
        # as a single unit that playbin puts in front of the speakers.
        self.preamp = Gst.ElementFactory.make("volume", "preamp")
        self.equaliser = Gst.ElementFactory.make("equalizer-10bands", "eq")
        filter_bin = Gst.Bin.new("audio-filter")
        convert_in = Gst.ElementFactory.make("audioconvert", None)
        convert_out = Gst.ElementFactory.make("audioconvert", None)
        chain = (convert_in, self.preamp, self.equaliser, convert_out)
        for element in chain:
            filter_bin.add(element)
        for first, second in zip(chain, chain[1:]):
            first.link(second)
        filter_bin.add_pad(
            Gst.GhostPad.new("sink", convert_in.get_static_pad("sink")))
        filter_bin.add_pad(
            Gst.GhostPad.new("src", convert_out.get_static_pad("src")))
        self.playbin.set_property("audio-filter", filter_bin)

        self.playbin.connect("about-to-finish", self._on_about_to_finish)
        bus = self.playbin.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._on_message)

    # ---- controlling playback -----------------------------------------

    def set_next_provider(self, provider):
        """'provider()' is called (on the main thread) when the current
        track is nearly over, and should return the path of the next track
        or None."""
        self._next_provider = provider

    def play(self, path, start_position=0):
        self.playbin.set_state(Gst.State.NULL)
        self._error_reported = False
        self._pending_path = path
        self._start_position = start_position
        self.playbin.set_property("uri", path_to_uri(path))
        self.playbin.set_state(Gst.State.PLAYING)
        self._set_state("playing")

    def change_next(self, path):
        """Replace the track already lined up for gapless playback (the
        queue changed after it was chosen). Does nothing if none is."""
        if self._pending_path and path and path != self._pending_path:
            self._pending_path = path
            self.playbin.set_property("uri", path_to_uri(path))

    def pause(self):
        if self.state == "playing":
            self.playbin.set_state(Gst.State.PAUSED)
            self._set_state("paused")

    def resume(self):
        if self.state == "paused":
            self.playbin.set_state(Gst.State.PLAYING)
            self._set_state("playing")

    def stop(self):
        self.playbin.set_state(Gst.State.NULL)
        self.current_path = None
        self._pending_path = None
        self._set_state("stopped")

    def seek(self, seconds):
        if self.state == "stopped":
            return
        self.playbin.seek_simple(
            Gst.Format.TIME,
            Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
            max(0, int(seconds * Gst.SECOND)),
        )

    def position(self):
        ok, value = self.playbin.query_position(Gst.Format.TIME)
        return value / Gst.SECOND if ok else 0.0

    def duration(self):
        ok, value = self.playbin.query_duration(Gst.Format.TIME)
        return value / Gst.SECOND if ok else 0.0

    # ---- volume and equaliser -----------------------------------------

    def set_volume(self, volume):
        """'volume' runs from 0 to 1 on a curve that sounds even to the ear
        (the same 'cubic' scale the Cinnamon sound applet uses)."""
        self._volume = max(0.0, min(1.0, volume))
        linear = GstAudio.StreamVolume.convert_volume(
            GstAudio.StreamVolumeFormat.CUBIC,
            GstAudio.StreamVolumeFormat.LINEAR,
            self._volume,
        )
        self.playbin.set_property("volume", linear)

    def get_volume(self):
        return self._volume

    def set_equaliser_band(self, band, gain):
        """Set one band's gain in decibels (-24 to +12)."""
        self.equaliser.set_property(f"band{band}", float(gain))

    def set_preamp(self, decibels):
        """Raise or lower the level going into the equaliser."""
        self.preamp.set_property("volume", 10 ** (float(decibels) / 20))

    # ---- GStreamer callbacks ------------------------------------------

    def _set_state(self, state):
        if state != self.state:
            self.state = state
            self.emit("state-changed", state)

    def _ask_next_on_main_thread(self):
        """about-to-finish arrives on a GStreamer thread, but the queue
        belongs to the main thread, so ask there and wait for the answer."""
        if self._next_provider is None:
            return None
        answer = {}
        done = threading.Event()

        def ask():
            try:
                answer["path"] = self._next_provider()
            finally:
                done.set()
            return False

        GLib.idle_add(ask)
        done.wait(2.0)
        return answer.get("path")

    def _on_about_to_finish(self, playbin):
        next_path = self._ask_next_on_main_thread()
        if next_path:
            self._pending_path = next_path
            self._start_position = 0
            playbin.set_property("uri", path_to_uri(next_path))

    def _on_message(self, bus, message):
        kind = message.type
        if kind == Gst.MessageType.STREAM_START:
            if self._pending_path:
                self.current_path = self._pending_path
                self._pending_path = None
                self.emit("track-started", self.current_path)
        elif kind == Gst.MessageType.ASYNC_DONE:
            if self._start_position:
                position, self._start_position = self._start_position, 0
                self.seek(position)
        elif kind == Gst.MessageType.EOS:
            self.playbin.set_state(Gst.State.NULL)
            self.current_path = None
            self._set_state("stopped")
            self.emit("finished")
        elif kind == Gst.MessageType.ERROR:
            # A file that cannot be opened makes more than one element
            # complain. Report it once, or the queue would skip twice and
            # miss the next (good) track as well.
            if self._error_reported:
                return
            self._error_reported = True
            error, _debug = message.parse_error()
            failed = self._pending_path or self.current_path or ""
            self.playbin.set_state(Gst.State.NULL)
            self.current_path = None
            self._pending_path = None
            self._set_state("stopped")
            self.emit("error", failed, error.message)
