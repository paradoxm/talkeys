import cairo
import pytest

from talkeys.indicator import HEIGHT, WIDTH
from talkeys.wave import MAX_TEXT_WIDTH, Wave, _layout, voice_level


def play(wave, start=0.0, seconds=2.0, level=0.0, text="", loading=False, hover=False):
    """Draws `seconds` at 30 fps; returns the last frame's rows of pixels (BGRA)."""
    for frame in range(int(seconds * 30)):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, WIDTH, HEIGHT)
        wave.draw(cairo.Context(surface), WIDTH, HEIGHT, start + frame / 30, level, text, loading, hover)
    surface.flush()
    data, stride = bytes(surface.get_data()), surface.get_stride()
    return [data[row * stride : (row + 1) * stride] for row in range(HEIGHT)]


def colorful_pixels(rows):
    return sum(
        max(row[i : i + 3]) - min(row[i : i + 3]) > 60 for row in rows for i in range(0, len(row), 4)
    )


@pytest.mark.parametrize(("rms", "level"), [(0, 0.0), (32768, 1.0)])
def test_voice_level_stays_between_zero_and_one(rms, level):
    assert voice_level(rms) == level


def test_louder_speech_gives_a_higher_level():
    assert 0 < voice_level(300) < voice_level(2000) < 1


def test_the_hills_rise_with_the_voice():
    assert colorful_pixels(play(Wave(), level=1.0)) > 1.3 * colorful_pixels(play(Wave(), level=0.0))


def test_the_hills_are_grey_while_the_model_loads():
    assert colorful_pixels(play(Wave(), loading=True)) == 0
    assert colorful_pixels(play(Wave(), loading=False)) > 0


def test_the_card_opens_for_the_draft_and_closes_after_it():
    wave = Wave()

    top_with_text = play(wave, text="Привет, это черновик")[HEIGHT - 5 - 44 - 15]
    top_after = play(wave, start=2.0, text="")[HEIGHT - 5 - 44 - 15]

    assert any(top_with_text)
    assert not any(top_after)


def test_a_growing_draft_never_makes_the_card_leave_the_window():
    wave = Wave()
    play(wave, text="Коротко")

    rows = play(wave, start=2.0, text="очень длинный черновик фразы " * 20)

    assert not any(rows[0])
    assert not any(any(row[:4]) or any(row[-4:]) for row in rows)


@pytest.mark.parametrize("text", ["очень длинный черновик фразы " * 20, "ы" * 400])
def test_a_long_draft_keeps_its_newest_words_in_two_lines(text):
    layout = _layout(text)

    assert layout.get_line_count() <= 2
    assert layout.get_pixel_size()[0] <= MAX_TEXT_WIDTH
    assert layout.get_text().startswith("…")
    assert layout.get_text().endswith(text[-10:])


def test_the_hotkey_shows_above_the_card_only_while_the_button_is_hovered():
    wave = Wave(hint="Super+R")
    above_card = HEIGHT - 5 - 44 - 15

    assert not any(play(wave)[above_card])
    assert any(play(wave, start=2.0, hover=True)[above_card])


def test_the_button_stays_put_while_hovered_even_if_the_draft_grows():
    wave = Wave()
    play(wave)
    button = wave.button

    play(wave, start=2.0, text="Привет, это черновик подлиннее", hover=True)
    assert wave.button == button
    play(wave, start=4.0, text="Привет, это черновик подлиннее")
    assert wave.button != button
