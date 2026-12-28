import io
import os
import subprocess
import threading
from unittest.mock import MagicMock

import pytest

from talkeys import paste
from talkeys.paste import Paster


class FakeX:
    """Stands in for xclip/xdotool/xprop: a clipboard and a focused window."""

    def __init__(self, clipboard=b"old", wm_class='"gnome-text-editor", "Gnome-text-editor"'):
        self.clipboard = clipboard
        self.wm_class = wm_class
        self.keys: list[str] = []
        self.inserted: list[bytes | None] = []
        self.reads = 1
        self.wm_pid = "_NET_WM_PID:  not found.\n"
        self.pending = 0
        self.user_copies: bytes | None = None

    def run(self, command, input=None, **_kwargs):
        tool = command[0]
        if tool == "xclip" and "-o" in command:
            if self.clipboard is None:
                return MagicMock(returncode=1, stdout=b"")
            return MagicMock(returncode=0, stdout=self.clipboard)
        if tool == "xclip":
            self.clipboard = input
            return MagicMock(returncode=0)
        if command[:2] == ["xdotool", "getactivewindow"]:
            return MagicMock(returncode=0, stdout="123\n")
        if tool == "xprop":
            if command[-1] == "_NET_WM_PID":
                return MagicMock(returncode=0, stdout=self.wm_pid)
            return MagicMock(returncode=0, stdout=f"WM_CLASS(STRING) = {self.wm_class}\n")
        if command[:2] == ["xdotool", "key"]:
            self.keys.append(command[-1])
            if self.user_copies is not None:
                self.clipboard = self.user_copies
                self.owner.poll.return_value = 0
            else:
                self.pending = self.reads
                self.app_reads()
            return MagicMock(returncode=0)
        raise AssertionError(f"unexpected command {command}")

    def app_reads(self):
        """The app reads the clipboard `reads` times; the last read is what it inserts."""
        if self.pending:
            self.inserted.append(self.clipboard)
            os.write(self.log, b"  Waiting for selection request number 3\n" * self.pending)
            self.pending = 0

    def popen(self, _command, **_kwargs):
        """The xclip that serves a phrase; the window manager reads it at once."""
        read_end, self.log = os.pipe()
        os.write(self.log, b"Connected\n  Waiting for selection request number 1\n")
        os.write(self.log, b"  Waiting for selection request number 2\n")
        self.owner = MagicMock(stderr=io.FileIO(read_end))
        self.owner.poll.return_value = None
        self.owner.stdin.write.side_effect = lambda data: setattr(self, "clipboard", data)
        return self.owner


@pytest.fixture
def fake_x(monkeypatch):
    fake = FakeX()
    monkeypatch.setattr(subprocess, "run", fake.run)
    monkeypatch.setattr(subprocess, "Popen", fake.popen)
    monkeypatch.setattr(paste, "SETTLE_SECONDS", 0.01)
    monkeypatch.setattr(paste, "READ_TIMEOUT_SECONDS", 0.05)
    return fake


def paste_all(*phrases):
    paster = Paster()
    for phrase in phrases:
        paster.paste(phrase)
    paster.restore()


def test_pastes_the_text_through_the_clipboard(fake_x):
    paste_all("Привет, мир.")

    assert fake_x.inserted == ["Привет, мир.".encode()]
    assert fake_x.keys == ["ctrl+v"]


def test_restores_the_previous_clipboard(fake_x):
    paste_all("Привет")

    assert fake_x.clipboard == b"old"


def test_an_empty_or_non_text_clipboard_is_left_with_the_pasted_text(fake_x):
    fake_x.clipboard = None

    paste_all("Привет")

    assert fake_x.clipboard == "Привет".encode()


def test_the_next_phrase_waits_until_a_busy_app_has_read_the_last_one(monkeypatch, fake_x):
    monkeypatch.setattr(paste, "READ_TIMEOUT_SECONDS", 5)
    monkeypatch.setattr(paste, "_is_chromium", lambda _window: True)
    key = fake_x.run

    def run(command, **kwargs):
        if command[:2] == ["xdotool", "key"]:
            fake_x.pending = 2
            threading.Timer(0.1, fake_x.app_reads).start()
            return MagicMock(returncode=0)
        return key(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)

    paste_all("раз", " два")

    assert fake_x.inserted == ["раз".encode(), " два".encode()]
    assert fake_x.clipboard == b"old"


def test_an_app_that_reads_once_is_not_waited_for_any_longer(monkeypatch, fake_x):
    monkeypatch.setattr(paste, "READ_TIMEOUT_SECONDS", 60)

    paste_all("раз", " два")  # would hang for a minute otherwise

    assert fake_x.inserted == ["раз".encode(), " два".encode()]
    assert fake_x.clipboard == b"old"


def test_chromium_apps_are_known_by_the_file_next_to_their_executable(monkeypatch, tmp_path, fake_x):
    (tmp_path / "chrome_100_percent.pak").touch()
    monkeypatch.setattr(paste.Path, "resolve", lambda _path: tmp_path / "chrome")

    assert not paste._is_chromium("123")  # no process id on the window
    fake_x.wm_pid = "_NET_WM_PID(CARDINAL) = 42\n"
    assert paste._is_chromium("123")
    (tmp_path / "chrome_100_percent.pak").unlink()
    assert not paste._is_chromium("123")


def test_an_unreadable_process_is_not_taken_for_chromium(monkeypatch, fake_x):
    fake_x.wm_pid = "_NET_WM_PID(CARDINAL) = 42\n"
    monkeypatch.setattr(paste.Path, "resolve", MagicMock(side_effect=PermissionError))

    assert not paste._is_chromium("123")


def test_a_session_without_phrases_leaves_the_clipboard_alone(fake_x):
    paste_all()

    assert fake_x.clipboard == b"old"


def test_an_xclip_that_does_not_exit_is_killed(fake_x):
    paster = Paster()
    paster.paste("Привет")
    fake_x.owner.wait.side_effect = [subprocess.TimeoutExpired("xclip", 1), 0]

    paster.restore()

    fake_x.owner.kill.assert_called_once()


def test_a_phrase_nobody_read_stays_in_the_clipboard(fake_x):
    fake_x.reads = 0

    paste_all("Привет")

    assert fake_x.clipboard == "Привет".encode()


def test_something_the_user_copied_meanwhile_is_kept(fake_x):
    fake_x.user_copies = b"new"

    paste_all("Привет")

    assert fake_x.clipboard == b"new"


def test_a_hung_clipboard_owner_does_not_lose_the_phrase(monkeypatch, fake_x):
    real_run = fake_x.run

    def run(command, **kwargs):
        if command[0] == "xclip" and "-o" in command:
            raise subprocess.TimeoutExpired(command, 2)
        return real_run(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)

    paste_all("Привет")

    assert fake_x.inserted == ["Привет".encode()]


def test_terminals_get_ctrl_shift_v(fake_x):
    fake_x.wm_class = '"gnome-terminal-server", "Gnome-terminal"'

    paste_all("ls")

    assert fake_x.keys == ["ctrl+shift+v"]


def test_no_focused_window_falls_back_to_ctrl_v(monkeypatch, fake_x):
    real_run = fake_x.run

    def run(command, **kwargs):
        if command[:2] == ["xdotool", "getactivewindow"]:
            return MagicMock(returncode=1, stdout="")
        return real_run(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)

    paste_all("Привет")

    assert fake_x.keys == ["ctrl+v"]
