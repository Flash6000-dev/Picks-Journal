"""Regenerates the MADE-UP demo prices in demo/prices/. Fictional symbols, random-walk numbers, no real market data.

Run from the project folder:  python demo/make_demo_data.py
The result is deterministic (fixed seeds), so the shipped files never change unless you change this script.
"""

import csv
import random
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from picks_journal.trading_calendar import TradingCalendar, read_holidays  # noqa: E402

SESSIONS = 400
START = date(2024, 1, 2)

# symbol: (seed, starting price, daily drift, daily wobble, last session index or None)
SERIES = {
    "BENCHMARK": (1, 1000.0, 0.0003, 0.005, None),
    "DEMOCO": (11, 120.0, 0.0003, 0.0065, None),
    "SAMPLEIND": (12, 60.0, 0.0002, 0.006, None),
    "EXAMPLEWORKS": (13, 300.0, 0.0003, 0.007, None),
    "TESTMILLS": (14, 45.0, 0.0003, 0.0065, None),
    "GHOSTCO": (15, 80.0, 0.0002, 0.007, 150),  # stops trading part-way: the report freezes and flags it
}


def sessions() -> list[date]:
    calendar = TradingCalendar(frozenset(read_holidays(HERE / "holidays.txt")))
    days, day = [], START
    while len(days) < SESSIONS:
        if calendar.is_trading_day(day):
            days.append(day)
        day += timedelta(days=1)
    return days


def main() -> None:
    days = sessions()
    out = HERE / "prices"
    out.mkdir(exist_ok=True)
    for name, (seed, price, drift, wobble, last) in SERIES.items():
        rng = random.Random(seed)
        rows = []
        for index, day in enumerate(days):
            if last is not None and index > last:
                break
            rows.append((day.isoformat(), f"{price:.2f}"))
            price = max(1.0, price * (1 + rng.gauss(drift, wobble)))
        file = "benchmark.csv" if name == "BENCHMARK" else f"{name}.csv"
        with (out / file).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(["date", "close"])
            writer.writerows(rows)
        print(f"{file}: {len(rows)} rows")


if __name__ == "__main__":
    main()
