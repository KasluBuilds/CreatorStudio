"""The price list: a JSON file the user writes. The code knows no price of its own, and a price that is not listed is unknown."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Mapping

from .ledger import CostError, amount, currency

SCHEMA = 1
OLD_AFTER_DAYS = 90
PER_MILLION = {"input_tokens": "input_per_million", "output_tokens": "output_per_million",
               "cached_tokens": "cached_per_million", "cache_write_tokens": "cache_write_per_million"}
_PRICE = {"provider", "model", "currency", "source", "date", "per_call", *PER_MILLION.values()}
_LOCAL = {"rate_per_hour", "watts", "price_per_kwh", "currency", "source", "date"}


def _origin(row: Mapping[str, Any], what: str, today: date) -> date:
    if not isinstance(row.get("source"), str) or not row["source"].strip():
        raise CostError(f"{what}: source is missing (the address where the price was read)")
    try:
        day = date.fromisoformat(row["date"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CostError(f"{what}: date must be the day the price was read, YYYY-MM-DD") from exc
    if day > today + timedelta(days=1):
        raise CostError(f"{what}: the date {day} lies in the future")
    return day


def _row(row: Any, allowed: set, what: str) -> Mapping[str, Any]:
    if not isinstance(row, Mapping):
        raise CostError(f"{what} must be an object")
    if extra := sorted(map(str, set(row) - allowed)):
        raise CostError(f"{what}: unknown field(s) {', '.join(extra)}")
    currency(row.get("currency"))
    return row


def _key(provider: str | None, model: str | None) -> tuple[str, str]:
    return (provider or "").strip().casefold(), (model or "").strip().casefold()


@dataclass(frozen=True)
class PriceList:
    rows: Mapping[tuple, Mapping[str, Any]] = field(default_factory=dict)
    hourly: Decimal | None = None               # local compute: rate per hour plus electricity
    hourly_currency: str | None = None
    old: tuple[str, ...] = ()                   # prices read longer ago than OLD_AFTER_DAYS

    @classmethod
    def from_dict(cls, data: Any, today: date | None = None) -> "PriceList":
        today = today or datetime.now(timezone.utc).date()
        if not isinstance(data, Mapping) or data.get("schema") != SCHEMA or not isinstance(data.get("prices", []), list):
            raise CostError(f'a price list is an object with "schema": {SCHEMA} and a list "prices"')
        if extra := sorted(map(str, set(data) - {"schema", "prices", "local_compute"})):
            raise CostError(f"price list: unknown field(s) {', '.join(extra)}")
        rows, old = {}, []

        def aged(day: date, what: str) -> None:
            if (today - day).days > OLD_AFTER_DAYS:
                old.append(f"{what}: price read on {day}, {(today - day).days} days ago")
        for n, raw in enumerate(data.get("prices", []), 1):
            row = _row(raw, _PRICE, f"price {n}")
            if not isinstance(row.get("provider"), str) or not row["provider"].strip() or not isinstance(row.get("model"), (str, type(None))):
                raise CostError(f"price {n}: provider must be text, model text or null")
            what = name(row["provider"], row.get("model"))
            numbers = [k for k in ("per_call", *PER_MILLION.values()) if row.get(k) is not None]
            for k in numbers:
                amount(row[k], f"{what}: {k}")
            if not numbers:
                raise CostError(f"{what}: no price given")
            key = _key(row["provider"], row.get("model"))
            if key in rows:
                raise CostError(f"{what} is listed twice")
            rows[key] = row
            aged(_origin(row, what, today), what)
        hourly = cur = None
        if data.get("local_compute") is not None:
            row = _row(data["local_compute"], _LOCAL, "local_compute")
            given = {k: Decimal(str(amount(row[k], f"local_compute: {k}"))) for k in ("rate_per_hour", "watts", "price_per_kwh") if row.get(k) is not None}
            if ("watts" in given) != ("price_per_kwh" in given) or not given:
                raise CostError("local_compute needs rate_per_hour, or watts together with price_per_kwh, or all three")
            hourly = given.get("rate_per_hour", Decimal(0)) + given.get("watts", Decimal(0)) / 1000 * given.get("price_per_kwh", Decimal(0))
            cur = row["currency"]
            aged(_origin(row, "local_compute", today), "local compute")
        return cls(rows, hourly, cur, tuple(old))

    def estimate(self, e: Mapping[str, Any]) -> tuple[Decimal | None, str | None, list[str]]:
        """(amount, currency, what is missing) for one call at list price. A known part counts even when another part is missing."""
        row = self.rows.get(_key(e["provider"], e["model"]))
        if row is None:
            return None, None, ["no price in the list" if self.rows else "no price list"]
        total, missing, known = Decimal(0), [], False
        by_tokens = any(row.get(k) is not None for k in PER_MILLION.values())
        for tokens, per in PER_MILLION.items():
            n, price = e[tokens], row.get(per)
            label = tokens.replace("_", " ")
            if n is None:
                if price is not None or (by_tokens and tokens in ("input_tokens", "output_tokens")):
                    missing.append(f"{label} not reported")
            elif n and price is None:
                missing.append(f"no price for {label}")
            elif price is not None:
                total, known = total + Decimal(str(price)) * n / 1_000_000, True
        if row.get("per_call") is not None:
            total, known = total + Decimal(str(row["per_call"])) * e["calls"], True
        return (total, row["currency"], missing) if known else (None, None, missing or ["no price applies"])


def name(provider: str | None, model: str | None) -> str:
    return "/".join(x for x in (provider, model) if x) or "(not named)"


def load_prices(file: str | os.PathLike, today: date | None = None) -> PriceList:
    try:
        with open(file, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (ValueError, RecursionError) as exc:
        raise CostError(f"the price list is not readable JSON: {exc}") from exc
    return PriceList.from_dict(data, today)
