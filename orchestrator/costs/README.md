# costs

What a production job used and what that cost. Status: **implemented, unit-tested with made-up numbers; called by `production` at the end of a run, never used with a real price list or a real bill.**

```
python -B -m costs show Projects/my-video --prices prices.json      (several project folders are added up)
python -B -m costs record Projects/my-video --kind service_call --stage research --provider acme --charged 0.5 --currency EUR
python -B -m costs import-stages Projects/my-video
python -B -m costs import-claude Projects/my-video session.jsonl --provider anthropic --stage creative_plan
python -B -m costs check Projects/my-video --prices prices.json
```

In the pipeline:

```python
recorder = Recorder(project.dir, project.dir.name, warn=ctx.warn)
with recorder.measure("creative_plan", kind="api_call", provider="acme", model="fast") as m:
    answer = call()
    m.set(input_tokens=1200, output_tokens=80)          # only what the provider reported
```

The entry is written also when the body raises. A second attempt passes `attempt=2, retry_of=m.id`, another provider `fallback_from="acme/fast"`.

**Ledger.** `Projects/<slug>/costs/ledger.jsonl`, only ever added to. Fields: `id, time` (start)`, job, stage, kind, provider, model, input_tokens, output_tokens, cached_tokens,
cache_write_tokens, calls, attempt, retry_of, fallback_from, duration_s, charged, currency, outcome, note`.

- `null` means nobody reported it. It is counted as unknown, never as 0.
- `input_tokens` are those billed at the full input price. If a provider counts cached tokens inside the input, subtract them first.
- `charged` is only for an amount the provider itself reported as billed. Claude Code's own `total_cost_usd` is an estimate and is not imported.
- Text is one short line. Known shapes of keys and passwords are refused; a key of an unknown shape is not recognised. Prompts, paths and addresses are not recognised either; do not put them in `note`.
- A cut-off or damaged line is named by `show` and `check` and is not in the sums. The next entry starts on a line of its own.

**Prices.** The code contains none. You write the file; the numbers here are **invented**:

```json
{"schema": 1,
 "prices": [{"provider": "acme", "model": "fast", "currency": "EUR", "input_per_million": 111, "output_per_million": 222, "cached_per_million": 33,
             "cache_write_per_million": 44, "source": "https://example.com/prices", "date": "2026-12-01"},
            {"provider": "acme", "model": null, "currency": "EUR", "per_call": 9.99, "source": "https://example.com/prices", "date": "2026-12-01"}],
 "local_compute": {"rate_per_hour": 77, "watts": 1000, "price_per_kwh": 5.55, "currency": "EUR", "source": "own assumption", "date": "2026-12-01"}}
```

- Provider and model must match exactly (upper and lower case do not matter); `model: null` is for calls without a model, not for all models. A missing price is named under "Not in the estimate".
- A price read more than 90 days ago is flagged and still used. Earlier jobs are estimated with the prices of the file you give, not those of their day.
- `local_compute` is optional: a rate per hour, or watts with the electricity price, or both. Its result is an estimate.

**Summary.** Estimates and charges are two separate figures for the same work; do not add them. Every currency has its own sum.
Time is the time during which something ran: a call inside a stage or two calls at once count once. Therefore the times and local estimates of the groups can add up to more than the total.

Limits: no prices per minute of audio, per image or per gigabyte (use `per_call` or `charged`); one local machine; a wrong entry can only be corrected by hand;
Several projects shown together: a call that was imported into more than one counts once, for the project named first. A Claude message imported before it was finished keeps "output tokens not reported", also after a second import. Web searches of the provider are named at the import, not priced; all cache writes share one price.

`import-stages` knows whole stages to the second, and a stage that waits for a person or a network also counts as machine time; with a subscription the estimate shows list prices, not what you pay.
