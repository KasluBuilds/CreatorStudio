# topic_radar

From collected items to a ranked list of topics, each with its reasons, its addresses and what is not known about it. **A person chooses; nothing here
does.** Status: **implemented, unit-tested on made-up items; one live collection OBSERVED (below).** Python standard library only. Nothing in the
pipeline uses it yet. All weights and thresholds are PROPOSED.

## Use

```python
from topic_radar import choose, make_report, to_markdown
report = make_report(items, observations={item_id: [...]}, runs=runs, sources=records, interests=["uzgoj gljiva"], region="HR")
choice = choose(report, "t-...", "angle", "audience", ["question?"], by="human:Lukas")
```

```
python -B -m topic_radar report --store DIR [--interest X ...] [--region HR] [--days 45] [--measure N] --out DIR
python -B -m topic_radar choose --report FILE --topic ID --angle TEXT --audience TEXT --question Q ... --by human:NAME --out FILE
```

Exit codes: 0 written, 1 nothing to rank (the report is still written), 2 bad input or a refused choice. Nothing is ever overwritten. `report` writes
`report.json` (`topic_radar.report/1`, at most 200 topics, and beyond them every topic with an audience count; `audience` lists up to 200 of those, the asked region first, then counts of the last two days, then by the count, because the
score averages what is known and so lets an article without any count stand above a search with a small one; `health.items` says how many were not listed) and `report.md` (the first 30). It reads the store through
the package `topic_sources`. The network is used only with `--measure N`: `trends.look` is asked about at most N of the first 30 topics, only when they have
a searched phrase, an article name or two names in the title.

## Same story once

1. **Same address**: without `www`, `m`, fragment and tracking parameters.
2. **Copy**: at most 3 days apart and the same title; or nearly the same title, when one only adds a word and the summaries agree; or nearly the same summary,
   when it says what both titles say (a standing text like "follow us" does not). A title with another word or number in its place is never a copy ("lung cancer",
   "breast cancer"), nor one that says "not" where the other does not, nor is a daily column with a new text under its old title. A copy keeps its address and publisher, gets `copy_of`, and is no further
   independent publisher. The topic says of its first five copies why they are called copies.
3. **Same event**: both dated and at most 3 days apart; at least 4 shared rare words, or 3 with a number, one of them a name or number and one no name, one in both
   titles; half of one title and a quarter of the other shared. A name of two words counts once. Words that come back week after week need 5. One publisher
   writing again after a day needs half of both titles.
4. **Kept apart**, whatever they share: another place ("u Splitu", "u Zadru"), another date, magnitude, age or number of one thing ("15. kolo", "16. kolo"), titles that
   each have a number the other lacks, another single letter or number after the same word ("hepatitis A", "hepatitis B"; "Model 3", "Model Y"), and headlines of one pattern (55 % of the longer title in the same order, each with a word of its own, also a short one: gold and silver, US and UK, Zadar - Beč
   and Pula - Beč) unless one report tells what the other title says instead. In doubt two stories stay two: a missed join costs little, a wrong one invents a publisher.

Except among identical titles, which are compared with the earliest one, every pair in a topic must fit, so A~B and B~C never join A and C. A search phrase joins the topic of the articles it names when that is one topic.
Every topic of different reports lists the words it was joined by, for a person to check.

## State

| State | When |
|---|---|
| `emerging` | a daily count rises by the rule of `trends` (7 days against 28, with its check for chance), and none falls |
| `temporary_spike` | five weeks of counts with a day of 3 times the median or more in the last 14 days, and the last three days back near the usual day (their median at most 1.5 times it, none twice). Three or more peaks of similar height with quiet days between them, like a weekly programme, are no spike unless the average of the last week rises. An earlier wave, also a higher one, changes nothing. The weekly average may still say "rising"; the level is the usual one, so growth is 0.5 |
| `evergreen` | steady counts, without a fresh news event behind them |
| `established` | steady counts with new reports; or falling after five full weeks; or reports on 4 or more days over 14 days by 2 publishers (then no direction is claimed) |
| `breaking` | 3 independent publishers, all within 24 hours. The attention of editors, not of an audience |
| `not_enough_history` | 2 publishers or some counts, but too few days; the missing number of days is said. Also a jump of the last days, or a peak that is still falling (every day since, or the median of the last three days below 80 % of the three before): no direction yet. The same when nothing at all was counted in the last seven days |
| `weak_signal` | one publisher and nothing counted, only old reports, or signals that contradict each other |

One collection never gives growth. "At least 200 searches" is a level without a day and gives no direction. A missing publication date is unknown, a date in the future is not used (a date without a time counts as that whole day).

## Score

`100 * sum(weight * value) / sum(weight)` over the known parts. A part that is not known is `null`, stands under `unknown` and lowers the confidence. Below 0.4 of
known weight there is no score.

| Part | Weight | Value |
|---|---|---|
| growth | 0.25 | mean of the signals with a direction: half 0, steady 0.5, double 1 |
| recency | 0.15 | newest dated item: 1 up to a day, 0 from 14 days |
| corroboration | 0.15 | independent publishers 0, 1, 2, 3, 4, 5+: 0, 0.2, 0.5, 0.7, 0.85, 1 |
| interest_fit | 0.15 | part of the words of the best fitting interest that the texts contain; words, not meaning |
| engagement | 0.10 | strongest count on a logarithmic scale; full at 100 000 searches or views, or 1000 points or comments |
| source_reliability | 0.10 | best kind of source: primary 1, publisher 0.7, aggregator 0.5, community 0.3 |
| persistence | 0.05 | different days with a report or a count, full at 14; one day alone is unknown |
| language_region | 0.05 | 1 in the region or its language, 0.3 elsewhere |

Confidence: `high` from 0.85 known weight with growth and 2 publishers, `medium` from 0.65, else `low`; contradicting signals are always `low`.

An outage shows under Sources and at the topics it touches as missing data. When half of the sources failed in the last run, "no article about it" is unknown and not 0.

## Observed

2026-12-25, one live collection of `topic_sources` (505 items from 13 sources, `nasa` not readable): 487 topics in about 2 s. All 15 joined topics were read. The right ones include
three publishers on the mistletoe genome record and three reports on the fire in Sarajevo. One wrong join (two Webb studies on "little red dots", two days apart at one
publisher) led to the rule for one publisher writing again. Every topic was `weak_signal` or `not_enough_history`, as it must be on the first day, and without
interests most Croatian news had the same score: a first collection cannot rank much. `--measure` first asked about "Charles" for a story on King Charles and took the views of
that article for the story, so one name alone is no longer asked about. A second try asked about "United Airlinesa" and "Hrvatska Jaruna" and found nothing: names from
Croatian headlines are bent, so `--measure` helps with searched phrases and article names, seldom with headlines. News were refused with 429 each time.

## Limits

- Words only. Reports in two languages, or with other words for everything, stay apart; Croatian names that lose a vowel (Zadar, Zadra) do not meet.
- Two pieces on one subject in the same days can still be joined. The listed words are there to check that.
- Two sites of one owner, or two papers that rewrite one agency, count as two publishers. This is said at every topic with more than one.
- An outside count is about a name, which can be wider than the story.
- A topic id comes from its earliest report. It changes when an earlier report turns up or leaves the `--days` window.
- A name after `human:` is taken as given. Names of programs are refused, a lie is not noticed.
- Time for a whole report of made-up items with 30-word summaries: 2 s for 2000, 8 s for 5000, 18 s for 10 000; 3000 items with one title 2 s. A busy machine can take three times as long.
- Later news of one event with another number (10 injured, then 12) or another word in the same headline becomes a topic of its own.
