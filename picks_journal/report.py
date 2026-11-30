"""The report: each pick against the benchmark over exactly the same sessions. Pure functions.

Rules:
  * entry = the close on the pick's entry date; horizons = 21, 63, 126, 252 trading sessions later, at that session's close;
  * the sessions are counted on the benchmark's own dates, so the pick and the benchmark are always measured over the same days;
  * excess = pick return - benchmark return; "after costs" also takes off a delivery round trip at a notional position size;
  * tax is shown separately (a flat share of the gain after costs if sold within the short-term window; longer holds are not
    taxed here);
  * a pick with no price for 5+ sessions while the benchmark has them is frozen at its last close and flagged, never dropped;
  * a pick withdrawn before its entry close is not counted; every other pick is.
"""

import csv
import os
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable, Mapping

from picks_journal.costs import CostSettings, delivery_costs
from picks_journal.journal import REASON_WORDS, Pick

HORIZONS = (21, 63, 126, 252)
HORIZON_WORDS = {21: "1 month", 63: "3 months", 126: "6 months", 252: "12 months"}
NOTIONAL = 10_000.0
FROZEN_AFTER_SESSIONS = 5
MIN_PICKS_FOR_VERDICT = 20
VERDICT_LINE = "No verdict before 20 picks from one source have matured at 6 months."
CSV_COLUMNS = ["pick_id", "symbol", "by", "reason", "logged_at", "status", "counted", "entry_date", "entry_close",
               "benchmark_entry_close", "horizon_sessions", "matured", "horizon_date", "pick_close", "pick_return_pct",
               "benchmark_close", "benchmark_return_pct", "excess_pct", "cost_pct", "excess_after_costs_pct",
               "tax_on_notional", "flags"]

Closes = Mapping[date, float]


@dataclass(frozen=True)
class HorizonResult:
    sessions: int
    matured: bool
    day: date | None = None
    pick_close: float | None = None
    pick_return: float | None = None  # fractions: 0.05 = 5%
    benchmark_close: float | None = None
    benchmark_return: float | None = None
    excess: float | None = None
    cost: float | None = None
    excess_after_costs: float | None = None
    tax: float | None = None  # None = not shown (held past the short-term window, or not matured)


@dataclass
class PickResult:
    pick: Pick
    entry_close: float | None = None
    benchmark_entry_close: float | None = None
    horizons: list[HorizonResult] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)

    @property
    def waiting(self) -> bool:
        return self.entry_close is None


def evaluate_pick(pick: Pick, stock: Closes | None, benchmark: Closes, costs: CostSettings,
                  notional: float = NOTIONAL) -> PickResult:
    result = PickResult(pick)
    benchmark_days = sorted(benchmark)
    unmatured = [HorizonResult(h, False) for h in HORIZONS]
    if not stock:
        result.flags.append(f"no prices held for {pick.symbol}: run import-prices {pick.symbol} FILE.csv")
        result.horizons = unmatured
        return result
    stock_days = sorted(stock)
    if pick.entry_date not in benchmark or pick.entry_date not in stock:
        if pick.entry_date in benchmark and stock_days[-1] > pick.entry_date:
            result.flags.append("no price on the entry date (suspended that day?): entry not known")
        result.horizons = unmatured
        return result
    result.entry_close, result.benchmark_entry_close = stock[pick.entry_date], benchmark[pick.entry_date]
    entry_index = benchmark_days.index(pick.entry_date)
    missing = len(benchmark_days) - bisect_right(benchmark_days, stock_days[-1])
    if missing >= FROZEN_AFTER_SESSIONS:
        result.flags.append(f"FROZEN: no price for {missing} sessions since {stock_days[-1]} "
                            "(suspended or delisted?): held at its last close")
    for sessions in HORIZONS:
        index = entry_index + sessions
        if index >= len(benchmark_days):
            result.horizons.append(HorizonResult(sessions, False))
            continue
        day = benchmark_days[index]
        price = stock[stock_days[bisect_right(stock_days, day) - 1]]  # the last close on or before that session
        pick_return = price / result.entry_close - 1
        benchmark_return = benchmark[day] / result.benchmark_entry_close - 1
        cost = delivery_costs(notional, notional * (1 + pick_return), costs).total / notional
        gain = notional * (pick_return - cost)
        short_term = (day - pick.entry_date).days <= costs.short_term_days
        tax = round(costs.short_term_tax_pct / 100 * max(gain, 0.0), 2) if short_term else None
        result.horizons.append(HorizonResult(sessions, True, day, price, pick_return, benchmark[day], benchmark_return,
                                             pick_return - benchmark_return, cost, pick_return - cost - benchmark_return, tax))
    return result


def evaluate_all(picks: list[Pick], stock_closes: Callable[[str], Closes | None], benchmark: Closes, costs: CostSettings,
                 notional: float = NOTIONAL) -> list[PickResult]:
    return [evaluate_pick(p, stock_closes(p.symbol), benchmark, costs, notional) for p in picks]


# ---------------------------------------------------------------- groups

@dataclass(frozen=True)
class GroupStats:
    matured: int
    mean_excess_after_costs: float | None
    share_beating: float | None
    best_pick_share: float | None  # best pick's excess / total excess; None when the total is not positive


def group_stats(results: list[PickResult], sessions: int) -> GroupStats:
    values = [h.excess_after_costs for r in results if r.pick.counted for h in r.horizons
              if h.sessions == sessions and h.matured and h.excess_after_costs is not None]
    if not values:
        return GroupStats(0, None, None, None)
    total = sum(values)
    return GroupStats(len(values), total / len(values), sum(1 for v in values if v > 0) / len(values),
                      max(values) / total if total > 0 else None)


def group_by(results: list[PickResult], key: Callable[[Pick], str]) -> dict[str, list[PickResult]]:
    groups: dict[str, list[PickResult]] = {}
    for r in results:
        if r.pick.counted:
            groups.setdefault(key(r.pick), []).append(r)
    return dict(sorted(groups.items()))


# ---------------------------------------------------------------- output

def _pct(value: float | None) -> str:
    return "" if value is None else f"{value * 100:.4f}"


def _num(value: float | None) -> str:
    return "" if value is None else f"{value:.2f}"


def write_csv(path: Path, results: list[PickResult]) -> None:
    """One row per pick per horizon. No timestamps of its own: the same journal and prices give the same bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(CSV_COLUMNS)
        for r in results:
            p = r.pick
            base = [p.id, p.symbol, p.by, p.reason, p.logged_at.isoformat(), p.status, "yes" if p.counted else "no",
                    p.entry_date.isoformat(), _num(r.entry_close), _num(r.benchmark_entry_close)]
            flags = "; ".join(r.flags)
            for h in r.horizons:
                writer.writerow(base + [h.sessions, "yes" if h.matured else "no", h.day.isoformat() if h.day else "",
                                        _num(h.pick_close), _pct(h.pick_return), _num(h.benchmark_close),
                                        _pct(h.benchmark_return), _pct(h.excess), _pct(h.cost), _pct(h.excess_after_costs),
                                        _num(h.tax), flags])
    os.replace(temp, path)


def _signed(value: float) -> str:
    return f"{value * 100:+.2f}%"


def summary_lines(results: list[PickResult], notional: float = NOTIONAL) -> list[str]:
    size = f"{notional:,.0f}"
    lines: list[str] = []
    if not results:
        return ["The journal is empty. Add a pick with: python -m picks_journal add SYMBOL --by LABEL --reason TYPE",
                VERDICT_LINE]
    lines.append(f"Picks: {len(results)} in the journal, {sum(1 for r in results if r.pick.counted)} counted.")
    lines.append("")
    for r in results:
        p = r.pick
        head = f"{p.id} {p.symbol} (by {p.by}, {REASON_WORDS[p.reason]}) [{p.status}]"
        if r.waiting:
            lines.append(f"{head}: waiting for the entry close on {p.entry_date}.")
        else:
            lines.append(f"{head}: entry {p.entry_date} at {r.entry_close:.2f} (benchmark {r.benchmark_entry_close:.2f}).")
        for h in r.horizons:
            if not h.matured:
                continue
            tax = f"tax {h.tax:.2f} on {size}" if h.tax is not None else "tax not shown (held past the short-term window)"
            lines.append(f"    after {HORIZON_WORDS[h.sessions]} ({h.sessions} sessions, {h.day}): pick {_signed(h.pick_return)}, "
                         f"benchmark {_signed(h.benchmark_return)}, excess {_signed(h.excess)}, after costs "
                         f"{_signed(h.excess_after_costs)}; {tax}")
        if not r.waiting and not any(h.matured for h in r.horizons):
            lines.append("    no horizon has matured yet (the first is 21 sessions after entry).")
        for flag in r.flags:
            lines.append(f"    FLAG: {flag}")
    for title, key in (("source", lambda p: p.by), ("reason", lambda p: REASON_WORDS[p.reason])):
        groups = group_by(results, key)
        lines.append("")
        lines.append(f"By {title} (counted picks only; excess is after a delivery round trip at {size}):")
        for name, members in groups.items():
            lines.append(f"  {name} ({len(members)} {'pick' if len(members) == 1 else 'picks'})")
            for sessions in HORIZONS:
                s = group_stats(members, sessions)
                if s.matured == 0:
                    lines.append(f"    {HORIZON_WORDS[sessions]:>9}: none matured yet")
                    continue
                best = (f"{s.best_pick_share * 100:.0f}% of the total excess came from the single best pick"
                        if s.best_pick_share is not None else "total excess is not positive, so no best-pick share")
                lines.append(f"    {HORIZON_WORDS[sessions]:>9}: {s.matured} matured, mean excess {_signed(s.mean_excess_after_costs)}, "
                             f"{s.share_beating * 100:.0f}% beat the benchmark; {best}")
            if title == "source":
                six = group_stats(members, 126).matured
                lines.append(f"    verdict counter: {six} of {MIN_PICKS_FOR_VERDICT} picks matured at 6 months")
    lines.append("")
    lines.append(VERDICT_LINE)
    return lines
