"""The journal's storage and rules: pure logic plus one append-only file.

`journal.jsonl` in the data folder holds one JSON object per line, never rewritten or deleted:
  {"event": "add", "id": "P0001", "logged_at": ..., "symbol": ..., "by": ..., "reason": ..., "note": ..., "entry_date": ...}
  {"event": "withdraw", "id": "P0001", "logged_at": ...}
The current state of every pick is derived from the log.

Entry rule: the close of the first trading session that ENDS after the pick is logged. No other price or date can be chosen,
so a pick can never be backdated.
"""

import json
import os
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from picks_journal.prices import clean_symbol
from picks_journal.trading_calendar import TradingCalendar

REASONS = ("capacity", "results", "orders", "sector", "chart", "tip", "other")
REASON_WORDS = {"capacity": "new factory or plant", "results": "results", "orders": "new orders", "sector": "sector story",
                "chart": "chart", "tip": "tip with no reason", "other": "other"}
JOURNAL_NAME = "journal.jsonl"


class JournalError(ValueError):
    """A plain-English problem with a command."""


def journal_path(data_dir: Path) -> Path:
    return data_dir / JOURNAL_NAME


# ---------------------------------------------------------------- the log

def read_events(data_dir: Path) -> list[dict]:
    try:
        text = journal_path(data_dir).read_text(encoding="utf-8")
    except OSError:
        return []
    events = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except ValueError:
            raise JournalError(f"{journal_path(data_dir)} line {number} is not readable. The journal is never edited by hand: "
                               "restore it from your backup.") from None
    return events


def append_event(data_dir: Path, event: dict) -> None:
    """Append one line, flushed and fsynced. Nothing is ever rewritten."""
    data_dir.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n"
    with journal_path(data_dir).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


@dataclass(frozen=True)
class Pick:
    id: str
    logged_at: datetime
    symbol: str
    by: str
    reason: str
    note: str
    entry_date: date
    withdrawn_at: datetime | None
    counted: bool  # False only for a pick withdrawn BEFORE its entry session closed

    @property
    def status(self) -> str:
        if self.withdrawn_at is None:
            return "active"
        return "withdrawn (not counted)" if not self.counted else "withdrawn (still counted)"


def picks_from_events(events: list[dict], calendar: TradingCalendar) -> list[Pick]:
    added: dict[str, dict] = {}
    withdrawn: dict[str, datetime] = {}
    for event in events:
        if event.get("event") == "add":
            added.setdefault(event["id"], event)
        elif event.get("event") == "withdraw" and event.get("id") in added:
            withdrawn.setdefault(event["id"], datetime.fromisoformat(event["logged_at"]))  # the first withdrawal stands
    picks = []
    for pick_id, event in added.items():
        entry = date.fromisoformat(event["entry_date"])
        when = withdrawn.get(pick_id)
        counted = when is None or when.astimezone(calendar.tz) >= calendar.session_end(entry)
        picks.append(Pick(pick_id, datetime.fromisoformat(event["logged_at"]), event["symbol"], event["by"], event["reason"],
                          event.get("note", ""), entry, when, counted))
    return picks


def load_picks(data_dir: Path, calendar: TradingCalendar) -> list[Pick]:
    return picks_from_events(read_events(data_dir), calendar)


# ---------------------------------------------------------------- commands

def add_pick(data_dir: Path, calendar: TradingCalendar, now: datetime, symbol: str, by: str, reason: str, note: str) -> Pick:
    by = by.strip()
    if not symbol.strip() or not by:
        raise JournalError("A pick needs a symbol and a source (--by).")
    try:
        symbol = clean_symbol(symbol)
    except ValueError as exc:
        raise JournalError(str(exc)) from None
    if reason not in REASONS:
        raise JournalError(f"Reason must be one of: {', '.join(REASONS)}.")
    moment = now.astimezone(calendar.tz)
    events = read_events(data_dir)
    pick_id = f"P{sum(1 for e in events if e.get('event') == 'add') + 1:04d}"
    event = {"event": "add", "id": pick_id, "logged_at": moment.isoformat(), "symbol": symbol, "by": by, "reason": reason,
             "note": note.strip(), "entry_date": calendar.entry_date_for(moment).isoformat()}
    append_event(data_dir, event)
    return next(p for p in load_picks(data_dir, calendar) if p.id == pick_id)


def withdraw_pick(data_dir: Path, calendar: TradingCalendar, now: datetime, pick_id: str) -> tuple[Pick, str]:
    """Returns (the pick, a plain-English message). A withdrawn pick stays in the log; it stops counting only when withdrawn
    before its entry session has closed."""
    pick_id = pick_id.strip().upper()
    picks = {p.id: p for p in load_picks(data_dir, calendar)}
    pick = picks.get(pick_id)
    if pick is None:
        raise JournalError(f"There is no pick {pick_id}. Run `list` to see the pick IDs.")
    if pick.withdrawn_at is not None:
        return pick, f"{pick_id} ({pick.symbol}) was already withdrawn: {pick.status}. Nothing changed."
    moment = now.astimezone(calendar.tz)
    append_event(data_dir, {"event": "withdraw", "id": pick_id, "logged_at": moment.isoformat()})
    pick = next(p for p in load_picks(data_dir, calendar) if p.id == pick_id)
    if pick.counted:
        return pick, (f"{pick_id} ({pick.symbol}) is marked withdrawn, but it STILL COUNTS: its entry session "
                      f"({pick.entry_date}) has already closed, and removing picks after that would let losers be hidden.")
    return pick, f"{pick_id} ({pick.symbol}) is withdrawn before its entry close ({pick.entry_date}), so it is not counted."
