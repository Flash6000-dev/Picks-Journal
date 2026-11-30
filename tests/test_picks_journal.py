"""The picks journal: rules, report and command line. Synthetic prices and temporary folders only."""

import csv
from datetime import date, datetime, timedelta

import pytest

from picks_journal.cli import main
from picks_journal.costs import CostSettings, delivery_costs
from picks_journal.journal import (JournalError, add_pick, journal_path, load_picks, read_events, withdraw_pick)
from picks_journal.prices import benchmark_path, symbol_path, write_closes
from picks_journal.report import (HORIZONS, NOTIONAL, VERDICT_LINE, evaluate_pick, group_by, group_stats, summary_lines)
from picks_journal.trading_calendar import TradingCalendar, get_timezone

TZ = get_timezone("Asia/Kolkata")
RATES = CostSettings()

# Example holidays used by these tests (made up): Tue 2026-03-03.
CALENDAR = TradingCalendar(frozenset({date(2026, 3, 3)}))


def calendar() -> TradingCalendar:
    return CALENDAR


def at(day: str, hhmm: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{hhmm}:00").replace(tzinfo=TZ)


# 2026-03-03 is an example holiday; 03-02 Mon, 03-04 Wed, 03-10 Tue, 03-13 Fri, 03-14 Sat, 03-15 Sun, 03-16 Mon.

@pytest.mark.parametrize("logged, entry", [
    ("2026-03-10T11:00", "2026-03-10"),   # during the session: that day's close
    ("2026-03-10T09:00", "2026-03-10"),   # before the open: still that day's close (the first session that ends after)
    ("2026-03-10T15:29", "2026-03-10"),
    ("2026-03-10T15:30", "2026-03-11"),   # at or after the close: the next session
    ("2026-03-10T20:00", "2026-03-11"),
    ("2026-03-13T16:00", "2026-03-16"),   # Friday evening: Monday
    ("2026-03-14T11:00", "2026-03-16"),   # Saturday
    ("2026-03-15T11:00", "2026-03-16"),   # Sunday
    ("2026-03-03T11:00", "2026-03-04"),   # an example holiday: the next session
    ("2026-03-02T18:00", "2026-03-04"),   # evening before a holiday: skips it
])
def test_entry_session_rule(logged, entry):
    moment = datetime.fromisoformat(logged).replace(tzinfo=TZ)
    assert calendar().entry_date_for(moment).isoformat() == entry


def test_entry_rule_uses_the_calendar_timezone_whatever_the_clock_zone():
    utc = datetime.fromisoformat("2026-03-10T10:00:00+00:00")  # 15:30 in Asia/Kolkata exactly
    assert calendar().entry_date_for(utc) == date(2026, 3, 11)


def test_log_is_append_only_and_state_is_derived(tmp_path):
    cal = calendar()
    first = add_pick(tmp_path, cal, at("2026-03-10", "11:00"), "abcxyz", "friend-A", "capacity", " new plant ")
    path = journal_path(tmp_path)
    one_line = path.read_text(encoding="utf-8")
    second = add_pick(tmp_path, cal, at("2026-03-10", "16:00"), "DEFXYZ", "friend-B", "tip", "")
    assert (first.id, second.id) == ("P0001", "P0002")
    assert first.symbol == "ABCXYZ" and first.note == "new plant"
    text = path.read_text(encoding="utf-8")
    assert text.startswith(one_line) and len(text.splitlines()) == 2  # the earlier line is untouched
    before = text
    withdraw_pick(tmp_path, cal, at("2026-03-10", "12:00"), "P0001")
    after = path.read_text(encoding="utf-8")
    assert after.startswith(before) and len(after.splitlines()) == 3
    assert [e["event"] for e in read_events(tmp_path)] == ["add", "add", "withdraw"]
    picks = {p.id: p for p in load_picks(tmp_path, cal)}
    assert picks["P0001"].status == "withdrawn (not counted)" and picks["P0002"].status == "active"
    assert picks["P0002"].entry_date == date(2026, 3, 11)


def test_bad_symbol_and_bad_reason_are_refused_and_nothing_is_written(tmp_path):
    with pytest.raises(JournalError):
        add_pick(tmp_path, calendar(), at("2026-03-10", "11:00"), "../evil", "me", "chart", "")
    with pytest.raises(JournalError):
        add_pick(tmp_path, calendar(), at("2026-03-10", "11:00"), "ABCXYZ", "me", "hunch", "")
    with pytest.raises(JournalError):
        add_pick(tmp_path, calendar(), at("2026-03-10", "11:00"), "ABCXYZ", " ", "chart", "")
    assert not journal_path(tmp_path).exists()


def test_a_corrupt_journal_is_reported_not_repaired(tmp_path):
    journal_path(tmp_path).write_text('{"event": "add"\n', encoding="utf-8")
    with pytest.raises(JournalError):
        read_events(tmp_path)


def test_withdraw_before_entry_close_is_not_counted_after_it_still_counts(tmp_path):
    cal = calendar()
    add_pick(tmp_path, cal, at("2026-03-10", "11:00"), "AAA", "me", "chart", "")  # entry: 10 Mar close
    add_pick(tmp_path, cal, at("2026-03-10", "11:00"), "BBB", "me", "chart", "")
    _, early = withdraw_pick(tmp_path, cal, at("2026-03-10", "14:00"), "P0001")
    pick, late = withdraw_pick(tmp_path, cal, at("2026-03-10", "15:30"), "P0002")
    picks = {p.id: p for p in load_picks(tmp_path, cal)}
    assert not picks["P0001"].counted and "not counted" in early
    assert picks["P0002"].counted and picks["P0002"].status == "withdrawn (still counted)" and "STILL COUNTS" in late
    _, again = withdraw_pick(tmp_path, cal, at("2026-03-11", "10:00"), "P0001")  # a second withdrawal changes nothing
    assert "already withdrawn" in again and len(read_events(tmp_path)) == 4
    with pytest.raises(JournalError):
        withdraw_pick(tmp_path, cal, at("2026-03-11", "10:00"), "P0099")


# ---------------------------------------------------------------- the report on synthetic prices

def sessions(count: int, step_days: int = 1, start: date = date(2026, 3, 4)) -> list[date]:
    out, day = [], start
    while len(out) < count:
        if step_days > 1 or day.weekday() < 5:
            out.append(day)
        day += timedelta(days=step_days)
    return out


def make_pick(tmp_path, entry_logged="2026-03-04T11:00", symbol="ABCXYZ", by="me", reason="capacity"):
    return add_pick(tmp_path, calendar(), datetime.fromisoformat(entry_logged).replace(tzinfo=TZ), symbol, by, reason, "")


def test_horizons_and_same_session_excess(tmp_path):
    days = sessions(100)
    benchmark = {d: 100.0 + i for i, d in enumerate(days)}      # entry = days[0] (4 Mar), benchmark 100 -> 100+h
    stock = {d: 200.0 + 2 * i for i, d in enumerate(days)}      # +1% per 2 units at entry 200
    pick = make_pick(tmp_path)
    assert pick.entry_date == days[0]
    result = evaluate_pick(pick, stock, benchmark, RATES)
    by_h = {h.sessions: h for h in result.horizons}
    assert by_h[21].matured and by_h[63].matured and not by_h[126].matured and not by_h[252].matured  # 100 sessions held
    h21 = by_h[21]
    assert h21.day == days[21]
    assert h21.pick_return == pytest.approx(242 / 200 - 1)
    assert h21.benchmark_return == pytest.approx(121 / 100 - 1)
    assert h21.excess == pytest.approx((242 / 200 - 1) - (121 / 100 - 1))
    assert by_h[63].benchmark_return == pytest.approx(0.63)


def test_the_benchmark_is_measured_over_the_same_sessions_even_if_the_stock_misses_a_day(tmp_path):
    days = sessions(40)
    benchmark = {d: 100.0 + i for i, d in enumerate(days)}
    stock = {d: 50.0 for i, d in enumerate(days) if i != 21}    # no stock price on session 21
    result = evaluate_pick(make_pick(tmp_path), stock, benchmark, RATES)
    h21 = result.horizons[0]
    assert h21.day == days[21] and h21.benchmark_return == pytest.approx(0.21) and h21.pick_return == 0.0
    assert not any("FROZEN" in f for f in result.flags)  # one missing day is not "frozen"


def test_costs_are_applied_to_the_excess(tmp_path):
    days = sessions(30)
    benchmark = {d: 100.0 for d in days}                        # the benchmark goes nowhere
    stock = {d: 100.0 for d in days}                            # neither does the stock
    h = evaluate_pick(make_pick(tmp_path), stock, benchmark, RATES).horizons[0]
    expected = delivery_costs(NOTIONAL, NOTIONAL, RATES).total / NOTIONAL
    assert expected > 0
    assert h.cost == pytest.approx(expected)
    assert h.excess == pytest.approx(0.0) and h.excess_after_costs == pytest.approx(-expected)
    assert h.tax == 0.0  # no gain after costs, no tax


def test_delivery_costs_lines_add_up_and_depository_charge_is_per_sell():
    costs = delivery_costs(10_000, 11_000, RATES)
    assert costs.total == pytest.approx(costs.brokerage + costs.stt + costs.exchange + costs.regulator + costs.stamp
                                        + costs.gst + costs.dp, abs=0.011)
    assert costs.dp == pytest.approx(15.34) and costs.stt == pytest.approx(21.0)
    assert delivery_costs(10_000, 0, RATES).dp == 0.0
    with pytest.raises(ValueError):
        delivery_costs(-1, 0, RATES)


def test_tax_is_a_share_of_the_gain_after_costs_within_the_window_and_not_shown_after(tmp_path):
    days = sessions(30)
    flat = {d: 100.0 for d in days}
    up = {d: 100.0 + i for i, d in enumerate(days)}
    h = evaluate_pick(make_pick(tmp_path), up, flat, RATES).horizons[0]  # +21% at session 21
    gain = NOTIONAL * (h.pick_return - h.cost)
    assert h.tax == pytest.approx(round(0.2 * gain, 2))
    spread = sessions(260, step_days=2)                                    # 252 sessions are about 500 calendar days
    long = evaluate_pick(make_pick(tmp_path / "x", "2026-03-04T11:00"), {d: 10.0 for d in spread}, {d: 10.0 for d in spread},
                         RATES)
    assert long.horizons[3].matured and long.horizons[3].tax is None and long.horizons[0].tax == 0.0


def test_suspended_pick_is_frozen_flagged_and_never_dropped(tmp_path):
    days = sessions(40)
    benchmark = {d: 100.0 + i for i, d in enumerate(days)}
    stock = {d: 80.0 for d in days[:4]}                         # last price on session 3; benchmark goes on for 36 more
    result = evaluate_pick(make_pick(tmp_path), {d: (100.0 if d == days[0] else 80.0) for d in stock}, benchmark, RATES)
    assert any(f.startswith("FROZEN") for f in result.flags)
    h21 = result.horizons[0]
    assert h21.matured and h21.pick_close == 80.0 and h21.pick_return == pytest.approx(-0.2)  # frozen at the last close
    assert any("FROZEN" in line for line in summary_lines([result]))


def test_entry_not_yet_known_and_no_prices(tmp_path):
    days = sessions(5)
    benchmark = {d: 100.0 for d in days}
    pick = make_pick(tmp_path, "2026-03-20T11:00")              # entry 20 Mar: not in the prices yet
    waiting = evaluate_pick(pick, {d: 1.0 for d in days}, benchmark, RATES)
    assert waiting.waiting and not any(h.matured for h in waiting.horizons)
    none = evaluate_pick(pick, None, benchmark, RATES)
    assert none.waiting and none.flags and "import-prices" in none.flags[0]


def test_group_statistics_and_best_pick_share(tmp_path):
    days = sessions(30)
    benchmark = {d: 100.0 for d in days}
    cal = calendar()
    for symbol in ("AAA", "BBB", "CCC"):
        add_pick(tmp_path, cal, at("2026-03-04", "11:00"), symbol, "friend-A" if symbol != "CCC" else "me", "tip", "")
    gains = {"AAA": 130.0, "BBB": 110.0, "CCC": 90.0}
    closes = {s: {d: (100.0 if i == 0 else g) for i, d in enumerate(days)} for s, g in gains.items()}
    picks = load_picks(tmp_path, cal)
    results = [evaluate_pick(p, closes[p.symbol], benchmark, RATES) for p in picks]
    groups = group_by(results, lambda p: p.by)
    assert sorted(groups) == ["friend-A", "me"]
    stats = group_stats(groups["friend-A"], 21)
    assert stats.matured == 2 and stats.share_beating == 1.0
    ex_a = 0.30 - delivery_costs(NOTIONAL, NOTIONAL * 1.3, RATES).total / NOTIONAL
    ex_b = 0.10 - delivery_costs(NOTIONAL, NOTIONAL * 1.1, RATES).total / NOTIONAL
    assert stats.mean_excess_after_costs == pytest.approx((ex_a + ex_b) / 2)
    assert stats.best_pick_share == pytest.approx(ex_a / (ex_a + ex_b))
    assert group_stats(groups["me"], 21).best_pick_share is None  # total excess is negative: no share
    assert group_stats(groups["friend-A"], 252).matured == 0
    lines = summary_lines(results)
    assert lines[-1] == VERDICT_LINE == "No verdict before 20 picks from one source have matured at 6 months."
    assert any("verdict counter" in line for line in lines)


def test_withdrawn_before_entry_is_left_out_of_the_groups(tmp_path):
    cal = calendar()
    add_pick(tmp_path, cal, at("2026-03-04", "11:00"), "AAA", "me", "tip", "")
    add_pick(tmp_path, cal, at("2026-03-04", "11:00"), "BBB", "me", "tip", "")
    withdraw_pick(tmp_path, cal, at("2026-03-04", "12:00"), "P0001")
    withdraw_pick(tmp_path, cal, at("2026-03-05", "10:00"), "P0002")  # after the entry close: stays
    days = sessions(30)
    benchmark = {d: 100.0 for d in days}
    results = [evaluate_pick(p, {d: 100.0 for d in days}, benchmark, RATES) for p in load_picks(tmp_path, cal)]
    assert [r.pick.id for members in group_by(results, lambda p: p.by).values() for r in members] == ["P0002"]


# ---------------------------------------------------------------- the command line

def hold(folder, symbol: str | None, closes: dict[date, float]) -> None:
    write_closes(benchmark_path(folder) if symbol is None else symbol_path(folder, symbol), closes)


def run(args, tmp_path, when="2026-06-01T18:00"):
    said: list[str] = []
    moment = datetime.fromisoformat(when).replace(tzinfo=TZ)
    code = main(["--data-dir", str(tmp_path)] + args, said.append, lambda: moment)
    return code, said


def test_report_is_idempotent_and_writes_a_plain_csv(tmp_path):
    cal = calendar()
    add_pick(tmp_path, cal, at("2026-03-04", "11:00"), "ABCXYZ", "me", "capacity", "")
    add_pick(tmp_path, cal, at("2026-03-04", "11:00"), "DEFXYZ", "friend-A", "tip", "")
    days = sessions(70)
    hold(tmp_path, None, {d: 100.0 + i for i, d in enumerate(days)})
    hold(tmp_path, "ABCXYZ", {d: 50.0 + i for i, d in enumerate(days)})
    # DEFXYZ has no prices held
    code, said = run(["report"], tmp_path, "2026-06-01T18:00")
    assert code == 0
    first = (tmp_path / "report.csv").read_bytes()
    code, second_said = run(["report"], tmp_path, "2026-09-09T20:00")
    assert code == 0
    assert (tmp_path / "report.csv").read_bytes() == first and said == second_said  # nothing depends on the run time
    rows = list(csv.DictReader(first.decode().splitlines()))
    assert len(rows) == 2 * len(HORIZONS) and rows[0]["pick_id"] == "P0001" and rows[0]["horizon_sessions"] == "21"
    assert rows[0]["matured"] == "yes" and rows[2]["matured"] == "no"
    assert any("no prices held" in r["flags"] for r in rows if r["pick_id"] == "P0002")
    assert said[-1].startswith("Detail:") and VERDICT_LINE in said


def test_report_on_an_empty_journal(tmp_path):
    code, said = run(["report"], tmp_path)
    assert code == 0 and VERDICT_LINE in said and not journal_path(tmp_path).exists()


def test_report_without_benchmark_prices_says_what_to_do(tmp_path):
    add_pick(tmp_path, calendar(), at("2026-03-04", "11:00"), "ABCXYZ", "me", "capacity", "")
    code, said = run(["report"], tmp_path)
    assert code == 2 and "import-benchmark" in said[0]


def test_add_and_withdraw_through_the_command_line_use_the_holiday_file(tmp_path):
    holidays = tmp_path / "h.txt"
    holidays.write_text("2026-03-03  # example\n", encoding="utf-8")
    base = ["--holidays", str(holidays)]
    code, said = run(base + ["add", "abcxyz", "--by", "me", "--reason", "tip", "--note", "n"], tmp_path, "2026-03-02T18:00")
    assert code == 0 and "P0001" in said[0] and "2026-03-04" in said[1]  # the evening before an example holiday
    code, said = run(base + ["withdraw", "p0001"], tmp_path, "2026-03-03T10:00")
    assert code == 0 and "not counted" in said[0]
    code, said = run(base + ["withdraw", "P0042"], tmp_path)
    assert code == 2 and "no pick P0042" in said[0]
    code, said = run(base + ["add", "bad symbol!", "--by", "me", "--reason", "tip"], tmp_path)
    assert code == 2 and "not a usable symbol" in said[0]


def test_list_shows_every_pick_with_status(tmp_path):
    cal = calendar()
    add_pick(tmp_path, cal, at("2026-03-10", "11:00"), "AAA", "me", "chart", "a note")
    withdraw_pick(tmp_path, cal, at("2026-03-10", "12:00"), "P0001")
    code, said = run(["list"], tmp_path, "2026-03-11T10:00")
    assert code == 0
    assert "P0001" in said[0] and "withdrawn (not counted)" in said[0] and "a note" in said[0]
