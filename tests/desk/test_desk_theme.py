"""Contrast, worked out from the colours the window really uses (WCAG 2: text 4.5, edges and marks 3)."""

import pytest

from meowth.desk import theme
from meowth.desk.theme import INK, TONES, WASH


def light(colour):
    parts = [int(colour[n:n + 2], 16) / 255 for n in (1, 3, 5)]
    r, g, b = (p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    high, low = sorted((light(a), light(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("ink", ["text", "muted", "accent", "cyan", "good", "bad", "warn"])
@pytest.mark.parametrize("ground", ["bg", "rail", "surface", "raised", "hover"])
def test_text_reads_on_every_ground(ink, ground):
    assert contrast(INK[ink], INK[ground]) >= 4.5


@pytest.mark.parametrize("name", sorted(WASH))
def test_state_labels_and_their_details_read_on_their_wash(name):
    assert contrast(TONES[name], WASH[name]) >= 4.5 and contrast(INK["muted"], WASH[name]) >= 4.5


def test_buttons_and_edges():
    for ground in ("accent", "accent_hover", "accent_press"):
        assert contrast(INK["on_accent"], INK[ground]) >= 4.5
    for ground in ("danger", "danger_hover"):
        assert contrast("#ffffff", INK[ground]) >= 4.5
    for ground in ("bg", "surface", "raised"):
        assert contrast(INK["control"], INK[ground]) >= 3


def test_the_marks_the_style_names_are_shipped(qt):
    for name in ("down", "up", "tick", "dot"):
        path = theme.art(name)[5:-2]
        assert theme.QPixmap(path).width() == 48
