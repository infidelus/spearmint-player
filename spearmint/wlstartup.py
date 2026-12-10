"""Tell a Wayland desktop that Spearmint has finished starting.

When a program is launched from the menu, the desktop shows a busy cursor
until the program says it has started. GTK says so when it shows a window,
but when Spearmint starts hidden in the tray there is no window to show, and
the desktop waits out its time limit (about 15 seconds on Cinnamon).

On X11, Gdk.notify_startup_complete() covers this. On Wayland, GTK only does
it by activating a window that is on screen. Mutter-based desktops (Cinnamon,
GNOME) also accept an older message, gtk_shell1.set_startup_id, that needs no
window, but GTK never sends it when the newer route exists. So this module
sends it itself, over a separate short-lived Wayland connection.

It speaks the Wayland wire protocol directly (it is small and simple), so no
extra packages are needed. Anything unexpected and it quietly gives up: the
worst case is the busy cursor the desktop would have shown anyway.
"""

import os
import socket
import struct

TIME_LIMIT = 1.0            # seconds to wait for the desktop's replies

DISPLAY_ID, REGISTRY_ID = 1, 2      # object ids used on our connection


def _string(text):
    """A Wayland string argument: length (with the closing zero), then the
    text, padded to a multiple of four bytes."""
    data = text.encode() + b"\0"
    return struct.pack("=I", len(data)) + data + b"\0" * (-len(data) % 4)


def _message(object_id, opcode, arguments=b""):
    size = 8 + len(arguments)
    return struct.pack("=II", object_id, (size << 16) | opcode) + arguments


class _Connection:

    def __init__(self):
        name = os.environ.get("WAYLAND_DISPLAY") or "wayland-0"
        path = name if os.path.isabs(name) else os.path.join(
            os.environ.get("XDG_RUNTIME_DIR", ""), name)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(TIME_LIMIT)
        self.sock.connect(path)
        self.buffer = b""
        self.next_id = 3

    def new_id(self):
        self.next_id += 1
        return self.next_id - 1

    def send(self, data):
        self.sock.sendall(data)

    def events(self):
        """Yield (object id, opcode, arguments) as the desktop sends them."""
        while True:
            while len(self.buffer) >= 8:
                object_id, word = struct.unpack_from("=II", self.buffer)
                size = word >> 16
                if size < 8:
                    raise ValueError("bad message from the desktop")
                if len(self.buffer) < size:
                    break
                body = self.buffer[8:size]
                self.buffer = self.buffer[size:]
                yield object_id, word & 0xFFFF, body
            data = self.sock.recv(4096)
            if not data:
                raise ConnectionError("the desktop closed the connection")
            self.buffer += data

    def round_trip(self, on_event=None):
        """Wait until the desktop has dealt with everything sent so far."""
        callback = self.new_id()
        self.send(_message(DISPLAY_ID, 0, struct.pack("=I", callback)))
        for object_id, opcode, body in self.events():
            if object_id == callback and opcode == 0:
                return
            if object_id == DISPLAY_ID and opcode == 0:
                raise ConnectionError("the desktop reported an error")
            if on_event:
                on_event(object_id, opcode, body)

    def close(self):
        self.sock.close()


def _read_string(body, offset):
    length = struct.unpack_from("=I", body, offset)[0]
    text = body[offset + 4:offset + 4 + length - 1].decode(errors="replace")
    return text, offset + 4 + length + (-length % 4)


def finish_startup(tokens):
    """Tell the desktop that the launches with these tokens have finished
    starting. Returns True if the message was sent."""
    tokens = [token for token in dict.fromkeys(tokens) if token]
    if not tokens:
        return False
    try:
        connection = _Connection()
    except OSError:
        return False
    try:
        # Ask which features the desktop offers, looking for gtk_shell1.
        connection.send(_message(DISPLAY_ID, 1,
                                 struct.pack("=I", REGISTRY_ID)))
        found = {}

        def on_event(object_id, opcode, body):
            if object_id == REGISTRY_ID and opcode == 0:     # "global"
                name = struct.unpack_from("=I", body)[0]
                interface, offset = _read_string(body, 4)
                if interface == "gtk_shell1":
                    found["name"] = name

        connection.round_trip(on_event)
        if "name" not in found:
            return False
        # Bind version 1 of gtk_shell1, then send set_startup_id for each
        # launch token.
        shell = connection.new_id()
        connection.send(_message(
            REGISTRY_ID, 0, struct.pack("=I", found["name"])
            + _string("gtk_shell1") + struct.pack("=II", 1, shell)))
        for token in tokens:
            connection.send(_message(shell, 1, _string(token)))
        connection.round_trip()
        return True
    except (OSError, ValueError, struct.error):
        return False
    finally:
        connection.close()
