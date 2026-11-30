"""Daily closing prices: CSV import and the small price files kept in the data folder.

Import format: a CSV with a header row containing `date` and `close` (any other columns are ignored, column order does not
matter). Dates are YYYY-MM-DD. Each import REPLACES the held prices for that symbol, so import the whole history each time.
"""

import csv
import math
import os
import re
from datetime import date
from pathlib import Path

BENCHMARK_FILE = "benchmark.csv"
SYMBOL_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9._&-]{0,29}$")
MAX_PROBLEMS_SHOWN = 20


class PriceImportError(ValueError):
    """The CSV could not be imported. `problems` lists each bad row in plain English; nothing is stored."""

    def __init__(self, message: str, problems: list[str] | None = None) -> None:
        super().__init__(message)
        self.problems = problems or []

    def __str__(self) -> str:
        shown = self.problems[:MAX_PROBLEMS_SHOWN]
        extra = len(self.problems) - len(shown)
        text = super().__str__()
        if shown:
            text += "\n" + "\n".join(f"  {p}" for p in shown)
        if extra > 0:
            text += f"\n  ... and {extra} more"
        return text


def clean_symbol(symbol: str) -> str:
    symbol = symbol.strip().upper()
    if not SYMBOL_PATTERN.match(symbol):
        raise ValueError(f"'{symbol}' is not a usable symbol. Use letters, digits and . _ & - only (up to 30 characters).")
    return symbol


def parse_price_csv(text: str, source: str = "the file") -> dict[date, float]:
    """Parse and validate. Raises PriceImportError listing every bad row; never returns partial data."""
    reader = csv.reader(text.lstrip("﻿").splitlines())
    header = next((row for row in reader if any(cell.strip() for cell in row)), None)
    if header is None:
        raise PriceImportError(f"{source} is empty.")
    names = [cell.strip().lower() for cell in header]
    if "date" not in names or "close" not in names:
        raise PriceImportError(f"{source}: the first row must be a header with the columns 'date' and 'close' "
                               f"(found: {', '.join(c.strip() for c in header)}).")
    date_col, close_col = names.index("date"), names.index("close")
    closes: dict[date, float] = {}
    problems: list[str] = []
    for row in reader:
        line = reader.line_num
        if not any(cell.strip() for cell in row):
            continue
        if len(row) <= max(date_col, close_col):
            problems.append(f"line {line}: the row is too short (needs date and close)")
            continue
        raw_day, raw_close = row[date_col].strip(), row[close_col].strip()
        try:
            day = date.fromisoformat(raw_day)
        except ValueError:
            problems.append(f"line {line}: '{raw_day}' is not a date (write it as YYYY-MM-DD)")
            continue
        try:
            close = float(raw_close)
        except ValueError:
            problems.append(f"line {line}: '{raw_close}' is not a number")
            continue
        if not math.isfinite(close) or close <= 0:
            problems.append(f"line {line}: the close '{raw_close}' must be a number above zero")
            continue
        if day in closes:
            problems.append(f"line {line}: {day} appears more than once")
            continue
        closes[day] = close
    if problems:
        raise PriceImportError(f"{source} has {len(problems)} bad row(s). Nothing was imported. Fix them and run it again:",
                               problems)
    if not closes:
        raise PriceImportError(f"{source} has a header but no price rows.")
    return closes


def prices_dir(data_dir: Path) -> Path:
    return data_dir / "prices"


def symbol_path(data_dir: Path, symbol: str) -> Path:
    return prices_dir(data_dir) / f"{clean_symbol(symbol)}.csv"


def benchmark_path(data_dir: Path) -> Path:
    return prices_dir(data_dir) / BENCHMARK_FILE


def write_closes(path: Path, closes: dict[date, float]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["date", "close"])
        for day in sorted(closes):
            writer.writerow([day.isoformat(), repr(closes[day])])
    os.replace(temp, path)


def read_closes(path: Path) -> dict[date, float] | None:
    """{day: close} from a held price file, or None when there is none."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        return parse_price_csv(text, str(path)) or None
    except PriceImportError:
        return None


def import_prices(csv_path: Path, destination: Path) -> dict[date, float]:
    """Validate `csv_path` and store it at `destination` (replacing what was there)."""
    try:
        text = csv_path.read_text(encoding="utf-8-sig")
    except OSError:
        raise PriceImportError(f"Cannot read {csv_path}.") from None
    closes = parse_price_csv(text, str(csv_path))
    write_closes(destination, closes)
    return closes
