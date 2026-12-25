# Live research providers (M-RSR-02)

Concrete sources for the `research` package, and a builder that turns a topic into a packet for the Creative Director.
Status: **implemented and unit-tested on synthetic answers; one small live run OBSERVED (below).** Standard library only.

## Use

```python
from research_providers import build_packet
packet, report = build_packet("Pleurotus ostreatus cultivation", questions=("Which substrates are used?",))
```

Without `transport` the real network is used; tests pass a fake. Optional: `budget=Budget(...)`,
`languages=("hr", "en")` (Wikipedia editions), `cache_dir`, `audience`, `topic_kind`. `search_topic(...)` returns only the report.
Off unless asked for: `also=("news", "community")`, `searxng="https://..."` (the user's own web search), and
`forms=("oyster mushroom cultivation", "Pleurotus ostreatus")`: other wordings to search as they are. Nothing here translates; the
topic and questions stay as asked, `report.queries` lists what was searched, and each source's `found_by` says which provider and words found it.

From `orchestrator/`:

```
python -B -m research_providers search "<topic>" [--question Q] [--lang hr] [--form TEXT] [--also news] [--also community] [--searxng ADDRESS] [--cache-dir DIR] [--out new.json]
python -B -m research_providers packet "<topic>" [same options]
```

`packet` writes `{"packet": ..., "report": ...}`. Exit codes: 0 result (an empty or partial one says so), 1 no source
could be searched, 2 bad input. `--out` never overwrites.

## What you get, and what you do not

- **No claims.** The search collects metadata; nobody has read the sources. Writing a claim would mean inventing what a
  source says, so `packet["facts"]` is always empty and nothing is ever verified. The packet carries the caller's open
  questions and plain statements of what is missing. A person or model that has read a source adds claims through
  `research.BriefBuilder`.
- **Sources are in the report, not in the packet.** The contract `research->creative_director/0.3` carries a source only
  as part of a claim. `report.sources` lists them as `unread_lead`, `report.background_topics` lists the encyclopaedia
  topics among them.
- `report.status`: `ok`; `partial` (something failed or was cut short; check `sources`, it may be empty); `empty` (every
  search worked, nothing usable found); `failed` (no source could be searched). The report also holds every search, rejected record and failure. Only an
  unusable topic or language raises (`InputRejected`, with a code).
- There is no relevance score, because that needs the creator's interests.

| Provider | Source | Notes |
|---|---|---|
| `wikipedia-hr`, `wikipedia-en` | MediaWiki search | `published` stays unknown; the last edit is reported as `last_edited`. Also a `DiscoveryProvider` for topics related to a query; it does not know trends |
| `crossref` | Crossref works | address is the DOI link; date precision as stated; retractions from `updated-by` |
| `europepmc` | Europe PMC | biology and mycology; retractions from the publication type |
| `arxiv` | arXiv Atom | date of the first version; a journal DOI is recorded as another version, not as the preprint's DOI |
| `gdelt-news` (`also`) | GDELT DOC 2.0, news of about three months | states when it saw an article (`seen_on`), not when it was published; words under three letters are not sent |
| `hackernews` (`also`) | Hacker News (Algolia) | the hit is the discussion: `lead_only`, never evidence; `links_to` is the page it is about. Points and counts are not kept |
| `searxng` (option) | a SearXNG instance the user names | https only, no default address; the instance must allow the JSON format. Search result pages of other engines are never read |

Peer review is always "unknown": none of these answers states it. Language is known only for Wikipedia. The declared
type is set only when the index states the kind: Europe PMC `research-article` without a review, editorial, notice or
similar kind beside it, preprints, and reference works. Crossref's `journal-article` and `dataset` also cover editorials,
retraction notes and recommendation records, so they leave it unset. The `research` package classifies by address, so DOI links and Europe PMC pages rank as
leads (tier D).

## Network rules (`client.py`)

- https only, five exact hosts (`ALLOWED_HOSTS`) plus those of the providers that were asked for (`Client(extra_hosts=...)`), redirects only within the same host, no cookies, no credentials.
- 20 s per request, 4 MB per answer, no compression accepted. At most 25 requests, 20 searches and 180 s per run by default.
- 1 s between requests to a host (arXiv 3 s, GDELT 5 s). 429 and 503 are retried twice, honouring `Retry-After`; if a host asks for
  more than 30 s, the request fails and the host is left alone for the rest of that pause.
- XML must be UTF-8 and must not contain a DOCTYPE or an entity declaration.
- Client name `CreatorStudio-research/0.1`; no e-mail (so not Crossref's "polite" pool), no person, no file name.
- Only the words of the topic and questions are sent, in lower case, without punctuation and question words, at most 12.
  Words that do not fit are reported (`QUERY_CUT`). A question made only of question words is not searched.
- Text that looks like an e-mail, web address, host, path, file name, vendor token or labelled secret (`password: x`,
  `api_key=x`, `lozinka: x`) is refused with `QUERY_PRIVATE`. This is pattern matching and has limits. **Not recognised, and
  therefore sent:** a person's name, a secret without a label, `key: word` when the value is only letters (so that
  "Mushroom key: species" works), a path with a single slash (`Projects/x`, like `TCP/IP`), and a host or file whose ending
  is longer than six letters. Some harmless text is refused too, such as `Node.js`. The caller decides what the topic says.
- The cache (only with `cache_dir`) stores the address and body of good answers, never headers. Entries older
  than 7 days are ignored but **not deleted**, so the searched words stay on disk until the folder is removed. A cached
  source keeps its true retrieval day.
- Titles and other text are untrusted data. They are sanitised by the `research` package, and
  `instruction_like_text` marks suspicious ones; that mark is a heuristic.

## OBSERVED (2026-12-24, live, neutral topics)

18 requests in total; the plan was about 15. The question in run 3 doubled the searches, and 2 were retries or redirects.

| Run | Requests | Result |
|---|---|---|
| `search "Pleurotus ostreatus cultivation"` | 5 | Hits: wikipedia-hr 0, wikipedia-en 5, europepmc 5, arxiv 1. Crossref failed with status 400 (a field name in `select` it does not accept); the run was `partial` and usable. Europe PMC titles contained escaped `<i>` markup. Both were then fixed |
| same, with the cache | 1 (+4 cached) | `ok`, 16 sources, Crossref 5 hits |
| `packet "gljive bukovača uzgoj" --question "Koliko traje inkubacija?"` | 12 | `partial`, 8 sources, 1 record rejected (no title). First query: wikipedia-hr 1, crossref 5, the others 0; arXiv timed out. With the question added: crossref 5, the others 0 |

The final code was then run on the cached answers with the network blocked: `ResearchContext.from_packet` accepted both
packets without warnings.

2026-12-25, 11 requests with `--also news --also community`: GDELT gave two news articles, Hacker News none for a three-word topic and five discussions
for "mushroom" (word matches, off the subject). English Wikipedia was too busy; the run was `partial` and said so.

## Limits

- **Croatian topics give weak results.** In the live run most Crossref hits for the Croatian topic were off-topic (olive
  growing, hunting dogs, a Portuguese thesis on costumes), and Croatian Wikipedia returned only the article on shiitake.
  Nothing here translates or filters by relevance. Use the scientific or English name for the scholarly sources.
- Wikipedia, Europe PMC and arXiv look for all words, so a long question usually finds nothing there.
- The timeout is checked between reads; a very slow connection set-up or header can take longer than 20 s.
- The same work can appear twice when one index lists it without a DOI (seen for a journal article in Europe PMC).

The independent review of pull request 264 also reported that real retracted papers are flagged by Crossref and Europe PMC.
Changes made after that review were tested on synthetic answers only.

NOT TESTED: a real SearXNG instance (synthetic answers only), GDELT's plain-text refusals live, a real 429 with `Retry-After`, a real redirect, `discover()` against the live service,
use behind a proxy, long-term use against the services' rate limits.
