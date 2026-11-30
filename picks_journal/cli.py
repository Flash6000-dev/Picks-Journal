"""python -m picks_journal [options] <command>

  add SYMBOL --by LABEL --reason TYPE [--note "text"]   log a pick (entry = the close of the first session that ends after now)
  withdraw ID                                            withdraw a pick (still counted if its entry session has closed)
  list                                                   every pick with its status
  import-prices SYMBOL FILE.csv                          store daily closes (columns: date, close) for one stock
  import-benchmark FILE.csv                              store daily closes (columns: date, close) for the benchmark
  report                                                 each pick against the benchmark; writes report.csv in the data folder

Options (may be given before or after the command):
  --data-dir DIR      where the journal and prices live (default ./journal-data)
  --holidays FILE     holiday list, one YYYY-MM-DD per line (default DATA_DIR/holidays.txt if present, else none)
  --close-time HH:MM  session close time (default 15:30)
  --timezone NAME     timezone of the market (default Asia/Kolkata)
  --costs FILE        JSON costs settings (default DATA_DIR/costs.json if present, else the example rates)

A personal record-keeping tool. No orders, no advice, no network use.
"""

import argparse
from datetime import datetime
from pathlib import Path
from typing import Callable

from picks_journal.costs import CostError, load_costs
from picks_journal.journal import REASONS, JournalError, Pick, add_pick, load_picks, withdraw_pick
from picks_journal.prices import (PriceImportError, benchmark_path, clean_symbol, import_prices, read_closes,
                                  symbol_path)
from picks_journal.report import NOTIONAL, evaluate_all, summary_lines, write_csv
from picks_journal.trading_calendar import DEFAULT_CLOSE, DEFAULT_TIMEZONE, CalendarError, TradingCalendar

DEFAULT_DATA_DIR = "journal-data"


def list_lines(picks: list[Pick]) -> list[str]:
    if not picks:
        return ["The journal is empty."]
    lines = []
    for p in picks:
        note = f"  note: {p.note}" if p.note else ""
        lines.append(f"{p.id}  {p.symbol:<12} by {p.by:<10} {p.reason:<8} logged {p.logged_at:%Y-%m-%d %H:%M}  "
                     f"entry {p.entry_date}  {p.status}{note}")
    return lines


def _common_options(parser: argparse.ArgumentParser, suppress: bool) -> None:
    def default(value):
        return argparse.SUPPRESS if suppress else value

    parser.add_argument("--data-dir", default=default(DEFAULT_DATA_DIR), help="folder for the journal and prices")
    parser.add_argument("--holidays", default=default(None), help="holiday list file (one YYYY-MM-DD per line)")
    parser.add_argument("--close-time", default=default(DEFAULT_CLOSE), help="session close time, HH:MM")
    parser.add_argument("--timezone", default=default(DEFAULT_TIMEZONE), help="timezone name, for example Asia/Kolkata")
    parser.add_argument("--costs", default=default(None), help="JSON file of costs settings")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="picks-journal", description="A personal journal of stock picks measured against a "
                                     "benchmark. Not investment advice.")
    _common_options(parser, suppress=False)
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name: str, help_text: str) -> argparse.ArgumentParser:
        sub_parser = sub.add_parser(name, help=help_text)
        _common_options(sub_parser, suppress=True)
        return sub_parser

    add = command("add", "log a pick")
    add.add_argument("symbol", help="the stock's symbol, for example DEMOCO")
    add.add_argument("--by", required=True, help="who suggested it: me, friend-A, a newsletter, ...")
    add.add_argument("--reason", required=True, choices=REASONS, help="capacity = new factory or plant")
    add.add_argument("--note", default="", help="free text")
    withdraw = command("withdraw", "withdraw a pick (it still counts once its entry session has closed)")
    withdraw.add_argument("id", help="the pick ID, for example P0001")
    command("list", "every pick with its status")
    prices = command("import-prices", "store daily closes for one stock from a CSV (columns: date, close)")
    prices.add_argument("symbol")
    prices.add_argument("path", help="CSV file with the columns date and close")
    bench = command("import-benchmark", "store daily closes for the benchmark from a CSV (columns: date, close)")
    bench.add_argument("path", help="CSV file with the columns date and close")
    report = command("report", "each pick against the benchmark")
    report.add_argument("--notional", type=float, default=NOTIONAL, help="position size used for the cost estimate")
    return parser


def _now() -> datetime:
    return datetime.now().astimezone()


def main(argv: list[str] | None = None, say: Callable[[str], None] = print,
         now: Callable[[], datetime] = _now) -> int:
    """Returns 0 on success, 2 for a problem the user can fix. `now` is injectable so tests and demos never read the clock."""
    args = build_parser().parse_args(argv)
    data_dir = Path(args.data_dir)
    try:
        holidays = Path(args.holidays) if args.holidays else (data_dir / "holidays.txt")
        if args.holidays is None and not holidays.exists():
            holidays = None
        costs_file = Path(args.costs) if args.costs else (data_dir / "costs.json")
        if args.costs is None and not costs_file.exists():
            costs_file = None
        if args.command == "import-prices":
            return _import(say, args.path, symbol_path(data_dir, args.symbol), clean_symbol(args.symbol))
        if args.command == "import-benchmark":
            return _import(say, args.path, benchmark_path(data_dir), "the benchmark")
        calendar = TradingCalendar.from_settings(holidays, args.close_time, args.timezone)
        if args.command == "add":
            pick = add_pick(data_dir, calendar, now(), args.symbol, args.by, args.reason, args.note)
            say(f"Logged {pick.id}: {pick.symbol} by {pick.by} ({pick.reason}) at {pick.logged_at:%Y-%m-%d %H:%M}.")
            say(f"Paper entry: the close of {pick.entry_date} (the first session that ends after now). Nothing is bought.")
            say("A pick cannot be edited or deleted. If you change your mind: withdraw " + pick.id
                + " (only counts as removed if done before the entry close).")
            return 0
        if args.command == "withdraw":
            _, message = withdraw_pick(data_dir, calendar, now(), args.id)
            say(message)
            return 0
        picks = load_picks(data_dir, calendar)
        if args.command == "list":
            for line in list_lines(picks):
                say(line)
            return 0
        return _report(say, data_dir, calendar, picks, load_costs(costs_file), args.notional)
    except (JournalError, CalendarError, CostError, PriceImportError, ValueError) as exc:
        say(str(exc))
        return 2


def _import(say: Callable[[str], None], path: str, destination: Path, label: str) -> int:
    closes = import_prices(Path(path), destination)
    days = sorted(closes)
    say(f"Imported {len(closes)} daily closes for {label} ({days[0]} to {days[-1]}). "
        "Any earlier prices held for it were replaced.")
    return 0


def _report(say: Callable[[str], None], data_dir: Path, calendar: TradingCalendar, picks: list[Pick], costs,
            notional: float) -> int:
    benchmark = read_closes(benchmark_path(data_dir))
    if not benchmark:
        if picks:
            say("No benchmark prices held yet. Run: python -m picks_journal import-benchmark FILE.csv")
            return 2
        benchmark = {}
    results = evaluate_all(picks, lambda s: read_closes(symbol_path(data_dir, s)), benchmark, costs, notional)
    out = data_dir / "report.csv"
    write_csv(out, results)
    for line in summary_lines(results, notional):
        say(line)
    say(f"Detail: {out}")
    return 0
