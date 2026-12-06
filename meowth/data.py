"""Price history: the bundled month-end closes, plus the latest quotes cached in the home folder.

The bundled file `meowth/data/monthly_closes.csv` is the only data the backtest and the offline
CLI use. It is a frozen sample and is never extended: with a broker connection the months the
signal needs are read from the broker in one consistent basis instead (see app.HistorySource).
A running Meowth with a connection caches the latest quotes in `<home>/data/quotes.json`.
Nothing here touches the network.
"""

from __future__ import annotations

import csv
import logging
import math
from pathlib import Path
from typing import Iterable

from .util import atomic_write_json, read_json, utc_now_iso

log = logging.getLogger(__name__)

BUNDLED_CSV = Path(__file__).resolve().parent / "data" / "monthly_closes.csv"
QUOTES_JSON = "quotes.json"
CASH_PROXY = "SHY"


class PriceError(RuntimeError):
    """A price that is needed could not be read."""


def _parse_cell(cell: str | None) -> float | None:
    if cell is None or not cell.strip():
        return None
    try:
        value = float(cell)
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def read_monthly_csv(path: Path) -> tuple[list[str], dict[str, list[float | None]]]:
    """(dates, {symbol: closes}) from a monthly closes CSV; an empty or bad cell is None."""
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or reader.fieldnames[0] != "date":
            raise PriceError(f"{path} must start with a 'date' column")
        symbols = [name for name in reader.fieldnames[1:] if name]
        dates: list[str] = []
        columns: dict[str, list[float | None]] = {symbol: [] for symbol in symbols}
        for row in reader:
            day = (row.get("date") or "").strip()
            if not day:
                continue
            dates.append(day)
            for symbol in symbols:
                columns[symbol].append(_parse_cell(row.get(symbol)))
    order = sorted(range(len(dates)), key=dates.__getitem__)
    return [dates[i] for i in order], {symbol: [values[i] for i in order] for symbol, values in columns.items()}


class PriceBook:
    """Month-end closes from the bundled file, and the latest quotes cached in the home folder."""

    def __init__(self, home: Path | None = None, bundled_csv: Path = BUNDLED_CSV) -> None:
        self.home = Path(home) if home is not None else None
        self.bundled_csv = Path(bundled_csv)
        self._table: tuple[list[str], dict[str, list[float | None]]] | None = None

    # ------------------------------------------------------------------ files

    @property
    def _quotes_path(self) -> Path | None:
        return self.home / "data" / QUOTES_JSON if self.home is not None else None

    def reload(self) -> None:
        self._table = None

    def _load(self) -> tuple[list[str], dict[str, list[float | None]]]:
        if self._table is not None:
            return self._table
        try:
            dates, columns = read_monthly_csv(self.bundled_csv)
        except OSError as exc:
            raise PriceError(f"bundled price history cannot be read: {exc}") from exc
        self._table = (dates, columns)
        return self._table

    # ------------------------------------------------------------------ month-end closes

    def dates(self) -> list[str]:
        return list(self._load()[0])

    def last_month(self) -> str:
        """YYYY-MM of the newest month-end row."""
        dates = self._load()[0]
        if not dates:
            raise PriceError("price history is empty")
        return dates[-1][:7]

    def symbols(self) -> list[str]:
        return list(self._load()[1])

    def month_end_closes(self, symbols: Iterable[str] | None = None) -> dict[str, list[float]]:
        """Closes per symbol, oldest first, starting at the fund's first month.

        A gap after the first close is kept as NaN so the strategy ignores that symbol.
        """
        _dates, columns = self._load()
        wanted = list(columns) if symbols is None else [symbol for symbol in symbols if symbol in columns]
        result: dict[str, list[float]] = {}
        for symbol in wanted:
            values = columns[symbol]
            start = next((i for i, value in enumerate(values) if value is not None), None)
            if start is None:
                continue
            result[symbol] = [value if value is not None else math.nan for value in values[start:]]
        return result

    # ------------------------------------------------------------------ quotes

    def save_quotes(self, prices: dict[str, float], ts: str | None = None) -> None:
        """Remember the latest quotes read from the broker connection."""
        path = self._quotes_path
        if path is None:
            raise PriceError("no home folder: quotes cannot be cached")
        clean = {
            symbol: float(price)
            for symbol, price in prices.items()
            if isinstance(price, (int, float)) and not isinstance(price, bool) and math.isfinite(price) and price > 0
        }
        stored = read_json(path, {}) or {}
        merged = dict(stored.get("prices", {})) if isinstance(stored, dict) else {}
        merged.update(clean)
        atomic_write_json(path, {"ts": ts or utc_now_iso(), "prices": merged})

    def cached_quotes(self) -> tuple[str | None, dict[str, float]]:
        """(timestamp, prices) of the cached quotes; (None, {}) when there are none."""
        path = self._quotes_path
        if path is None or not path.is_file():
            return None, {}
        stored = read_json(path, {})
        if not isinstance(stored, dict) or not isinstance(stored.get("prices"), dict):
            return None, {}
        prices = {
            str(symbol): float(price)
            for symbol, price in stored["prices"].items()
            if isinstance(price, (int, float)) and not isinstance(price, bool) and math.isfinite(price) and price > 0
        }
        return stored.get("ts") if isinstance(stored.get("ts"), str) else None, prices

    def quote(self, symbol: str) -> float:
        """Latest price: a cached quote newer than the last month-end row, else that row's close."""
        dates, columns = self._load()
        ts, prices = self.cached_quotes()
        if symbol in prices and ts is not None and dates and ts[:10] > dates[-1]:
            return prices[symbol]
        values = columns.get(symbol)
        if not values or values[-1] is None:
            if symbol in prices:
                return prices[symbol]
            raise PriceError(f"no price for {symbol}")
        return float(values[-1])
