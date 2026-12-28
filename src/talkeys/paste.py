"""Inserts text into the focused window through the clipboard: one paste
keystroke instead of typing every character with xdotool, which floods the
input method (ibus) with key events and can stall the whole X session."""
import os
import re
import select
import subprocess
import time
from pathlib import Path

# Terminals paste with Ctrl+Shift+V; Ctrl+V there is a control character.
TERMINAL_CLASSES = {
    "gnome-terminal",
    "gnome-terminal-server",
    "xterm",
    "uxterm",
    "urxvt",
    "konsole",
    "kitty",
    "alacritty",
    "tilix",
    "terminator",
    "xfce4-terminal",
    "mate-terminal",
    "lxterminal",
    "org.wezfurlong.wezterm",
}
# The window manager copies every new clipboard value right away; its read must
# not be taken for the target app's.
SETTLE_SECONDS = 0.2
# A busy app handles the paste keystroke late, so a phrase stays in the
# clipboard until the app has read it. Chromium apps (Electron too) read twice:
# at the keystroke and again when the page really inserts the text.
CHROMIUM_READS = 2
# shortcut: an app frozen for longer gets the wrong text; raise it if phrases
# still go missing.
READ_TIMEOUT_SECONDS = 3.0


class Paster:
    """Pastes phrases one by one; `restore` gives the user's clipboard back
    at the end of the session."""

    def __init__(self) -> None:
        self._owner: subprocess.Popen[bytes] | None = None
        self._previous: bytes | None = None
        self._text = b""
        self._deadline = 0.0
        self._reads = 0
        self._reads_expected = 1

    def paste(self, text: str) -> None:
        # shortcut: only a text clipboard is restored; an image copied before
        # dictating is lost. Save all targets with xclip -t if that matters.
        self._wait_until_read()
        old_owner = self._owner
        if not self._owns_clipboard():
            self._previous = _read_clipboard()
        self._text = text.encode()
        self._owner = _serve_clipboard(self._text)
        if old_owner is not None:
            _end(old_owner)
        while self._count_reads(SETTLE_SECONDS):
            pass
        self._reads = 0
        window = _active_window()
        self._reads_expected = CHROMIUM_READS if _is_chromium(window) else 1
        subprocess.run(["xdotool", "key", "--clearmodifiers", _paste_keys(window)], check=False)
        self._deadline = time.monotonic() + READ_TIMEOUT_SECONDS

    def restore(self) -> None:
        if self._owner is None:
            return
        self._wait_until_read()
        if self._owns_clipboard():
            # A phrase nobody read stays available for a manual paste.
            if self._previous is None or not self._reads:
                _write_clipboard(self._text)
            else:
                _write_clipboard(self._previous)
        _end(self._owner)
        self._owner = None

    def _owns_clipboard(self) -> bool:
        # xclip exits by itself once anything else is copied.
        return self._owner is not None and self._owner.poll() is None

    def _wait_until_read(self) -> None:
        while self._owns_clipboard() and self._reads < self._reads_expected:
            if not self._count_reads(max(0.0, self._deadline - time.monotonic())):
                return

    def _count_reads(self, timeout: float) -> int:
        """Waits up to `timeout` for the clipboard to be read; 0 if it wasn't."""
        assert self._owner is not None and self._owner.stderr is not None
        log = self._owner.stderr.fileno()
        if not select.select([log], [], [], timeout)[0]:
            return 0
        reads = os.read(log, 4096).count(b"\n")
        self._reads += reads
        return reads


def _serve_clipboard(data: bytes) -> subprocess.Popen[bytes]:
    # With -verbose xclip stays in the foreground and logs a line per read.
    owner = subprocess.Popen(
        ["xclip", "-verbose", "-selection", "clipboard", "-i"],
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )
    assert owner.stdin is not None and owner.stderr is not None
    owner.stdin.write(data)
    owner.stdin.close()
    for line in owner.stderr:
        if b"request number 1" in line:
            break  # it owns the clipboard now
    return owner


def _end(owner: subprocess.Popen[bytes]) -> None:
    # Replaced as the clipboard's owner, xclip exits by itself. Killing it right
    # away can make the window manager put its text back over the new one.
    try:
        owner.wait(timeout=1)
    except subprocess.TimeoutExpired:
        owner.kill()
        owner.wait()
    assert owner.stderr is not None
    owner.stderr.close()


def _read_clipboard() -> bytes | None:
    try:
        result = subprocess.run(
            ["xclip", "-selection", "clipboard", "-o"], capture_output=True, timeout=2, check=False
        )
    except subprocess.TimeoutExpired:
        return None  # the app that owns the clipboard hangs; the phrase matters more
    return result.stdout if result.returncode == 0 else None


def _write_clipboard(data: bytes) -> None:
    # xclip forks a background owner that serves the selection; the
    # foreground process exits right after reading stdin.
    subprocess.run(["xclip", "-selection", "clipboard", "-i"], input=data, timeout=2, check=True)


def _active_window() -> str:
    return subprocess.run(
        ["xdotool", "getactivewindow"], capture_output=True, text=True, check=False
    ).stdout.strip()


def _window_property(window: str, name: str) -> str:
    if not window:
        return ""
    return subprocess.run(
        ["xprop", "-id", window, name], capture_output=True, text=True, check=False
    ).stdout


def _is_chromium(window: str) -> bool:
    """Every Chromium build, Electron apps included, ships this file next to
    its executable."""
    pid = re.search(r"= (\d+)", _window_property(window, "_NET_WM_PID"))
    if pid is None:
        return False
    try:
        return Path(f"/proc/{pid[1]}/exe").resolve().with_name("chrome_100_percent.pak").exists()
    except OSError:
        return False  # the process is gone or belongs to another user


def _paste_keys(window: str) -> str:
    wm_class = _window_property(window, "WM_CLASS")
    names = {name.lower() for name in re.findall(r'"([^"]*)"', wm_class)}
    return "ctrl+shift+v" if names & TERMINAL_CLASSES else "ctrl+v"
