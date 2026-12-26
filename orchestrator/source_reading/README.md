# source_reading

Opens the sources that `research_providers` has found, keeps their text, takes quotes that match the questions, and shows where
two sources differ. Status: **implemented, unit-tested on made-up pages; small live runs OBSERVED (below).** Python standard
library only; PDFs need the optional module `pymupdf`. `production` uses it in its research stage when a topic is set.

**It does not understand anything.** Quotes are chosen by matching words. Every fact in the packet is a quote with its page and
its place, stays `unverified`, and needs a person to judge it.

## Use

```python
from source_reading import build_report, read_sources, save_report, to_packet
reading = read_sources(report.sources, ["Which temperature is needed for fruiting?"], "research/pages", topic="oyster mushrooms")
packet = to_packet(reading)              # for creative_director.ResearchContext.from_packet
save_report(build_report(reading, "research/pages", found=report.to_dict()), "research")      # report.json and report.md
```

```
python -B -m source_reading read --report research_report.json --question "..." --folder pages [--out new.json]
python -B -m source_reading read --url https://... --question "..." --folder pages
python -B -m source_reading report --reading new.json --folder pages [--report research_report.json] --out new_folder
```

Exit codes: 0 there is at least one quote, 1 there is none, 2 bad input. `--out` never overwrites. Ask in the language of the source: an
English question finds nothing on a Croatian page.

| State of a source | Meaning |
|---|---|
| `found` | known, not opened: the limit was reached, or it is a discussion (`LEAD_ONLY`) |
| `failed` | could or may not be opened; `reason` says why: `ROBOTS_REFUSED`, `ACCESS_REFUSED`, `RATE_LIMITED`, `TIMEOUT`, `TYPE_NOT_READABLE` (also a PDF without the reader), `NO_TEXT` (also a scanned PDF), `RETRACTED`, `SAME_PAGE`, `SAME_TEXT` ... |
| `fetched` | the text is stored, nothing in it matched the questions |
| `read` | quotes were taken from it |

## Rules

- **Network** (`web.py`): https only; the address behind the name must be public and is the one connected to, so a name cannot lead
  into the home network; redirects are checked again; `robots.txt` is respected and an unreadable one means no; 4 MB and 20 s per
  request (15 MB for a PDF), 40 requests and 180 s per run, 1 s between requests to a host (or its `Crawl-delay`, at most 30 s). Host names with letters outside a-z are refused. No cookies, login, proxy
  or e-mail. 429 and 503 are asked at most three times, silence twice, as late as `Retry-After` says; a site that wants more than
  30 s is left alone for the rest of the run. `Reading.retries` counts them. Paywalls and refusals are not worked around.
- **Text** (`extract.py`): menus, scripts, reference lists, footnote numbers and parts hidden by an attribute or a well-known class are left out, and so is struck-out text (`<del>`, `<s>`); words are not changed. `10<sup>6</sup>` is kept as
  `10^6`. Where a formula, an embedded object or, inside a sentence, a button stood the text says `[left out]`, and that sentence is never quoted. Rules in a
  style sheet are not evaluated, so text hidden that way can be read as visible. The
  date is the one the page states. Pages that need JavaScript give `NO_TEXT`.
- **PDF** (`pdf.py`): at most 60 pages, taken apart in a separate process with limits (60 s, 800 MB), up to the list of references (known by its heading and by years
  in the entries after it; an appendix behind it is not read). A quote keeps its page number, and `cut` marks one that does not begin or end like a sentence, because a page or column break may have cut it. What was left out is in `notes`. A hyphen at the end of a line stays, so a word split there is not found by its stem.
- **About the page**: author, publisher, dates, language and main address come from meta tags, JSON-LD, `<html lang>` and
  `<link rel=canonical>`; `came_from` names the place. What the page does not state is taken from the index that found it, and marked so, or
  stays empty. Of several objects in a data block only the one with this page's address counts. A single article without an address counts when the page's own entry points to it, when its
  title is the page's title, or when neither a title nor such an entry speaks against it; otherwise nothing is stated. `itemprop` attributes are not used. Only the language is worked out from the words when it is missing (hr, en, de; Bosnian and Montenegrin look like hr; a short Croatian text without a typically Croatian word gives nothing); it is then marked
  "detected" and not used for reading numbers. A main address counts only when it is https, on the same site and not the front page.
- **One page, several addresses**: the same address, main address or text counts once (`SAME_PAGE`, `SAME_TEXT`). A shared main address needs nearly the same text too.
  A work whose title says that it was retracted is not quoted.
- **Articles in parts**: `rel=next` is followed on the same host, at most 5 parts, only when the address is the first one plus a page number
  (many sites use `rel=next` for the next article). The parts count as requests. A part that failed for a passing reason is asked for again in the next run.
- **Kind of source** (`kinds.py`): primary, academic, journalism, reference, commentary, social or unknown, with the reason. The address rules of
  `research` decide; only where they know nothing do the index and the page's own words count, marked "not checked". It says nothing about quality.
- **Statements** (`statements.py`): exact slices of the stored text with position and text hash; `holds()` checks them again. Rare
  words of a question weigh more, and a question that says more than the topic needs a sentence that shares some of that, so naming the subject is not an answer. Sentences that address software are left out and counted.
- **Questions for a number** ("how large", "how old", "how many", "what is the size of", "koliko", "kolika je"): sentences that state a number go first, and among them those that state the size that was asked
  for; the size word itself need not stand in them. A year alone is a number only for "how old" (rarely one before a noun is taken for a count: "2019 season"); "Figure 3" and "[12]" are none. Numbers written as words are mostly not seen ("ninety years old").
- **Differences**: two sites, shared words, and amounts of the same kind that do not meet (converted units, 5 % slack), or one
  sentence denies. A hint: they may speak of different conditions. Sources that agree are not proof either.
- **Stored pages** are used again, so a stopped run continues without new requests. A file changed afterwards is fetched again.
  They are other people's texts: keep them on this computer, quote briefly, name the source.

- **Report** (`report.py`): each question with its quotes (source, author, publisher, date, place), where sources differ, what stayed open, what was
  found and not read and why, and what a person must check. It says how much of the search was made. Quotes with the same words on
  two sites are named as probably one origin; a text that was reworded is not noticed. Every quote is compared with the stored page again; one that is not there word
  for word is left out and named. If a quote and the page with its checksum are both changed to match, that is not noticed. Search results are listed by title only, never quoted.

## Observed

2026-12-24, live, neutral topic, three encyclopaedia pages: the first run took lines from reference lists and every sentence that
named the species; both are fixed and tested. After that, two pages gave five quotes about substrates (four relevant, one not), and the temperature question was
reported as unanswered, which is right: the pages do not say it.

2026-12-25, live, 13 requests: English and Croatian Wikipedia, a news article found by GDELT, a journal page behind a DOI and a PDF. All five were
opened; authors, publishers, dates, kinds and main addresses were taken as the pages state them; the news page declared that it is not free, and that
was noted; the PDF (another subject, only to try the reader) gave 10 pages up to its references. The first result was bad: four sentences about cooking as
an answer to a question about substrates. The word rule was changed (above) and run again on the stored pages: two quotes about where the mushroom grows, and the temperature question stayed open, which is right. The
Croatian address was a disambiguation page, so it gave nothing. Wikipedia states the day an article was created as its publication date.

NOT TESTED live: 429 with `Retry-After`, an article in parts, a scanned PDF.

## Limits

No JavaScript, no paywalled text, no tables as tables. Word matching misses an answer in other words and can take a sentence that
shares words but not the subject. Differences in words without numbers or a denial are not noticed. Who is right is never decided.
