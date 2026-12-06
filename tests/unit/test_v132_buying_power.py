"""1.3.2: Robinhood's real get_portfolio answer holds buying_power as an object, not a number.

Shape seen on 2026-11-19 (names and types only): {"data": {"cash": "..", "buying_power": {"buying_power": "..",
"unleveraged_buying_power": "..", "display_currency": ".."}, ...}, "guide": ".."}.
"""

from __future__ import annotations

import pytest

from meowth.broker import ShapeError, parse_buying_power


def real(inner):
    return {"data": {"total_value": "300.00", "cash": "300.00", "currency": "USD", "buying_power": inner,
                     "crypto_buying_power": {"buying_power": "999.00"}}, "guide": "text"}


def test_the_real_shape_is_read_and_the_cash_only_figure_wins():
    answer = real({"buying_power": "600.00", "unleveraged_buying_power": "300.00", "display_currency": "USD"})
    assert parse_buying_power(answer) == 300.0          # never the borrowed (leveraged) figure
    assert parse_buying_power(real({"buying_power": "300.00", "unleveraged_buying_power": "300.00"})) == 300.0
    assert parse_buying_power(real({"buying_power": "120.50"})) == 120.5
    assert parse_buying_power(real({"unleveraged_buying_power": "80"})) == 80.0
    assert parse_buying_power(real({"buying_power": "100", "unleveraged_buying_power": "250"})) == 100.0  # the lower one


def test_the_older_shapes_still_work():
    assert parse_buying_power({"buying_power": "150.25"}) == 150.25
    assert parse_buying_power({"data": {"buying_power": 75}}) == 75.0
    assert parse_buying_power({"buying_power": {"amount": "40.00", "currency_code": "USD"}}) == 40.0


@pytest.mark.parametrize("inner", [
    {}, {"display_currency": "USD"}, {"buying_power": None}, {"buying_power": "n/a"}, {"buying_power": "-5"},
    {"buying_power": "300", "unleveraged_buying_power": "oops"},   # one unreadable figure spoils the answer
    {"buying_power": {"deeper": "1"}}, {"buying_power": True}, [], "text", None,
])
def test_an_unreadable_object_is_refused_not_guessed(inner):
    with pytest.raises(ShapeError):
        parse_buying_power(real(inner))


def test_crypto_buying_power_is_never_taken_for_the_stock_figure():
    with pytest.raises(ShapeError):
        parse_buying_power({"data": {"crypto_buying_power": {"buying_power": "999.00"}}})
