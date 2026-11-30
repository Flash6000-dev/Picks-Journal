"""CSV import (good and bad rows), the holiday file, the costs file and the demo end to end."""

import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

from picks_journal.cli import main
from picks_journal.costs import CostError, CostSettings, load_costs
from picks_journal.prices import PriceImportError, parse_price_csv, read_closes
from picks_journal.report import VERDICT_LINE
from picks_journal.trading_calendar import CalendarError, TradingCalendar, get_timezone, parse_close_time, read_holidays

ROOT = Path(__file__).resolve().parent.parent


def run(args, data_dir):
    said: list[str] = []
    code = main(["--data-dir", str(data_dir)] + args, said.append,
                lambda: datetime(2026, 3, 10, 11, 0, tzinfo=get_timezone("Asia/Kolkata")))
    return code, said


# ---------------------------------------------------------------- CSV import

def test_good_csv_is_imported_sorted_and_replaces_the_old_file(tmp_path):
    source = tmp_path / "in.csv"
    source.write_text("Date,Close,Volume\n2026-03-05,11.5,1\n2026-03-04,10,2\n\n", encoding="utf-8")
    code, said = run(["import-prices", "abcxyz", str(source)], tmp_path / "data")
    assert code == 0 and "Imported 2 daily closes for ABCXYZ" in said[0] and "2026-03-04 to 2026-03-05" in said[0]
    held = read_closes(tmp_path / "data" / "prices" / "ABCXYZ.csv")
    assert held == {date(2026, 3, 4): 10.0, date(2026, 3, 5): 11.5}
    source.write_text("date,close\n2026-03-06,12\n", encoding="utf-8")
    run(["import-prices", "ABCXYZ", str(source)], tmp_path / "data")
    assert read_closes(tmp_path / "data" / "prices" / "ABCXYZ.csv") == {date(2026, 3, 6): 12.0}


def test_benchmark_import(tmp_path):
    source = tmp_path / "b.csv"
    source.write_text("close,date\n100,2026-03-04\n", encoding="utf-8")  # column order does not matter
    code, said = run(["import-benchmark", str(source)], tmp_path / "data")
    assert code == 0 and "the benchmark" in said[0]
    assert read_closes(tmp_path / "data" / "prices" / "benchmark.csv") == {date(2026, 3, 4): 100.0}


def test_bad_rows_are_listed_plainly_and_nothing_is_stored(tmp_path):
    source = tmp_path / "bad.csv"
    source.write_text("date,close\n2026-03-04,10\n04/03/2026,11\n2026-03-06,abc\n2026-03-07,-5\n2026-03-04,12\n2026-03-09\n"
                      "2026-03-10,nan\n", encoding="utf-8")
    code, said = run(["import-prices", "ABCXYZ", str(source)], tmp_path / "data")
    text = "\n".join(said)
    assert code == 2 and "6 bad row(s). Nothing was imported" in text
    assert "line 3: '04/03/2026' is not a date" in text
    assert "line 4: 'abc' is not a number" in text
    assert "line 5: the close '-5' must be a number above zero" in text
    assert "line 6: 2026-03-04 appears more than once" in text
    assert "line 7: the row is too short" in text
    assert "line 8: the close 'nan' must be a number above zero" in text
    assert not (tmp_path / "data" / "prices" / "ABCXYZ.csv").exists()


@pytest.mark.parametrize("text, message", [
    ("", "is empty"),
    ("day,price\n2026-03-04,1\n", "header with the columns 'date' and 'close'"),
    ("date,close\n", "no price rows"),
])
def test_unusable_files_are_refused(text, message):
    with pytest.raises(PriceImportError, match=message):
        parse_price_csv(text)


def test_many_bad_rows_are_capped_in_the_message():
    text = "date,close\n" + "".join(f"x{i},1\n" for i in range(30))
    with pytest.raises(PriceImportError) as caught:
        parse_price_csv(text)
    assert "and 10 more" in str(caught.value)


def test_missing_file_and_unsafe_symbol_are_refused(tmp_path):
    code, said = run(["import-prices", "ABCXYZ", str(tmp_path / "nope.csv")], tmp_path / "data")
    assert code == 2 and "Cannot read" in said[0]
    source = tmp_path / "ok.csv"
    source.write_text("date,close\n2026-03-04,1\n", encoding="utf-8")
    code, said = run(["import-prices", "../../evil", str(source)], tmp_path / "data")
    assert code == 2 and "not a usable symbol" in said[0]
    assert not (tmp_path / "evil.csv").exists()


# ---------------------------------------------------------------- the holiday file and calendar

def test_holiday_file_formats_comments_and_header(tmp_path):
    path = tmp_path / "h.csv"
    path.write_text("date,label\n# a comment\n2026-03-03,Example one\n2026-04-01  # inline comment\n\n", encoding="utf-8")
    assert read_holidays(path) == {date(2026, 3, 3), date(2026, 4, 1)}


def test_bad_holiday_lines_are_reported_with_their_line_numbers(tmp_path):
    path = tmp_path / "h.txt"
    path.write_text("2026-03-03\n03/04/2026\nsoon\n", encoding="utf-8")
    with pytest.raises(CalendarError, match=r"line 2: '03/04/2026'.*line 3: 'soon'"):
        read_holidays(path)
    with pytest.raises(CalendarError, match="Cannot read"):
        read_holidays(tmp_path / "missing.txt")


def test_calendar_is_weekdays_minus_the_supplied_holidays(tmp_path):
    path = tmp_path / "h.txt"
    path.write_text("2026-03-11\n", encoding="utf-8")  # a Wednesday
    cal = TradingCalendar.from_settings(path)
    assert cal.is_trading_day(date(2026, 3, 10)) and not cal.is_trading_day(date(2026, 3, 11))
    assert not cal.is_trading_day(date(2026, 3, 14))  # Saturday
    assert cal.next_trading_day(date(2026, 3, 10)) == date(2026, 3, 12)
    assert TradingCalendar.from_settings().is_trading_day(date(2026, 3, 11))  # no file: weekdays only


def test_close_time_and_timezone_are_settings():
    late = TradingCalendar.from_settings(close_time="17:00")
    when = datetime(2026, 3, 10, 16, 0, tzinfo=get_timezone("Asia/Kolkata"))
    assert late.entry_date_for(when) == date(2026, 3, 10)                    # still before a 17:00 close
    assert TradingCalendar.from_settings().entry_date_for(when) == date(2026, 3, 11)
    with pytest.raises(CalendarError):
        parse_close_time("half past three")
    with pytest.raises(CalendarError):
        get_timezone("Nowhere/Land")


def test_the_example_holiday_file_loads_and_is_clearly_labelled():
    path = ROOT / "holidays.example.txt"
    assert len(read_holidays(path)) == 3
    assert "EXAMPLE" in path.read_text(encoding="utf-8")


# ---------------------------------------------------------------- costs settings

def test_costs_file_overrides_only_what_it_names(tmp_path):
    path = tmp_path / "costs.json"
    path.write_text('{"_note": "x", "stt_sell_pct": 0.5}', encoding="utf-8")
    costs = load_costs(path)
    assert costs.stt_sell_pct == 0.5 and costs.stt_buy_pct == CostSettings().stt_buy_pct
    path.write_text('{"stt_sel_pct": 0.5}', encoding="utf-8")
    with pytest.raises(CostError, match="Unknown costs setting"):
        load_costs(path)
    path.write_text('{"gst_pct": -1}', encoding="utf-8")
    with pytest.raises(CostError, match="zero or more"):
        load_costs(path)
    path.write_text("not json", encoding="utf-8")
    with pytest.raises(CostError, match="not valid JSON"):
        load_costs(path)


def test_the_shipped_example_costs_file_matches_the_example_rates():
    assert load_costs(ROOT / "costs.example.json") == CostSettings()


# ---------------------------------------------------------------- the demo, end to end

def test_demo_runs_end_to_end_from_the_library():
    sys.path.insert(0, str(ROOT / "demo"))
    try:
        import run_demo
    finally:
        sys.path.pop(0)
    said: list[str] = []
    assert run_demo.run_demo(said.append) == 0
    text = "\n".join(said)
    assert VERDICT_LINE in text
    for name in ("DEMOCO", "SAMPLEIND", "EXAMPLEWORKS", "GHOSTCO", "TESTMILLS"):
        assert name in text
    assert "FROZEN" in text                                                  # the stock that stops trading is flagged
    assert "withdrawn (not counted)" in text and "withdrawn (still counted)" in text
    assert "friend-A" in text and "new factory or plant" in text
    assert "single best pick" in text and "after 1 month" in text


def test_demo_output_does_not_depend_on_the_clock():
    sys.path.insert(0, str(ROOT / "demo"))
    try:
        import run_demo
    finally:
        sys.path.pop(0)
    first: list[str] = []
    second: list[str] = []
    run_demo.run_demo(first.append)
    run_demo.run_demo(second.append)
    # the temporary folder differs between runs; everything else must be identical
    clean = lambda lines: [line for line in lines if not line.startswith("Detail:")]  # noqa: E731
    assert clean(first) == clean(second)


def test_demo_script_runs_as_a_program(tmp_path):
    done = subprocess.run([sys.executable, str(ROOT / "demo" / "run_demo.py")], capture_output=True, text=True, cwd=tmp_path,
                          timeout=120)
    assert done.returncode == 0, done.stderr
    assert VERDICT_LINE in done.stdout and "made up" in done.stdout
