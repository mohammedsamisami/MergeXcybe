"""Open a web link (a framework PDF, a resource page) from the dashboard.

Deliberately small and strict, in the same spirit as the rest of the TUI ("only registered
things run, there is no free-form shell"):

* only absolute http(s) URLs are accepted - never ``file:``, ``javascript:`` or anything else;
* the program is always ``xdg-open`` and the URL is a single argv element, never a shell string;
* with no graphical display (SSH, a bare tty, ``sudo`` that dropped DISPLAY) nothing is launched,
  because a text-mode browser would take over the dashboard's own terminal. The caller shows
  the URL instead so it can be copied by hand.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading

from ..core.library import is_web_url
from .launcher import has_display

START_CHECK_SECONDS = 3.0


def open_in_browser(url: str, env=None, timeout: float = START_CHECK_SECONDS) -> tuple[bool, str]:
    """Ask the desktop to open ``url``. Returns ``(ok, detail)``; never raises.

    ``xdg-open`` normally returns quickly, so a non-zero exit inside ``timeout`` is reported as a
    failure. If it is still running after ``timeout`` (some setups keep the opener alive while the
    browser starts) that counts as success, and the process is reaped in the background.
    """
    env = dict(os.environ if env is None else env)
    if not is_web_url(url):
        return False, "Refusing to open anything that is not an http(s) link"
    if not has_display(env):
        return False, "No graphical display (DISPLAY / WAYLAND_DISPLAY is not set)"
    opener = shutil.which("xdg-open", path=env.get("PATH"))
    if opener is None:
        return False, "xdg-open is not installed (sudo apt install xdg-utils)"
    try:
        proc = subprocess.Popen(
            [opener, url],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,  # closing or Ctrl-C-ing the dashboard must not kill the browser
        )
    except OSError as exc:
        return False, f"Could not start xdg-open: {exc}"
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        threading.Thread(target=proc.wait, daemon=True).start()  # reap it later; no zombie
        return True, "xdg-open"
    if code == 0:
        return True, "xdg-open"
    return False, f"xdg-open exited with status {code}"
