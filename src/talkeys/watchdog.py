"""The session's one microphone capture: tells speech from everything else
(to auto-stop) and feeds every chunk on to the dictation.

Runs as a background thread inside the indicator process, so the
auto-stop callback is a plain in-process function call (see
indicator.py), not IPC back to the toggle command.
"""
import subprocess
import threading
import time
from collections.abc import Callable

from . import stt

SAMPLE_RATE = 16000
CHUNK_SECONDS = 0.2
CHUNK_BYTES = int(SAMPLE_RATE * CHUNK_SECONDS) * 2  # 16-bit mono
SILENCE_SECONDS = 10.0
# A session forgotten next to a TV or a conversation never goes silent and
# would paste other people's speech for hours; end it after this long.
MAX_SESSION_SECONDS = 120.0


class SilenceWatchdog(threading.Thread):
    """Captures the microphone, hands every chunk to `on_chunk` (with
    whether it was silent), and calls `on_auto_stop` once real silence has
    lasted `SILENCE_SECONDS` or the session has run `MAX_SESSION_SECONDS`.

    Call `.start()` to begin monitoring, `.stop()` to end it early (e.g.
    because the user pressed the toggle hotkey themselves).
    """

    def __init__(
        self,
        on_auto_stop: Callable[[], None],
        on_chunk: Callable[[bytes, bool], None] = lambda _chunk, _silent: None,
    ):
        super().__init__(daemon=True)
        self._on_auto_stop = on_auto_stop
        self._on_chunk = on_chunk
        self._process: subprocess.Popen | None = None

    def run(self) -> None:
        self._process = subprocess.Popen(
            [
                "parec", "--raw", "--format=s16le", f"--rate={SAMPLE_RATE}", "--channels=1",
                "--latency-msec=100",  # the default delivers audio in 2 s bursts
            ],
            stdout=subprocess.PIPE,
        )
        try:
            self._monitor_until_silent_or_stopped()
        finally:
            self._process.terminate()

    def stop(self) -> None:
        if self._process is not None:
            self._process.terminate()

    def _monitor_until_silent_or_stopped(self) -> None:
        # Only ever called from run(), right after self._process is set up
        # with stdout=PIPE, so both are always present here.
        assert self._process is not None
        assert self._process.stdout is not None
        microphone = self._process.stdout

        # Loaded after `parec` has started: its pipe keeps what is said meanwhile.
        is_speech = stt.load_speech_detector()
        silent_since = None
        session_start = time.monotonic()
        while True:
            data = microphone.read(CHUNK_BYTES)
            if not data:
                return  # `parec` exited — most likely `.stop()` was called.

            now = time.monotonic()
            silent = not is_speech(data)
            self._on_chunk(data, silent)
            if now - session_start >= MAX_SESSION_SECONDS:
                self._on_auto_stop()
                return
            if silent:
                if silent_since is None:
                    silent_since = now
                elif now - silent_since >= SILENCE_SECONDS:
                    self._on_auto_stop()
                    return
            else:
                silent_since = None
