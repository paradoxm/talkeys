"""A borderless, click-through overlay shown while recording: a wave that
follows the voice, and above it the draft of the phrase being spoken (drawn
by wave.py). Owns the session: the microphone capture (watchdog.py) and the
dictation (dictation.py), so auto-stop is a plain in-process call, not IPC to
a separate process."""
import time
from collections.abc import Callable

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from . import audio, paste, paths, recorder, stt
from .dictation import Dictation
from .watchdog import SilenceWatchdog
from .wave import Wave, voice_level

WIDTH = 640
HEIGHT = 112
REDRAW_INTERVAL_MS = 33


class Indicator(Gtk.Window):
    def __init__(self):
        super().__init__(type=Gtk.WindowType.POPUP)
        self.set_default_size(WIDTH, HEIGHT)
        self.set_decorated(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_keep_above(True)
        self.set_accept_focus(False)
        self.set_app_paintable(True)
        self.stick()

        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            self.set_visual(visual)

        self.connect("draw", self._on_draw)
        self.connect("realize", self._on_realize)

        self._wave = Wave()
        self._level = 0.0
        self._loading = True
        self._preview = ""
        GLib.timeout_add(REDRAW_INTERVAL_MS, self._on_tick)

        lang = paths.get_lang()
        self._dictation = Dictation(
            load_transcriber=lambda: self._load_model(lang),
            paste=paste.paste,
            on_preview=lambda text: GLib.idle_add(self._set_preview, text),
        )
        self._watchdog = SilenceWatchdog(
            on_auto_stop=self._on_auto_stop, on_chunk=self._on_chunk
        )
        self._watchdog.start()

        self._move_to_bottom_center()

    def shutdown(self) -> None:
        """Ends the session: stops the microphone, then waits until the
        last phrase is recognized and pasted. Called on auto-stop and on a
        SIGTERM from the toggle command's manual stop."""
        self.hide()
        while Gtk.events_pending():
            Gtk.main_iteration()
        self._watchdog.stop()
        self._watchdog.join()
        self._dictation.finish()

    def _move_to_bottom_center(self) -> None:
        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        geometry = monitor.get_geometry()
        self.move(
            geometry.x + geometry.width // 2 - WIDTH // 2,
            geometry.y + geometry.height - HEIGHT - 60,
        )

    def _on_realize(self, *_args) -> None:
        window = self.get_window()
        # pycairo's bundled stub declares Region()'s "rectangle" argument
        # as required, but the zero-arg form (an empty region) is valid at
        # runtime — this is exactly what makes the window click-through.
        window.input_shape_combine_region(cairo.Region(), 0, 0)  # type: ignore[call-arg]

    def _on_tick(self) -> bool:
        self.queue_draw()
        return True

    def _on_auto_stop(self) -> None:
        # The watchdog calls this from its own background thread; GTK/GLib
        # calls must happen on the main thread, so hop back over via
        # `idle_add` instead of touching the window directly here.
        GLib.idle_add(self._end_session_and_quit)

    def _end_session_and_quit(self) -> bool:
        recorder.end_dictation()
        self.shutdown()
        Gtk.main_quit()
        return False

    def _load_model(self, lang: str) -> Callable[[bytes, bytes], str]:
        transcribe = stt.load(lang)
        self._loading = False
        return transcribe

    def _on_chunk(self, chunk: bytes, silent: bool) -> None:
        self._level = 0.0 if silent else voice_level(audio.rms(chunk))
        self._dictation.feed(chunk, silent)

    def _set_preview(self, text: str) -> bool:
        self._preview = text
        return False

    def _on_draw(self, _widget, cr) -> bool:
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()

        self._wave.draw(
            cr, WIDTH, HEIGHT, time.monotonic(), self._level, self._preview, self._loading
        )
        return False
