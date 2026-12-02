"""Checking that a track's file can be reached before playing it.

A file on a network share that is switched off (or a drive that has been
unplugged) cannot be played, and trying to open it can make everything
wait while the system decides the server is not answering. So before a
track is played, its file is looked at on a separate thread:

* A file that answers straight away (any local file) plays at once.
* A slow one is waited for in the background, so the window never
  freezes, and is skipped if there is no answer after GIVE_UP seconds.
* A music folder that did not answer is remembered as offline for a
  little while, so the tracks after it are skipped without waiting again.
"""

import os
import threading
import time

from gi.repository import GLib

QUICK_WAIT = 0.05      # seconds to wait before carrying on in the background
GIVE_UP = 3.0          # seconds before a slow file counts as unreachable
OFFLINE_MEMORY = 30    # seconds a folder that did not answer stays offline


class Reachability:
    """'get_folders()' returns the music folders, so a file's folder can be
    remembered as offline as a whole."""

    def __init__(self, get_folders):
        self._get_folders = get_folders
        self._offline = {}       # folder (ending in /) -> when found offline

    def _root(self, path):
        for folder in self._get_folders() or []:
            prefix = folder.rstrip("/") + "/"
            if path.startswith(prefix):
                return prefix
        return os.path.dirname(path).rstrip("/") + "/"

    def known_offline(self, path):
        when = self._offline.get(self._root(path))
        return when is not None and time.monotonic() - when < OFFLINE_MEMORY

    def _record(self, path, answer):
        root = self._root(path)
        if answer.get("ok"):
            self._offline.pop(root, None)
        elif not answer.get("root_ok"):
            # The folder itself did not answer (or has gone): not just one
            # missing file.
            self._offline[root] = time.monotonic()

    def _start_look(self, path, answer, on_done=None):
        root = self._root(path)

        def look():
            try:
                os.stat(path)
                ok, root_ok = True, True
            except OSError:
                ok = False
                try:
                    root_ok = bool(os.listdir(root))
                except OSError:
                    root_ok = False
            # "ok" last: its presence means the answer is complete.
            answer["root_ok"] = root_ok
            answer["ok"] = ok
            if on_done:
                GLib.idle_add(on_done)
        worker = threading.Thread(target=look, daemon=True)
        worker.start()
        return worker

    def check(self, path, callback, waiting=None):
        """Call 'callback(ok)' once: straight away if the answer is quick
        (or the folder is already known to be offline), otherwise from the
        main loop when the file answers or GIVE_UP seconds pass. 'waiting()'
        is called if the answer is not quick."""
        if self.known_offline(path):
            callback(False)
            return
        answer, state = {}, {"done": False}

        def finish(ok=None):
            if state["done"]:
                return False
            state["done"] = True
            if ok is None:
                ok = bool(answer.get("ok"))
                self._record(path, answer)
            else:
                # Gave up waiting: count the whole folder as offline.
                self._record(path, {"ok": False, "root_ok": False})
            callback(ok)
            return False

        worker = self._start_look(path, answer, on_done=finish)
        worker.join(QUICK_WAIT)
        if "ok" in answer:
            finish()
            return
        if waiting:
            waiting()
        GLib.timeout_add(int(GIVE_UP * 1000), lambda: finish(False))

    def quick(self, path, wait=0.3):
        """For lining up the next track (which has to be decided quickly):
        True if the file answers within 'wait' seconds, otherwise False."""
        if self.known_offline(path):
            return False
        answer = {}
        self._start_look(path, answer).join(wait)
        if "ok" not in answer:
            return False
        self._record(path, answer)
        return answer["ok"]
