"""Delivery (buy, hold, sell) costs for one round trip of one stock, plus a short-term tax estimate. Pure functions.

THE RATES BELOW ARE EXAMPLE RATES. CHECK THE CURRENT RATES with your own broker and tax authority and edit them: either change
EXAMPLE_RATES here, or copy `costs.example.json` somewhere, edit it, and pass it with `--costs FILE` (or save it as
`costs.json` inside your data folder and it is picked up automatically).

How the charges are worked out (every line is rounded to 2 decimals, the total is the sum of the rounded lines):
  * brokerage: brokerage_pct of (buy value + sell value);
  * securities transaction tax: stt_buy_pct of the buy value and stt_sell_pct of the sell value;
  * exchange charge: exchange_txn_pct of (buy value + sell value);
  * regulator fee: regulator_fee_per_10_million per 10,000,000 of (buy value + sell value);
  * stamp duty: stamp_buy_pct of the buy value only;
  * GST: gst_pct of (brokerage + regulator fee + exchange charge);
  * depository charge: a flat amount (plus its own GST) once, on the sell.
"""

import json
from dataclasses import dataclass, fields
from pathlib import Path
from typing import NamedTuple

# Example rates; check the current rates. "pct" values are percentages: 0.1 means 0.1%.
EXAMPLE_RATES = {
    "brokerage_pct": 0.0,
    "stt_buy_pct": 0.1,
    "stt_sell_pct": 0.1,
    "exchange_txn_pct": 0.00307,
    "regulator_fee_per_10_million": 10.0,
    "stamp_buy_pct": 0.015,
    "gst_pct": 18.0,
    "dp_charge_before_gst": 13.0,
    "dp_gst_pct": 18.0,
    # Tax is shown separately and is only an estimate: a flat share of the gain after costs when the position is sold
    # within `short_term_days`; longer holds are not taxed here.
    "short_term_tax_pct": 20.0,
    "short_term_days": 365,
}

_UNIT = 10_000_000.0


class CostError(ValueError):
    """A plain-English problem with the costs settings."""


@dataclass(frozen=True)
class CostSettings:
    brokerage_pct: float = EXAMPLE_RATES["brokerage_pct"]
    stt_buy_pct: float = EXAMPLE_RATES["stt_buy_pct"]
    stt_sell_pct: float = EXAMPLE_RATES["stt_sell_pct"]
    exchange_txn_pct: float = EXAMPLE_RATES["exchange_txn_pct"]
    regulator_fee_per_10_million: float = EXAMPLE_RATES["regulator_fee_per_10_million"]
    stamp_buy_pct: float = EXAMPLE_RATES["stamp_buy_pct"]
    gst_pct: float = EXAMPLE_RATES["gst_pct"]
    dp_charge_before_gst: float = EXAMPLE_RATES["dp_charge_before_gst"]
    dp_gst_pct: float = EXAMPLE_RATES["dp_gst_pct"]
    short_term_tax_pct: float = EXAMPLE_RATES["short_term_tax_pct"]
    short_term_days: int = EXAMPLE_RATES["short_term_days"]

    @classmethod
    def from_dict(cls, values: dict) -> "CostSettings":
        names = {f.name for f in fields(cls)}
        clean = {}
        for key, value in values.items():
            if key.startswith("_"):  # notes
                continue
            if key not in names:
                raise CostError(f"Unknown costs setting '{key}'. Known settings: {', '.join(sorted(names))}.")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise CostError(f"Costs setting '{key}' must be a number that is zero or more, not {value!r}.")
            clean[key] = value
        return cls(**clean)


def load_costs(path: Path | None) -> CostSettings:
    """The example rates, or the rates in a JSON file (any setting left out keeps its example value)."""
    if path is None:
        return CostSettings()
    try:
        values = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError:
        raise CostError(f"Cannot read the costs file {path}.") from None
    except ValueError:
        raise CostError(f"The costs file {path} is not valid JSON.") from None
    if not isinstance(values, dict):
        raise CostError(f"The costs file {path} must hold one JSON object of settings.")
    return CostSettings.from_dict(values)


class DeliveryCosts(NamedTuple):
    brokerage: float
    stt: float
    exchange: float
    regulator: float
    stamp: float
    gst: float
    dp: float
    total: float


def delivery_costs(buy_value: float, sell_value: float, rates: CostSettings) -> DeliveryCosts:
    if buy_value < 0 or sell_value < 0:
        raise ValueError("a trade value cannot be negative")
    both = buy_value + sell_value
    brokerage = round(both * rates.brokerage_pct / 100, 2)
    stt = round(round(buy_value * rates.stt_buy_pct / 100, 2) + round(sell_value * rates.stt_sell_pct / 100, 2), 2)
    exchange = round(both * rates.exchange_txn_pct / 100, 2)
    regulator = round(both * rates.regulator_fee_per_10_million / _UNIT, 2)
    stamp = round(buy_value * rates.stamp_buy_pct / 100, 2)
    gst = round((brokerage + regulator + exchange) * rates.gst_pct / 100, 2)
    dp = round(rates.dp_charge_before_gst * (1 + rates.dp_gst_pct / 100), 2) if sell_value > 0 else 0.0
    total = round(brokerage + stt + exchange + regulator + stamp + gst + dp, 2)
    return DeliveryCosts(brokerage, stt, exchange, regulator, stamp, gst, dp, total)
