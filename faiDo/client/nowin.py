"""Import first in long-running processes: on Windows every child process (docker, tasklist, python ...)
gets CREATE_NO_WINDOW unless the caller sets its own creationflags.  Without this, children of the detached
daemon (hpd has no console) would open an extra console window."""
import os
import subprocess

if os.name == "nt" and not getattr(subprocess, "_hp_nowin", False):
    _CREATE_NO_WINDOW = 0x08000000
    _orig_init = subprocess.Popen.__init__

    def _init(self, *a, **k):
        if not k.get("creationflags"):
            k["creationflags"] = _CREATE_NO_WINDOW
        _orig_init(self, *a, **k)

    subprocess.Popen.__init__ = _init
    subprocess._hp_nowin = True
