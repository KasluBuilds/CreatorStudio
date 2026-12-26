# research_package

From one topic that a person chose to a package a video can be built on. Status: **implemented, unit-tested on made-up pages; one small
live build OBSERVED (below); not used for a real video.** Standard library only (PDFs need the optional `pymupdf`, as in `source_reading`).

**It writes no script.** The creator's own words are the source of the video. The package holds talking points: what to cover, with which
evidence, and what only the creator can add. Every text of the program is checked with the rule of `outline` against lines to speak
(`WRITES_DIALOGUE`), which is a heuristic.

```
python -B -m research_package build --choice choice.json --out NEW_FOLDER [--form "Pleurotus ostreatus"] [--also news] [--language hr|en]
python -B -m research_package check FOLDER
python -B -m research_package paraphrase FOLDER --claim s-1a2b... --text "..." --by human:Ana
```

Exit codes: 0 usable, 1 no quote was found or `check` found problems, 2 bad input or nothing was made. A finished package is never replaced, also when
it found nothing (then use a new folder).
The same `build` command continues a run that stopped: the search, every opened page and the reading are stored, and what is stored is not asked for again.
A page that failed, and `robots.txt`, are asked for again. Network rules and limits are those of `research_providers` (25 requests, 180 s) and
`source_reading` (40 requests, 180 s, at most 12 sources).

`choice.json` is `topic_radar.choice/1`: the topic, `angle`, `audience`, 1 to 12 `questions`, `chosen_by` (`human:<name>`; names of known programs are refused, but whether the person is real cannot be checked) and
optionally `central_idea`. The program invents no question and no angle.

## What it makes

| File | Content |
|---|---|
| `package.json`, `package.md` | the package (`research_package.package/1`); `package.json` is written last and means "finished" |
| `outline.json`, `outline.md` | for `outline` and `production`: the person's questions, key quotes, things to show. May be changed |
| `talking_points.md` | per section: what to cover, evidence with ids, what only you can add |
| `visuals.md`, `sources.txt` | list of pictures; the quoted sources for the description of the video |
| `production_settings.json` | topic, questions, outline, and audience and central idea if the person gave them. Save it as `production.json` of the project |
| `research/` | the search, the stored pages, the reading, `report.md` with every quote, `research_packet.json` for the Creative Director |

Every line has a type: **quotation** (words of a stored page, with address, dates, kind and place), **paraphrase** (only from a named person, kept in
`paraphrases.json`), **analysis** (counted by the program or the radar, with the rule), **suggestion** (an idea by a fixed rule, tied to quotes or questions).

## Rules

- **What is opened**: the topic's own addresses (at most six, originals before copies), then the best title of every index, then titles that share words with the
  topic and questions; a site that had its turn steps back. Discussions are not opened.
- **Key quotes**: at most four per question, chosen by counting words; disputed quotes always stay, so there can be more. A question for a temperature, a time, a share or a pH needs a quote that states one, while for "how large", "how old" or "how many" the quotes with a number go first; if none was seen, the package says so (`NUMBER_NOT_SEEN`). A sentence
  that only cites another work steps back. The others are "weaker matches". If the key quote does not mention the rest of the question, `PERHAPS_NO_ANSWER` says so.
- **Confidence** is `low` or `medium`, with the reason; `high` needs a person. One site is one voice, the same words elsewhere are a copy. `medium` needs an official or
  scholarly kind, or a second site with a fitting amount in a similar sentence, and nothing against it.
- **Primary** is only what the rules of `source_reading` call primary (official, government). A scholarly work stays "academic".
- **Differences** are all shown with both sides. Only a `close` one (half of the words shared) becomes a dispute in the outline and a direction for the story.
- **Suggestions** come from a fixed list in Croatian and English. `check` refuses one with a number or a name that neither a quote nor the person's words contain.
- **Risks** (health, food and foraging, chemicals, safety, law, money, private people) are found by lists of words. No hit is no clearance.
  The program never suggests trying a quoted value: it cannot tell a harmless one from a dose, a poison or a pressure.
- **Dates** carry their name: "published", and "changed" when a later change is stated. An encyclopaedia states the day an article was created: only its last change is given, or "created" when none is stated.
- **Authors** come from the page or the index. A name that only the properties of a PDF give is not taken over, but noted. `sources.txt` names no authors.
- **Old**: last dated or changed more than five years ago, or 30 days for a topic in the news. The day to renew follows from the state of the topic. Both are rules, not measurements.

## What `check` finds

`PAGE_CHANGED`, `QUOTE_NOT_FOUND`, `CLAIM_WITHOUT_SOURCE`, `SOURCE_NOT_READ`, `SOURCE_DIFFERS`, `CLAIM_NOT_QUOTED`, `CONFLICT_INCOMPLETE`, `SOURCE_UPGRADED`, `TYPE_MISSING`,
`SUGGESTION_WITHOUT_BASIS`, `SUGGESTION_UNSUPPORTED`, `WRITES_DIALOGUE`, `PARAPHRASE_BY_NOBODY`, `PARAPHRASES_DAMAGED`,
`CONFIDENCE_DIFFERS`, `PART_DIFFERS`, `FILES_UNREADABLE`, `PACKAGE_CHANGED`, `PACKAGE_DAMAGED`, `OUTLINE_UNREADABLE` and the errors of
`outline`. No problem means "consistent with the stored pages", not "true". The package is made again from the stored files and compared (not `settings`, which name the place of the folder), so one
made by an earlier version of the rules differs, or is called damaged; build it again. If the stored files and the package are all changed to match, that is not noticed.

## Observed

2026-12-25, live, "oyster mushroom cultivation" with two questions and an invented chooser. The search made 15 requests and found 35 sources. The package was built several times on
the same stored search and pages (new pages were fetched when the order of sources changed), because the first results were poor:

1. Five of seven quoted sources were Wikipedia pages, 12 quotes stood under the temperature question and one of them stated a temperature. An unrelated percentage was
   called a fitting amount. Then came the order of sources, the key quotes and the stricter rule for fitting amounts.
2. Six "conflicts" were different experiments, and their quotes filled the first places. Then came `close`, and a repeated sentence counts once.
3. The key quotes were general sentences instead of materials. Then came the order by amounts and cited works.
4. The last one: 51 quotes from 7 sources, no close dispute. Under substrates: soybean straw, banana leaves, agricultural waste, and one sentence about heat treatment that
   is no answer. **The fruiting temperature was not found**: the only temperature is that of compost during incubation, and the package now says that it is probably no
   answer. Four of the opened addresses failed (access refused, no answer in time, no text, not https) and are named.

An independent review of these builds found a creation date shown as the date of publication and a wrong author from the properties of a PDF; both are fixed and tested offline.

So a person still has to read, choose and often search again with other words. NOT TESTED: a topic made by a real `topic_radar`, Croatian sources live, a real
production run with the settings.

## Limits

- It understands nothing: quotes, key quotes, differences and risks are all word matches. Numbers written as words are not checked in suggestions.
- `production start --research FOLDER` takes the package over as it is; without `--research`, `production_settings.json` alone makes it search and read again.
- `outline` in the settings is an absolute path: do not move the folder.
- Directions and pictures are general ideas. The good ones come from the creator.
- The outline repeats the title of the topic as it was chosen; a headline is not a checked fact.
