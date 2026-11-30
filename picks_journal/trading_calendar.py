"""The trading calendar: weekdays minus a holiday list you supply, a session close time and a timezone.

Nothing here knows any real exchange's holidays. You give it a plain list of dates (see `holidays.example.txt`) and keep that
list up to date yourself.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Asia/Kolkata"
DEFAULT_CLOSE = "15:30"
_SEARCH_LIMIT_DAYS = 400  # how far next_trading_day looks before giving up

# Windows has no timezone database unless the optional `tzdata` package is installed. This one zone never changes its
# offset, so it can be built by hand; any other zone needs `pip install tzdata`.
_FIXED_ZONES = {"Asia/Kolkata": timezone(timedelta(hours=5, minutes=30), "Asia/Kolkata")}


class CalendarError(ValueError):
    """A plain-English problem with the calendar settings or the holiday file."""


def get_timezone(name: str) -> tzinfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        if name in _FIXED_ZONES:
            return _FIXED_ZONES[name]
        raise CalendarError(f"Unknown timezone '{name}'. Use a name like Europe/London. On Windows you may need: "
                            "pip install tzdata") from None


def parse_close_time(text: str) -> time:
    try:
        hour, minute = text.strip().split(":")
        return time(int(hour), int(minute))
    except ValueError:
        raise CalendarError(f"'{text}' is not a time. Write the session close as HH:MM, for example 15:30.") from None


def read_holidays(path: Path) -> set[date]:
    """Read a holiday file: one date per line (YYYY-MM-DD). A line may be `date,label` (CSV), a `date` header line is
    skipped, and anything after # is a comment."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        raise CalendarError(f"Cannot read the holiday file {path}.") from None
    days: set[date] = set()
    problems: list[str] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        first = line.split(",", 1)[0].strip()
        if first.lower() == "date":  # a CSV header line
            continue
        try:
            days.add(date.fromisoformat(first))
        except ValueError:
            problems.append(f"line {number}: '{first}' is not a date (write it as YYYY-MM-DD)")
    if problems:
        raise CalendarError(f"The holiday file {path} has {len(problems)} bad line(s): " + "; ".join(problems[:10]))
    return days


@dataclass(frozen=True)
class TradingCalendar:
    holidays: frozenset[date] = frozenset()
    close: time = time(15, 30)
    tz: tzinfo = _FIXED_ZONES[DEFAULT_TIMEZONE]

    @classmethod
    def from_settings(cls, holidays_file: Path | None = None, close_time: str = DEFAULT_CLOSE,
                      timezone_name: str = DEFAULT_TIMEZONE) -> "TradingCalendar":
        days = read_holidays(holidays_file) if holidays_file is not None else set()
        return cls(frozenset(days), parse_close_time(close_time), get_timezone(timezone_name))

    def is_trading_day(self, day: date) -> bool:
        return day.weekday() < 5 and day not in self.holidays

    def next_trading_day(self, day: date) -> date:
        """The closest trading day strictly after `day`."""
        for count in range(1, _SEARCH_LIMIT_DAYS + 1):
            candidate = day + timedelta(days=count)
            if self.is_trading_day(candidate):
                return candidate
        raise CalendarError(f"No trading day found within {_SEARCH_LIMIT_DAYS} days after {day}; check the holiday file.")

    def session_end(self, day: date) -> datetime:
        """When the session of `day` ends, as a timezone-aware moment."""
        return datetime.combine(day, self.close, self.tz)

    def entry_date_for(self, logged_at: datetime) -> date:
        """The first trading session that ends after `logged_at`: today when logged before today's close, else the next one."""
        moment = logged_at.astimezone(self.tz)
        day = moment.date()
        if self.is_trading_day(day) and moment < self.session_end(day):
            return day
        return self.next_trading_day(day)
