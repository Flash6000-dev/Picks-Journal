"""A self-contained demo: fictional symbols, made-up prices, a temporary journal. Run it with:  python demo/run_demo.py

It logs a few fictional picks (different sources and reasons), imports the made-up prices from demo/prices/, and prints the
report. The clock is injected, so the output never depends on today's date.
"""

import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from picks_journal.cli import main as cli_main  # noqa: E402
from picks_journal.trading_calendar import get_timezone  # noqa: E402

TZ = get_timezone("Asia/Kolkata")

# (when it is logged, command arguments)
STEPS = [
    ("2024-01-10 11:00", ["add", "DEMOCO", "--by", "friend-A", "--reason", "capacity", "--note", "says a new plant opens soon"]),
    ("2024-01-15 18:30", ["add", "SAMPLEIND", "--by", "friend-A", "--reason", "results"]),   # after the close: next session
    ("2024-01-17 10:00", ["withdraw", "P0002"]),                                             # after its entry close: still counted
    ("2024-02-03 10:00", ["add", "EXAMPLEWORKS", "--by", "me", "--reason", "tip"]),          # a Saturday: next session
    ("2024-02-12 11:00", ["add", "GHOSTCO", "--by", "me", "--reason", "chart"]),             # stops trading later: frozen
    ("2024-03-04 10:00", ["add", "TESTMILLS", "--by", "me", "--reason", "sector"]),
    ("2024-03-04 12:00", ["withdraw", "P0005"]),                                             # before its entry close: not counted
    ("2024-06-03 10:30", ["add", "DEMOCO", "--by", "me", "--reason", "orders"]),
]


def at(text: str) -> Callable[[], datetime]:
    moment = datetime.fromisoformat(text).replace(tzinfo=TZ)
    return lambda: moment


def run_demo(say: Callable[[str], None] = print, data_dir: Path | None = None) -> int:
    with tempfile.TemporaryDirectory() as temp:
        folder = data_dir or Path(temp) / "journal-data"
        common = ["--data-dir", str(folder), "--holidays", str(HERE / "holidays.txt")]
        say("== Importing the made-up prices ==")
        imports = [["import-benchmark", str(HERE / "prices" / "benchmark.csv")]]
        for symbol in ("DEMOCO", "SAMPLEIND", "EXAMPLEWORKS", "GHOSTCO", "TESTMILLS"):
            imports.append(["import-prices", symbol, str(HERE / "prices" / f"{symbol}.csv")])
        for command in imports:
            if cli_main(common + command, say=say) != 0:
                return 1
        say("")
        say("== Logging fictional picks (the clock is set by the demo, not read from your computer) ==")
        for when, command in STEPS:
            if cli_main(common + command, say=say, now=at(when)) != 0:
                return 1
        say("")
        say("== The journal ==")
        cli_main(common + ["list"], say=say)
        say("")
        say("== The report ==")
        code = cli_main(common + ["report"], say=say)
        say("")
        say("All names and prices above are made up. This is a demo, not advice.")
        return code


if __name__ == "__main__":
    sys.exit(run_demo())
