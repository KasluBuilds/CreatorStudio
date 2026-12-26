# topic_sources

Collects topic candidates from public lists and feeds, remembers what was seen when, and says which source really works.
It does not judge a topic; `topic_radar` reads the store and does that. Standard library only.

```
cd orchestrator
python -B -m topic_sources collect --store DIR [--only ID ...] [--feeds FILE]
python -B -m topic_sources health --store DIR [--feeds FILE] [--json]
python -B -m topic_sources sources [--feeds FILE] [--json]
python -B -m topic_sources schedule on --store DIR [--at HH:MM ...]
python -B -m topic_sources schedule status [--json]
python -B -m topic_sources schedule off
```

`collect` asks every source that is turned on; `--only` asks exactly the named ones, also when they are turned off.
Exit codes of `collect`: 0 every source that was asked answered with a list (or none was due), 1 some did not, 3 none did, 2 bad
input or the store cannot be used. `health` and `sources`: 0, or 2 for bad input.

From Python: `load_sources(own_feeds=None)`, `collect(Store(folder), sources)`, `health(store, sources)`, `Store.items(since, until)`,
`Store.observations(item_id)`, `Store.runs()`.

## Every day

`schedule on` makes one entry in the Task Scheduler of Windows, "CreatorStudio topic collection", which starts `collect` at 12:00 and 20:00 local time (or at the times of
`--at`). Growth can only be seen in a store that is filled for weeks.

- **One entry.** It always has the same name: turning it on again replaces it. An entry of another program with this name is neither replaced nor removed. A second run never starts beside one that still goes.
- **Missed and failed runs.** When the computer was off, it starts as soon as it can; without a network it waits. The second time of the day makes good what failed at the first. The pauses of the sources hold here too.
  It runs only while you are logged in, needs no password and no administrator, and is stopped after 30 minutes.
- **Status.** `schedule status` asks Windows and the store. It names a problem when the entry is missing or switched off, when its Python, folder or store is gone, when a start did not finish its run (told from the store, the result and the log), when Windows never started it for two days, when no source
  answered, or when nothing was delivered for 36 hours. Sources whose newest answer was a failure are listed, also when they were not due in the last run. `last_scheduled_run.txt` in the store holds what the last start printed; `health` also names the last run that brought something.
- It can only be turned on from the main folder of the project, not from a worktree, because it runs the code of that folder: what is on its `main` is what runs.
- Without Windows, start `collect` with cron; `schedule` then says that it cannot help.

## Sources

The list is `sources.json`. "Reliability" is our own estimate, not a measurement. How often a source changes was not measured
either. "Seen" is what one live run on 2026-12-25 brought, or, for sources that are off, only that one request was answered.
When a source fails, it is left out of that run, its state says why, and the others go on.

| Id | Source | Gives | Access | Kind, adapter | Language / region / category | Reliability | Updated; pause | Limits | On or off, and why | Seen |
|---|---|---|---|---|---|---|---|---|---|---|
| `google-trends-hr` | Google Trends<br>https://trends.google.com/trending/rss?geo=HR | search words that are rising in Croatia, about how often they were searched, and news beside them | public | search_trend, google_trends | - / HR / - | aggregator | several times a day (not measured); asked at most every 60 min | a short list (10 entries seen); the number is a rounded lower bound; the entries seen were mostly people, sport and news; does not say the language of the words; no history | on: the only free list of what people in Croatia search for | 2026-12-25: one live run: 10 items, all with a date and a number of searches |
| `google-trends-us` | Google Trends<br>https://trends.google.com/trending/rss?geo=US | search words that are rising in the United States, about how often they were searched, and news beside them | public | search_trend, google_trends | - / US / - | aggregator | several times a day (not measured); asked at most every 360 min | a short list (10 entries seen); the number is a rounded lower bound; the entries seen were mostly people, sport and news; does not say the language of the words; no history | on: early signs of topics that may reach Croatia later; whether they do was not measured | 2026-12-26: one live run: 10 items, all with a number of searches |
| `google-trends-gb` | Google Trends<br>https://trends.google.com/trending/rss?geo=GB | search words that are rising in the United Kingdom, about how often they were searched, and news beside them | public | search_trend, google_trends | - / GB / - | aggregator | several times a day (not measured); asked at most every 360 min | a short list (10 entries seen); the number is a rounded lower bound; the entries seen were mostly people, sport and news; does not say the language of the words; no history | on: a second English-speaking country beside the US | 2026-12-26: one live run: 10 items, all with a number of searches |
| `google-trends-ba` | Google Trends<br>https://trends.google.com/trending/rss?geo=BA | search words that are rising in Bosnia and Herzegovina, about how often they were searched, and news beside them | public | search_trend, google_trends | - / BA / - | aggregator | several times a day (not measured); asked at most every 360 min | a short list (10 entries seen); the number is a rounded lower bound; the entries seen were mostly people, sport and news; does not say the language of the words; no history | on: viewers there understand Croatian videos | 2026-12-26: one live run: 10 items, all with a number of searches |
| `google-trends-rs` | Google Trends<br>https://trends.google.com/trending/rss?geo=RS | search words that are rising in Serbia, about how often they were searched, and news beside them | public | search_trend, google_trends | - / RS / - | aggregator | several times a day (not measured); asked at most every 360 min | a short list (10 entries seen); the number is a rounded lower bound; the entries seen were mostly people, sport and news; does not say the language of the words; no history | on: viewers there understand Croatian videos | 2026-12-26: one live run: 10 items, all with a number of searches |
| `wikipedia-views-hr` | Wikipedia hr<br>through `trends.daily_top`, edition hr | the most viewed articles of the newest counted day, with views | public | article_views, wikipedia_views | hr / HR / - | primary | once a day; asked at most every 360 min | one day; a view is not a viewer; readers of the Croatian edition are not only in Croatia; no publication date | on: counted, not estimated interest in Croatian | 2026-12-25: one live run: 50 items with views of 2026-12-24 |
| `wikipedia-views-en` | Wikipedia en<br>through `trends.daily_top`, edition en | the most viewed articles of the newest counted day, with views | public | article_views, wikipedia_views | en / - / - | primary | once a day; asked at most every 360 min | one day; a view is not a viewer; often people and films; no publication date | on: counted, not estimated interest in English | 2026-12-25: one live run: 50 items with views of 2026-12-24 |
| `bug-hr` | Bug.hr<br>https://www.bug.hr/rss | headline, summary, address and date of the newest articles; no numbers | public | article, feed | hr / HR / technology | publisher | several times a day (not measured); asked at most every 30 min | only the newest entries of the feed; no number of readers | on: technology in Croatian | 2026-12-25: one live run: 50 items, all with a date |
| `index-hr` | Index.hr<br>https://www.index.hr/rss | headline, summary, address and date of the newest articles; no numbers | public | article, feed | hr / HR / news | publisher | several times a day (not measured); asked at most every 30 min | only the newest entries of the feed; no number of readers | on: the largest of the three general Croatian lists, so that a large event at home is seen | 2026-12-25: one live run: 150 items, all with a date |
| `24sata` | 24sata<br>https://www.24sata.hr/feeds/aktualno.xml | headline, summary, address and date of the newest articles; no numbers | public | article, feed | hr / HR / news | publisher | several times a day (not measured); asked at most every 30 min | only the newest entries of the feed; no number of readers | off: general news with much about celebrities; three general Croatian lists are on already. Turn on with --only or a feeds file of your own | 2026-12-26: one live run: 20 items, all with a date |
| `tportal` | tportal<br>https://www.tportal.hr/rss-najnovije.xml | headline, summary, address and date of the newest articles; no numbers | public | article, feed | hr / HR / news | publisher | several times a day (not measured); asked at most every 30 min | only the newest entries of the feed; no number of readers | on: a second and third general Croatian list, so that one can see whether several publishers tell the same story | 2026-12-26: one live run: 20 items, all with a date |
| `vecernji` | Večernji list<br>https://www.vecernji.hr/feeds/latest | headline, summary, address and date of the newest articles; no numbers | public | article, feed | hr / HR / news | publisher | several times a day (not measured); asked at most every 30 min | only the newest entries of the feed; no number of readers | on: a second and third general Croatian list, so that one can see whether several publishers tell the same story | 2026-12-26: one live run: 20 items, all with a date |
| `poslovni` | Poslovni dnevnik<br>https://www.poslovni.hr/feed | headline, summary, address and date of the newest articles; no numbers | public | article, feed | hr / HR / business | publisher | several times a day (not measured); asked at most every 30 min | only the newest entries of the feed; no number of readers | off: business is not a subject of the creator | 2026-12-26: one live run: 20 items, all with a date |
| `sciencedaily` | ScienceDaily<br>https://www.sciencedaily.com/rss/top/science.xml | headline, summary, address and date of the newest articles; no numbers | public | article, feed | en / - / science | aggregator | several times a day (not measured); asked at most every 60 min | only the newest entries of the feed; no number of readers | on: science; mostly press releases of universities, so follow the study itself | 2026-12-25: one live run: 60 items, all with a date |
| `phys-biology` | Phys.org<br>https://phys.org/rss-feed/biology-news/ | headline, summary, address and date of the newest articles; no numbers | public | article, feed | en / - / biology | aggregator | several times a day (not measured); asked at most every 60 min | only the newest entries of the feed; no number of readers | on: biology, the nearest feed to mycology; many entries are press releases | 2026-12-25: one live run: 30 items, all with a date |
| `bbc-science` | BBC News<br>https://feeds.bbci.co.uk/news/science_and_environment/rss.xml | headline, summary, address and date of the newest articles; no numbers | public | article, feed | en / - / science | publisher | several times a day (not measured); asked at most every 30 min | only the newest entries of the feed; no number of readers | on: science and environment for a general audience | 2026-12-25: one live run: 37 items, all with a date; 5 more entries repeated one of them |
| `hackaday` | Hackaday<br>https://hackaday.com/blog/feed/ | headline, summary, address and date of the newest articles; no numbers | public | article, feed | en / - / diy | publisher | several times a day (not measured); asked at most every 60 min | only the newest entries of the feed; no number of readers | on: things people build themselves | 2026-12-25: one live run: 7 items, all with a date |
| `nasa` | NASA<br>https://www.nasa.gov/feed/ | headline, summary, address and date of the newest articles; no numbers | public | article, feed | en / - / science | primary | several times a day (not measured); asked at most every 60 min | only the newest entries of the feed; no number of readers | on: science first hand | 2026-12-26: one live run: 10 items, all with a date; the run of 2026-12-25 was refused because of a DOCTYPE inside an entry, which is now taken out |
| `ars-science` | Ars Technica<br>https://feeds.arstechnica.com/arstechnica/science | headline, summary, address and date of the newest articles; no numbers | public | article, feed | en / - / science | publisher | several times a day (not measured); asked at most every 60 min | only the newest entries of the feed; no number of readers | on: science and technology | 2026-12-25: one live run: 20 items, all with a date |
| `guardian-science` | The Guardian<br>https://www.theguardian.com/science/rss | headline, summary, address and date of the newest articles; no numbers | public | article, feed | en / - / science | publisher | several times a day (not measured); asked at most every 30 min | only the newest entries of the feed; no number of readers | on: science for a general audience | 2026-12-25: one live run: 26 items, all with a date |
| `quanta` | Quanta Magazine<br>https://www.quantamagazine.org/feed/ | headline, summary, address and date of the newest articles; no numbers | public | article, feed | en / - / science | publisher | a few times a week (not measured); asked at most every 360 min | only the newest entries of the feed; no number of readers | on: long explanations of research, biology among them | 2026-12-25: one live run: 5 items, all with a date |
| `makezine` | Make:<br>https://makezine.com/feed/ | headline, summary, address and date of the newest articles; no numbers | public | article, feed | en / - / diy | publisher | a few times a week (not measured); asked at most every 360 min | only the newest entries of the feed; no number of readers | on: do-it-yourself projects | 2026-12-25: one live run: 10 items, all with a date |
| `reddit` | Reddit<br>https://www.reddit.com/ | discussions and their votes | forbidden by robots.txt | discussion, none | - / - / - | community | all the time; asked at most every 60 min | needs an approved login to the official API | never asked: robots.txt forbids it, and the official API needs a login | never asked |
| `youtube-channel-feeds` | YouTube channel feeds<br>https://www.youtube.com/feeds/videos.xml | the newest videos of a channel | forbidden by robots.txt | article, none | - / - / - | community | all the time; asked at most every 60 min | the official way is the YouTube Data API | never asked: robots.txt forbids it | never asked |
| `youtube-data-api` | YouTube Data API<br>https://www.googleapis.com/youtube/v3/ | videos, views and searches | key needed | article, none | - / - / - | primary | all the time; asked at most every 60 min | a daily quota for each key | not usable: a key is needed, none is configured, and there is no adapter for it yet | never asked |
| `tiktok-creative-center` | TikTok Creative Center<br>https://ads.tiktok.com/business/creativecenter/ | popular hashtags, songs and videos on TikTok | key needed | article, none | - / - / - | primary | all the time; asked at most every 60 min | without a login the page brings no figures; the official API is for approved partners | not usable: a login is needed, none is configured, and there is no adapter for it | never asked |

### Your own feeds

A JSON file with a list of records that have the same fields as `sources.json`. Needed: `id`, `name`, `adapter` (`feed` or
`google_trends`), `address` (https only), `kind`, `reliability`, `language`, `region`, `category` ("" when unknown) and `access`
(`public`). The others have defaults; `min_interval_s` is 3600 and never below 600. An id of the built-in list cannot be used again.

```json
[{"id": "my-blog", "name": "My blog", "adapter": "feed", "address": "https://blog.example.org/feed", "access": "public",
  "kind": "article", "reliability": "publisher", "language": "en", "region": "", "category": "mycology"}]
```

## Rules

- **Polite.** Feeds are fetched by `source_reading.web`: https and public addresses only, robots.txt respected, one request per
  second and host at most, 4 MB at most, no login, no cookies. Wikipedia goes through `trends.daily_top`. Reddit and YouTube have
  no adapter, so they cannot be asked by mistake.
- **Pauses hold between runs.** Before a source is asked, the store notes the time under a lock. A source that is not due keeps its
  previous result, and the run says so. A pause that a site asked for with 429 or 503 is kept too (up to 7 days), also when it
  came with robots.txt or from Wikimedia. After a 429 that names no pause the source is left alone for at least 1 hour.
- **Budget.** At most 70 requests and 300 seconds in a run, Wikipedia included. Sources that waited longest come first. A source is
  only noted as asked when there is room for what it normally needs (2 requests, 3 for a Wikipedia list), so one that the budget
  did not reach is neither marked as failed nor put back in the queue.
- **Hostile text costs little time.** At most 20,000 characters of a field are looked at, and no check needs more than time in
  proportion to the size of the answer.
- **Nothing is guessed.** A date without a time zone, in the future (more than a day), before 1990 or unreadable becomes null and is
  counted in the reason. Atom's `updated` is not taken for the day of publication. Article lists of Wikipedia have no dates.
- **Text is data.** Markup is removed, also when it was escaped twice, text is bounded and cleaned by `research.safety`; e-mail addresses of authors are left out.
  XML with a DOCTYPE or entities is refused; only a DOCTYPE quoted inside a CDATA part of an entry is taken out first.
- **Addresses.** Relative ones are completed, fragments and tracking parameters are removed, and the original stays in
  `provenance.address`. An address that is not public https becomes "".
- **One thing, one item.** Two entries are the same when they share the address with its fragment, or the address without it and the
  title, or the guid and the title; also in another feed, and the first source that brought it keeps it. So a changed title keeps
  the item, while stories that differ only in the fragment, or share one guid, stay apart. An address that is not kept counts only together with the title and within its source,
  so there a changed title makes a new item.
  Seeing it again adds an observation. For Google Trends the searched words are the identity. The same story at another address
  is another item: finding copies is the work of `topic_radar`.

## Store

`items.jsonl` and `runs.jsonl` are only ever appended to. A line that a crash cut off is skipped and counted
(`Store.broken_lines`), and the next write starts on a new line. Two runs at once wait for each other at every write
(`store.lock`); after 15 seconds of waiting the run stops with an error. `items(until=...)` shows things as they stood then,
`items(since=...)` only what was seen again after it. The `signals` of `items()` are those of the last sight and belong to its
`collected_at`; when it had none, the list is empty, and older numbers are in `observations(id)`. A run that was cut off has `finished_at` null.

## Health

Only what happened when a source was asked counts, never that an adapter exists.

| State | Meaning |
|---|---|
| operational | the last answer was a list, and none of the last five attempts failed |
| degraded | the last answer was a list, but it was empty, had items without a usable date, or one of the last five attempts failed |
| rate_limited | the site asked for a pause (429), for the feed or for robots.txt |
| unavailable | no answer, an error status, a web page instead of a feed, broken XML, a refused DOCTYPE |
| forbidden | robots.txt says no |
| not_configured | a key or login is needed and there is none |
| not_tested | never asked with this store |

## Limits

- A few live runs were made. How these sources behave over days is not known yet; the store has to grow first.
- A feed shows only its newest entries. What came and went between two runs was never seen.
- Nothing tells you when the daily run fails; `schedule status` has to be asked.
- At most 200 entries of a feed are read; compressed answers and encodings other than UTF-8, ISO-8859-1/2 and Windows-1250/1252
  are refused.
- The store is read into memory as a whole and is never shortened.
