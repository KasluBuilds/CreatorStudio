# trends

How much attention a topic gets, counted by others, and whether that changed. Then a short brief: what was measured, and apart from it a
suggestion that says it is one. Status: **implemented, unit-tested on made-up answers; small live runs OBSERVED (below).** Python standard
library only, no key. Nothing in the pipeline uses it yet.

Trends inform. They never pick a topic, and nothing here says that a video would be popular.

## Use

```python
from trends import build_brief, look, open_client, to_markdown
signals = look("uzgoj bukovača", articles={"en": "Oyster mushroom", "hr": "Gljive"}, words="oyster mushroom", client=open_client(cache_dir="cache"))
brief = build_brief("uzgoj bukovača", signals, interests=["growing mushrooms at home"])      # a dict; to_markdown(brief) for people
```

```
python -B -m trends look "<topic>" [--article hr=NAME] [--words "english words"] [--interest I ...] [--cache-dir DIR] [--out new.json]
python -B -m trends top [--edition hr] [--interest I ...] [--limit N] [--cache-dir DIR] [--out new.json]
```

Exit codes: 0 at least one signal has numbers (they may be too few, and a counted 0 is a number), 1 none has, 2 bad input. `--out` never overwrites. `top` lists the most viewed
Wikipedia articles of the newest day, for finding topics; one day says nothing about a direction.

| Signal | What is counted | Not to be read as |
|---|---|---|
| `wikipedia-en`, `wikipedia-hr` | daily views of one article by people (Wikimedia leaves known bots out) | viewers, or interest in a video |
| `news` | news articles that contain all the words, as a share of all that GDELT watched that day | popularity: it is the attention of editors |
| `hackernews` | stories with all the words in the title | the public: it is one technical community |

Every signal carries what was counted, by whom, the unit, both periods, the day it was fetched, the raw daily numbers, the change and a state:
`rising`, `steady`, `falling`, `too_little` or `unavailable`, with the reason.

## Rules

- **Direction**: the last 7 days with numbers against the 28 before. Rising from +25 %, falling from -20 %, and the median day must have moved as far,
  so one unusual day is no trend. `too_little` when both periods together count fewer than 50, when more than 1 of the 7 or 4 of the 28 days have no number, when the newest number is over 5
  days old, or when chance alone could explain the difference. The thresholds are PROPOSED.
- **News are compared as shares.** A day on which GDELT watched nothing, or gives no total while other days have one, is a day without a number, never a 0.
- **Words**: news and Hacker News are asked for exactly the words named as the subject. When one cannot be sent (GDELT takes none under three letters, small
  words like "how" and "the" are removed, "C++" would become "c", at most 12 words), the signal is `unavailable` and names it, because the rest would be another subject. Give other words with `--words`.
- Signals are never added up into one score.
- **The article is not guessed**: the name must be an article or lead to one. Otherwise the signal is `unavailable` and names what the search
  offers. For a topic in Croatian give the English name with `--article en=...` and `--words`.
- **Fit**: an interest the creator named shares a word with the topic or the article. Word overlap only. Without interests no fit is claimed.
- **Network**: the client of `research_providers` (https, exact hosts, no cookies, generic name, 429 and 503 asked three times). 15 requests and
  120 s per run, 5 s between requests to GDELT. `look` costs at most 6 requests, `top` 1 to 3. Text that looks private is not sent. The cache keeps the searched words on disk until the folder is removed.
- `sources.py` uses its own copy of the client module because the allowlist there is closed. When `Client(extra_hosts=...)` is on main, `_own_client` can go.

## Observed

2026-12-25, live, 14 requests in three runs, retries included. "oyster mushroom": the English name leads to the article Pleurotus, 548 views in 7 days, steady; news 15 articles in 35
days and Hacker News 0 stories, both `too_little`; the Croatian name "Bukovača" stands for several things, so nothing was measured. "mushroom": GDELT refused three
times with 429, and the signal said `unavailable`. The Croatian article "Gljive" was first called falling by 71 % because of one day with 531 views
a month ago, against about 10 on others; that is why the median day counts now (checked again on the same numbers: steady). `top hr` gave the list of the day before.

## Limits

- Views that come through a redirect are counted by Wikimedia under the redirect's own name and are missing here.
- Seasons and holidays are not taken into account: compare with last year yourself. A day without a number may be a day with no views.
- News words are matched as words; an article can contain them and be about something else.
- A topic with more than 1000 Hacker News stories in 35 days is `unavailable`.
- YouTube and Google Trends are not used; this package takes only open interfaces without a key.
