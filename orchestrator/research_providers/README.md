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

From `orchestrator/`:

```
python -B -m research_providers search "<topic>" [--question Q] [--lang hr] [--cache-dir DIR] [--out new.json]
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
- `report.status`: `ok`; `partial` (usable, but something failed or was cut short); `empty` (searched, nothing usable);
  `failed` (no source could be searched). The report also holds every search, rejected record and failure. Only an
  unusable topic or language raises (`InputRejected`, with a code).
- There is no relevance score, because that needs the creator's interests.

| Provider | Source | Notes |
|---|---|---|
| `wikipedia-hr`, `wikipedia-en` | MediaWiki search | `published` stays unknown; the last edit is reported as `last_edited`. Also a `DiscoveryProvider` for topics related to a query; it does not know trends |
| `crossref` | Crossref works | address is the DOI link; date precision as stated; retractions from `updated-by` |
| `europepmc` | Europe PMC | biology and mycology; retractions from the publication type |
| `arxiv` | arXiv Atom | date of the first version; a journal DOI is recorded as another version, not as the preprint's DOI |

Peer review is always "unknown": none of these answers states it. Language is known only for Wikipedia. The declared
type is only a declaration; the `research` package classifies by address, so DOI links and Europe PMC pages rank as
leads (tier D).

## Network rules (`client.py`)

- https only, five exact hosts (`ALLOWED_HOSTS`), redirects only within the same host, no cookies, no credentials.
- 20 s per request, 4 MB per answer, no compression accepted. At most 25 requests, 20 searches and 180 s per run by default.
- 1 s between requests to a host (arXiv 3 s). 429 and 503 are retried twice, honouring `Retry-After`; if a host asks for
  more than 30 s, the request fails and the host is left alone for the rest of that pause.
- XML must be UTF-8 and must not contain a DOCTYPE or an entity declaration.
- Client name `CreatorStudio-research/0.1`; no e-mail (so not Crossref's "polite" pool), no person, no file name.
- Only the words of the topic and questions are sent, without punctuation and question words, at most 12. Text that looks
  like an e-mail, web address, path, media or document file name, or key is refused. **A person's name in a topic is not
  recognised and would be sent**: the caller decides what the topic says.
- The cache (only with `cache_dir`) stores the address and body of good answers for 7 days, never headers. A cached source
  keeps its true retrieval day.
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

## Limits

- **Croatian topics give weak results.** In the live run most Crossref hits for the Croatian topic were off-topic (olive
  growing, hunting dogs, a Portuguese thesis on costumes), and Croatian Wikipedia returned only the article on shiitake.
  Nothing here translates or filters by relevance. Use the scientific or English name for the scholarly sources.
- Wikipedia, Europe PMC and arXiv look for all words, so a long question usually finds nothing there.
- The timeout is checked between reads; a very slow connection set-up or header can take longer than 20 s.
- The same work can appear twice when one index lists it without a DOI (seen for a journal article in Europe PMC).

NOT TESTED: a real 429 with `Retry-After`, a real redirect, a real retracted record, `discover()` against the live service,
use behind a proxy, long-term use against the services' rate limits.
