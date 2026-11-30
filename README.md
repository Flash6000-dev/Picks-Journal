# picks-journal

[![tests](https://github.com/Flash6000-dev/Picks-Journal/actions/workflows/tests.yml/badge.svg)](https://github.com/Flash6000-dev/Picks-Journal/actions/workflows/tests.yml)

A personal record-keeping tool. It does not recommend stocks. Not investment advice.

*How it was built:* Designed by the owner; the code was written by AI agents under the owner's direction.

## What it does

A stock tip can feel brilliant and still be luck. This tool lets you write each pick down **before** you know what happens, and
then, much later, shows honestly how it did compared with simply holding a benchmark (for example an index fund) over exactly the
same days.

- **Append-only log.** Every pick, and every withdrawal, is one line added to a file (`journal.jsonl`). Lines are never edited,
  reordered or deleted, and each one is flushed to disk as it is written. The state of every pick is worked out from the log.
- **Fixed entry rule.** The entry price is the close of the first trading session that ends after you log the pick. You cannot
  choose the price or the date.
- **Honest withdrawals.** Withdraw a pick before its entry close and it is not counted. Withdraw it after, and it still counts, so
  losers cannot be quietly removed.
- **Four horizons.** 21, 63, 126 and 252 trading sessions after entry (about 1, 3, 6 and 12 months), each measured against the
  benchmark over exactly the same sessions.
- **Costs and tax.** A delivery round trip (buy, hold, sell) at a notional position (default 10,000) is taken off the result. A
  short-term tax estimate is shown separately.
- **Nothing dropped.** A stock whose prices stop (suspended or delisted) is frozen at its last close and flagged `FROZEN`.
- **Group summaries.** By source (who suggested it) and by reason type, including how much of the total excess came from the single
  best pick, so one lucky stock cannot carry a conclusion.
- **A built-in reminder.** Every report ends with: *No verdict before 20 picks from one source have matured at 6 months.*

It uses only the Python standard library at runtime. It makes no network calls and sends no orders.

## Why "the first close after logging"?

If you could pick the price or date afterwards, it would be easy to fool yourself by choosing a moment that looks good in
hindsight. A fixed rule that only looks forward cannot be bent.

| When you log the pick | Entry price used |
|---|---|
| Before the session closes on a trading day (including before the open) | That day's close |
| At or after the close | The next trading day's close |
| On a weekend or a holiday in your holiday list | The next trading day's close |

A pick logged at noon is "entered" at that day's close a few hours later. That is the same for every pick, so it is fair.

## Setting up on Windows

You need Python 3.11 or newer. In PowerShell, from this folder:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt     # only needed to run the tests (pytest)
pytest -q                               # run the tests
python demo\run_demo.py                 # run the demo (made-up names and prices)
```

The program itself needs no installation and no extra packages. If you like, `pip install -e .` also gives you a
`picks-journal` command; the examples below use `python -m picks_journal`, which always works from this folder.

Windows has no timezone database unless the optional `tzdata` package is installed. The default timezone (Asia/Kolkata) works
without it. For any other timezone, run `pip install tzdata`.

## Using it

Everything is kept in a data folder, `./journal-data` by default (it is git-ignored). Change it with `--data-dir DIR`.

**1. Give it prices.** You supply the prices yourself, as CSV files with a `date` and a `close` column (dates written
`YYYY-MM-DD`). Export them from any source you are allowed to use.

```powershell
python -m picks_journal import-benchmark benchmark.csv
python -m picks_journal import-prices DEMOCO democo.csv
```

Each import checks every row. If any date or number is bad, it lists the bad rows with their line numbers and stores nothing, so you
never end up with half a file. Each import replaces the prices held for that symbol, so import the whole history each time.

**2. Tell it which days the market is closed.** Weekends are always closed. Put the weekday holidays in a text file, one date
per line:

```text
2026-12-25   # a comment
```

Save it as `holidays.txt` inside your data folder (it is picked up automatically), or pass `--holidays FILE`. A small made-up
example is in `holidays.example.txt`. **Those dates are examples only; make your own list for your market and keep it up to date.**
The session close time (`--close-time`, default `15:30`) and the timezone (`--timezone`, default `Asia/Kolkata`) are settings
too.

**3. Log a pick.** `--by` says who suggested it (`me`, `friend-A`, a newsletter...). `--reason` is one of `capacity` (new factory
or plant), `results`, `orders`, `sector`, `chart`, `tip` (no reason given) or `other`.

```powershell
python -m picks_journal add DEMOCO --by friend-A --reason capacity --note "says a new plant opens in spring"
python -m picks_journal list
python -m picks_journal withdraw P0001
```

**4. Read the report** (any time; it never changes the journal):

```powershell
python -m picks_journal report
```

This prints each pick at each horizon that has happened, the summaries by source and by reason, and writes `report.csv` (one row
per pick per horizon) into the data folder. Running it twice gives identical output.

## Costs and tax

`picks_journal/costs.py` holds the charge rates (transaction tax, stamp duty, exchange and regulator fees, GST on fees, and a
per-sell depository charge) and the short-term tax rate. **They are example rates; check the current rates.** To change them, copy
`costs.example.json`, edit the numbers, and either pass it with `--costs FILE` or save it as `costs.json` in your data folder.
Brokerage is set to zero by default; set it to your own.

## The demo

`demo\run_demo.py` creates a temporary journal, imports made-up prices for fictional stocks (`DEMOCO`, `SAMPLEIND` and others)
from `demo\prices\`, logs a few fictional picks with different sources and reasons, and prints the report. It sets its own clock,
so the output does not depend on today's date, and nothing is left behind. The prices are random numbers (see
`demo\make_demo_data.py`); they are not real data and the results mean nothing.

## Honest limits

- It is a personal record, not a trading system. It gives no recommendations and places no orders.
- It needs prices that you supply. If the prices are wrong or have gaps, the report is wrong or flags it.
- Costs and tax are estimates built from example rates, at a made-up position size. Your real costs and tax will differ.
- Dividends, splits and other corporate actions are not handled. Use prices already adjusted for them, consistently, for the stock
  and for the benchmark.
- Small samples prove nothing. A handful of picks that beat the benchmark is just as likely luck. That is why the report ends with
  the 20-pick reminder, and why it shows how much of the result came from the single best pick.

## License

MIT. See `LICENSE`.
