"""Adds up a ledger. Estimates and reported charges are never mixed, nor are currencies, and what is unknown is named."""
from __future__ import annotations

from collections import Counter
from datetime import timedelta
from decimal import Decimal
from typing import Any, Iterable, Mapping

from .ledger import TOKENS, parse_time
from .prices import PriceList, name

NONE = "(not named)"


def _covered(entries: list[Mapping[str, Any]]) -> float:
    """Seconds during which at least one entry ran. A call inside a stage, or two calls at once, are not counted twice."""
    spans = sorted((t, t + timedelta(seconds=e["duration_s"])) for e in entries if e["duration_s"] is not None for t in [parse_time(e["time"])])
    total, end = 0.0, None
    for a, b in spans:
        if end is None or a > end:
            total, end = total + (b - a).total_seconds(), b
        elif b > end:
            total, end = total + (b - end).total_seconds(), b
    return round(total, 3)


def _add(sums: dict, cur: str, value: Decimal) -> None:
    sums[cur] = sums.get(cur, Decimal(0)) + value


def group(entries: list[Mapping[str, Any]], prices: PriceList) -> dict:
    outside = [e for e in entries if e["kind"] in ("api_call", "service_call")]
    local = [e for e in entries if e["kind"] == "local_compute"]
    again = [e for e in outside if e["attempt"] > 1 or e["retry_of"]]
    calls, retries = sum(e["calls"] for e in outside), sum(e["calls"] for e in again)
    estimated, charged, missing = {}, {}, Counter()
    for e in outside:
        value, cur, gaps = prices.estimate(e)
        if value is not None:
            _add(estimated, cur, value)
        missing.update((name(e["provider"], e["model"]), g) for g in gaps)
    missing.update((name(e["provider"], e["model"]) + " (storage)", "storage is not estimated") for e in entries if e["kind"] == "storage" and e["charged"] is None)
    machine_s = _covered(local)
    machine = None
    if local and prices.hourly is None:
        missing[("local compute", "no rate per hour in the price list")] += len(local)
    elif local:
        if untimed := sum(e["duration_s"] is None for e in local):
            missing[("local compute", "duration not recorded")] += untimed
        if untimed < len(local):
            machine = Decimal(str(machine_s)) / 3600 * prices.hourly
            _add(estimated, prices.hourly_currency, machine)
    for e in entries:
        if e["charged"] is not None:
            _add(charged, e["currency"], Decimal(str(e["charged"])))
    return {
        "entries": len(entries), "calls": calls, "retries": retries, "retry_share": round(retries / calls, 4) if calls else None,
        "local_runs": len(local), "local_reruns": sum(bool(e["attempt"] > 1 or e["retry_of"]) for e in local),
        "failed": sum(e["outcome"] in ("failed", "interrupted") for e in entries),
        "fallbacks": sum(e["fallback_from"] is not None for e in entries),
        # tokens of a call are only a sum of what was reported; "unknown_in" says how many entries reported nothing
        "tokens": {t: {"known": sum(e[t] or 0 for e in outside if e[t] is not None) if any(e[t] is not None for e in outside) else None,
                       "unknown_in": sum(e[t] is None for e in outside if e["kind"] == "api_call")} for t in TOKENS},
        "wall_s": _covered(entries) if any(e["duration_s"] is not None for e in entries) else None,
        "without_duration": sum(e["duration_s"] is None for e in entries),
        "local_s": machine_s if any(e["duration_s"] is not None for e in local) else None,
        "estimated": {c: float(v) for c, v in sorted(estimated.items())},
        "estimated_local": {} if machine is None else {prices.hourly_currency: float(machine)},        # already part of `estimated`
        "charged": {c: float(v) for c, v in sorted(charged.items())},
        "charge_not_reported": sum(e["calls"] for e in outside if e["charged"] is None),
        "unknown": [{"what": w, "why": y, "entries": n} for (w, y), n in sorted(missing.items())],
    }


def summarize(entries: Iterable[Mapping[str, Any]], prices: PriceList | None = None, problems: Iterable[str] = ()) -> dict:
    """`entries` may come from several ledgers. `problems` (from Ledger.read) are carried along, so a sum never hides a lost line."""
    entries, prices = list(entries), prices or PriceList()

    def by(key) -> dict:
        found: dict[str, list] = {}
        for e in entries:
            found.setdefault(key(e) or NONE, []).append(e)
        return {k: group(v, prices) for k, v in sorted(found.items())}
    return {"total": group(entries, prices), "by_job": by(lambda e: e["job"]), "by_stage": by(lambda e: e["stage"]),
            "by_provider": by(lambda e: e["provider"]), "by_model": by(lambda e: name(e["provider"], e["model"]) if e["model"] else None),
            "old_prices": list(prices.old), "problems": list(problems)}


def _money(sums: Mapping[str, float]) -> str:
    return " + ".join(f"{v:.2f} {c}" if v >= 1 or v == 0 else (f"{v:.6f} {c}" if v >= 0.000001 else f"under 0.000001 {c}") for c, v in sums.items())


def _time(s: float | None) -> str:
    return "time unknown" if s is None else f"{s:.1f} s" if s < 90 else f"{s / 60:.1f} min" if s < 5400 else f"{s / 3600:.1f} h"


def _line(label: str, g: Mapping[str, Any]) -> str:
    parts = [f"{g['calls']} call(s)"] if g["calls"] else []
    parts += [f"{g['local_runs']} local run(s)"] if g["local_runs"] else []
    parts += [f"{g['retries']} retried ({g['retry_share']:.0%})"] if g["retries"] else []
    parts += [f"{g['local_reruns']} local rerun(s)"] if g["local_reruns"] else []
    parts += [f"{g['failed']} failed"] if g["failed"] else []
    parts += [f"{g['fallbacks']} fallback(s)"] if g["fallbacks"] else []
    parts.append(_time(g["wall_s"]))
    at_least = "at least " if g["unknown"] else ""
    parts.append(f"estimate {at_least}{_money(g['estimated'])}" if g["estimated"] else "estimate unknown")
    parts.append(f"charged {_money(g['charged'])}" if g["charged"] else "no charge reported")
    return f"  {label}: " + ", ".join(parts)


def render(s: Mapping[str, Any]) -> str:
    t = s["total"]
    if not t["entries"]:
        out = ["Nothing is recorded. That does not mean it was free."]
    else:
        out = ["Estimates come from your price list; only a charge is an amount a provider reported. Never add the two.", _line("total", t)]
        for k in TOKENS:
            v = t["tokens"][k]
            if v["known"] is not None or v["unknown_in"]:
                out.append(f"  {k.replace('_', ' ')}: {'unknown' if v['known'] is None else v['known']}" +
                           (f" ({v['unknown_in']} entries did not report it)" if v["unknown_in"] and v["known"] is not None else ""))
        if t["estimated_local"]:
            out.append(f"  of the estimate, local compute: {_money(t['estimated_local'])} for {_time(t['local_s'])}")
        if t["charge_not_reported"]:
            out.append(f"  {t['charge_not_reported']} outside call(s) came without a charged amount")
        for title, key in (("By job", "by_job"), ("By stage", "by_stage"), ("By provider", "by_provider"), ("By model", "by_model")):
            out += ["", title] + [_line(k, g) for k, g in s[key].items()]
        if t["unknown"]:
            out += ["", "Not in the estimate"] + [f"  {u['what']}: {u['why']} ({u['entries']} entries)" for u in t["unknown"]]
    if s["old_prices"]:
        out += ["", "Old prices, check them"] + [f"  {x}" for x in s["old_prices"]]
    if s["problems"]:
        out += ["", "Problems in the ledger"] + [f"  {x}" for x in s["problems"]]
    return "\n".join(out)
