# source_reading

Opens the sources that `research_providers` has found, keeps their text, takes quotes that match the questions, and shows where
two sources differ. Status: **implemented, unit-tested on made-up pages; small live runs OBSERVED (below).** Python standard
library only. `production` uses it in its research stage when a topic is set.

**It does not understand anything.** Quotes are chosen by matching words. Every fact in the packet is a quote with its page and
its place, stays `unverified`, and needs a person to judge it.

## Use

```python
from source_reading import read_sources, to_packet
reading = read_sources(report.sources, ["Which temperature is needed for fruiting?"], "research/pages", topic="oyster mushrooms")
packet = to_packet(reading)              # for creative_director.ResearchContext.from_packet
```

```
python -B -m source_reading read --report research_report.json --question "..." --folder pages [--out new.json]
python -B -m source_reading read --url https://... --question "..." --folder pages
```

Exit codes: 0 something was read, 1 nothing was, 2 bad input. `--out` never overwrites. Ask in the language of the source: an
English question finds nothing on a Croatian page.

| State of a source | Meaning |
|---|---|
| `found` | known, not opened (the limit was reached) |
| `failed` | could or may not be opened; `reason` says why: `ROBOTS_REFUSED`, `ACCESS_REFUSED`, `TYPE_NOT_READABLE` (PDF: open it yourself), `NO_TEXT`, `RETRACTED`, `SAME_TEXT` ... |
| `fetched` | the text is stored, nothing in it matched the questions |
| `read` | quotes were taken from it |

## Rules

- **Network** (`web.py`): https only; the address behind the name must be public and is the one connected to, so a name cannot lead
  into the home network; redirects are checked again; `robots.txt` is respected and an unreadable one means no; 4 MB and 20 s per
  request, 40 requests and 180 s per run, 1 s between requests to a host (or its `Crawl-delay`, at most 30 s). Host names with letters outside a-z are refused. No cookies, login, proxy
  or e-mail. Paywalls and refusals are not worked around.
- **Text** (`extract.py`): menus, scripts, reference lists, footnote numbers and parts hidden by an attribute or a well-known class are left out; words are not changed. Rules in a
  style sheet are not evaluated, so text hidden that way can be read as visible. The
  date is the one the page states. Pages that need JavaScript give `NO_TEXT`.
- **Statements** (`statements.py`): exact slices of the stored text with position and text hash; `holds()` checks them again. Rare
  words of a question weigh more, so naming the subject is not an answer. Sentences that address software are left out and counted.
- **Differences**: two sites, shared words, and amounts of the same kind that do not meet (converted units, 5 % slack), or one
  sentence denies. A hint: they may speak of different conditions. Sources that agree are not proof either.
- **Stored pages** are used again, so a stopped run continues without new requests. A file changed afterwards is fetched again.
  They are other people's texts: keep them on this computer, quote briefly, name the source.

## Observed

2026-12-24, live, neutral topic, three encyclopaedia pages: the first run took lines from reference lists and every sentence that
named the species; both are fixed and tested. After that, two pages gave five quotes about substrates (four relevant, one not), and the temperature question was
reported as unanswered, which is right: the pages do not say it.

## Limits

No PDF, no JavaScript, no paywalled text, no tables as tables. Word matching misses an answer in other words and can take a sentence that
shares words but not the subject. Differences in words without numbers or a denial are not noticed. Who is right is never decided.
