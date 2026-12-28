"""How the recording overlay looks: coloured hills roll along the floor of a
dark card and rise with the voice; the draft text sits above them. The hills
stay grey until the speech model has loaded. A close button sits in the
corner and shows the hotkey while the mouse is over it. Only drawing lives here; the
window and the session are in indicator.py."""
import math

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo

Color = tuple[float, float, float]

GREY: Color = (0.60, 0.62, 0.65)
# Coral, amber, mint, azure, left to right.
COLORS: tuple[Color, ...] = (
    (0.98, 0.40, 0.36), (1.0, 0.74, 0.32), (0.30, 0.82, 0.66), (0.24, 0.60, 0.96),
)
COLOR_STOPS = (0.0, 0.34, 0.67, 1.0)
# Back to front: opacity, spatial frequency per px, speed, phase shift, height.
HILLS = (
    (0.34, 0.026, 1.1, 0.0, 1.0), (0.50, 0.033, -1.5, 2.1, 0.80), (0.92, 0.029, 2.0, 4.0, 0.56),
)
IDLE_WIDTH = 250
WAVE_HEIGHT = 44
MAX_TEXT_WIDTH = 552
MAX_TEXT_CHARS = 160  # about two lines; older words are dropped
TEXT_LEFT, TEXT_RIGHT = 20, 44  # the close button sits right of the text
BUTTON_SIZE = 28
# Loudness (dB below full scale) drawn as a flat and as a full wave: from
# quiet speech on a laptop microphone to loud speech close to it.
QUIET_DB, LOUD_DB = -54.0, -18.0


def voice_level(rms: float) -> float:
    """Loudness of 16-bit audio as a wave height, 0 to 1."""
    db = 20 * math.log10(max(rms, 1.0) / 32768)
    return min(1.0, max(0.0, (db - QUIET_DB) / (LOUD_DB - QUIET_DB)))


class Wave:
    """Draws one frame per `draw` call and carries the motion between them."""

    def __init__(self, hint: str = "") -> None:
        self._hint = hint  # the hotkey, shown over the hovered close button
        self._hover = 0.0
        # x, y, width, height of the close button in the last frame.
        self.button = (0, 0, 0, 0)
        self._time: float | None = None
        self._level = self._voice = self._phase = 0.0
        self._loading = 1.0
        self._text = ""
        self._new_layout: Pango.Layout | None = None
        self._layout: Pango.Layout | None = None  # the one on screen
        self._text_width = self._text_height = self._text_alpha = 0.0

    def draw(
        self,
        cr,
        width: float,
        height: float,
        now: float,
        level: float,
        text: str,
        loading: bool,
        hover: bool = False,
    ) -> None:
        # The draft waits while the mouse is on the button, or the card would
        # resize and move the button away from under it.
        self._advance(now, level, self._text if hover else text, loading, hover)
        card_width = max(IDLE_WIDTH, self._text_width + TEXT_LEFT + TEXT_RIGHT)
        card_height = WAVE_HEIGHT + self._text_height + min(4, self._text_height / 4)
        x, y = (width - card_width) / 2, height - 5 - card_height
        _draw_card(cr, x, y, card_width, card_height)
        cr.save()
        _rounded_box(cr, x + 1, y + 1, card_width - 2, card_height - 2, 17)
        cr.clip()
        self._draw_hills(cr, x, y + card_height - 1, card_width, now)
        cr.restore()
        if self._layout is not None:
            cr.set_source_rgba(0.98, 0.98, 0.97, self._text_alpha)
            cr.move_to(x + TEXT_LEFT, y + 8)
            PangoCairo.show_layout(cr, self._layout)
        self.button = (round(x + card_width) - 36, round(y) + 8, BUTTON_SIZE, BUTTON_SIZE)
        self._draw_button(cr)
        if self._hint and self._hover > 0.01:
            _draw_hint(cr, self._hint, x + card_width, y - 6, self._hover)

    def _advance(self, now: float, level: float, text: str, loading: bool, hover: bool) -> None:
        elapsed = now - self._time if self._time is not None else 0.0
        self._time = now

        def ease(value: float, target: float, seconds: float) -> float:
            return value + (target - value) * (1 - math.exp(-elapsed / seconds))

        # Two stages turn the microphone's 0.2 s steps into a smooth curve.
        self._level = ease(self._level, level, 0.05 if level > self._level else 0.26)
        self._voice = ease(self._voice, min(1.0, self._level * 1.35), 0.05)
        self._phase += elapsed * (1 + 1.6 * self._voice)  # flows faster while speaking
        self._loading = ease(self._loading, float(loading), 0.18)
        self._hover = ease(self._hover, float(hover), 0.05)

        if text != self._text:
            self._text = text
            self._new_layout = _layout(text) if text else None
        if self._new_layout is not None:
            text_width, text_height = self._new_layout.get_pixel_size()
            if self._layout is not None:  # keep room for the words still on screen
                old_width, old_height = self._layout.get_pixel_size()
                text_width, text_height = max(text_width, old_width), max(text_height, old_height)
            self._text_width = ease(self._text_width, text_width, 0.04)
            self._text_height = ease(self._text_height, text_height, 0.04)
            # New words appear once the card is wide enough, so none is cut off.
            if self._text_width > text_width - 6 and self._text_height > text_height - 3:
                self._layout = self._new_layout
        elif self._text_alpha < 0.05:  # the words fade first, then the card closes
            self._layout = None
            self._text_width = ease(self._text_width, 0, 0.09)
            self._text_height = ease(self._text_height, 0, 0.09)
        self._text_alpha = ease(self._text_alpha, float(bool(text and self._layout)), 0.05)

    def _draw_button(self, cr) -> None:
        left, top, size, _size = self.button
        x, y, arm = left + size / 2, top + size / 2, 3.8
        cr.new_sub_path()
        cr.arc(x, y, 10.5, 0, 2 * math.pi)
        cr.set_source_rgba(1, 1, 1, 0.08 + 0.16 * self._hover)
        cr.fill()
        cr.move_to(x - arm, y - arm)
        cr.line_to(x + arm, y + arm)
        cr.move_to(x + arm, y - arm)
        cr.line_to(x - arm, y + arm)
        cr.set_source_rgba(1, 1, 1, 0.60 + 0.40 * self._hover)
        cr.set_line_width(1.6)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.stroke()

    def _draw_hills(self, cr, x: float, floor: float, width: float, now: float) -> None:
        drift = 0.07 * math.sin(self._phase * 0.7)
        points = max(36, int(width / 10))
        for opacity, frequency, speed, shift, size in HILLS:
            cr.move_to(x, floor)
            for index in range(points + 1):
                fraction = index / points
                # Measured from the centre, so the hills stay put while the card widens.
                angle = (fraction - 0.5) * width * frequency - self._phase * speed + shift
                roll = 0.5 + 0.34 * math.sin(angle)
                roll += 0.16 * math.sin(angle * 1.9 + self._phase + shift)
                rise = 13 + 27 * self._voice * (0.35 + 0.65 * math.sin(math.pi * fraction))
                # While the model loads, one soft bump glides from side to side.
                distance = (fraction - 0.5 - 0.4 * math.sin(now * 2.3)) / 0.10
                glide = 9 * self._loading * math.exp(-(distance**2))
                cr.line_to(x + fraction * width, floor - size * (rise * roll + glide) - 1.5)
            cr.line_to(x + width, floor)
            cr.close_path()
            gradient = cairo.LinearGradient(x, 0, x + width, 0)
            for stop, color in zip(COLOR_STOPS, COLORS):
                shade = [part + (grey - part) * self._loading for part, grey in zip(color, GREY)]
                offset = stop + drift if 0 < stop < 1 else stop
                gradient.add_color_stop_rgba(offset, shade[0], shade[1], shade[2], opacity)
            cr.set_source(gradient)
            cr.fill()


def _layout(text: str) -> Pango.Layout:
    """`text` in at most two lines; the oldest words are dropped."""
    layout = Pango.Layout.new(PangoCairo.FontMap.get_default().create_context())
    layout.set_font_description(Pango.FontDescription.from_string("Sans 13"))
    layout.set_width(MAX_TEXT_WIDTH * Pango.SCALE)
    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    shown = text if len(text) <= MAX_TEXT_CHARS else "…" + text[-MAX_TEXT_CHARS:]
    layout.set_text(shown, -1)
    while layout.get_line_count() > 2:
        _oldest, _space, rest = shown.partition(" ")
        shown = "…" + (rest or shown[8:])
        layout.set_text(shown, -1)
    return layout


def _draw_hint(cr, text: str, right: float, bottom: float, opacity: float) -> None:
    """A small label whose bottom right corner is at `right`, `bottom`."""
    layout = PangoCairo.create_layout(cr)
    layout.set_font_description(Pango.FontDescription.from_string("Sans 10"))
    layout.set_text(text, -1)
    text_width, text_height = layout.get_pixel_size()
    width, height = text_width + 18, text_height + 6
    _rounded_box(cr, right - width, bottom - height, width, height, 8)
    cr.set_source_rgba(0.075, 0.085, 0.115, 0.95 * opacity)
    cr.fill_preserve()
    cr.set_source_rgba(1, 1, 1, 0.20 * opacity)
    cr.set_line_width(1)
    cr.stroke()
    cr.set_source_rgba(0.98, 0.98, 0.97, opacity)
    cr.move_to(right - width + 9, bottom - height + 3)
    PangoCairo.show_layout(cr, layout)


def _rounded_box(cr, x: float, y: float, width: float, height: float, radius: float) -> None:
    cr.new_sub_path()
    cr.arc(x + width - radius, y + radius, radius, -math.pi / 2, 0)
    cr.arc(x + width - radius, y + height - radius, radius, 0, math.pi / 2)
    cr.arc(x + radius, y + height - radius, radius, math.pi / 2, math.pi)
    cr.arc(x + radius, y + radius, radius, math.pi, 1.5 * math.pi)
    cr.close_path()


def _draw_card(cr, x: float, y: float, width: float, height: float) -> None:
    """A dark box with a soft shadow and a hairline edge."""
    for grow, opacity in ((4, 0.05), (2.5, 0.07), (1, 0.10)):
        _rounded_box(cr, x - grow, y - grow + 1, width + 2 * grow, height + 2 * grow, 18 + grow)
        cr.set_source_rgba(0, 0, 0, opacity)
        cr.fill()
    _rounded_box(cr, x, y, width, height, 18)
    cr.set_source_rgba(0.075, 0.085, 0.115, 0.95)
    cr.fill()
    _rounded_box(cr, x + 0.5, y + 0.5, width - 1, height - 1, 17.5)
    cr.set_source_rgba(1, 1, 1, 0.20)
    cr.set_line_width(1)
    cr.stroke()
