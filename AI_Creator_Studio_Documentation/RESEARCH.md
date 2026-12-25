# Research Agent — Topics, Trends, Evidence and References

**Status:** Separate Research service is DECIDED; detailed workflows are PROPOSED. Implemented and unit-tested on synthetic data, with small live runs observed: `orchestrator/research/` (source scoring, claim status, briefs), `research_providers` (finds sources) and `source_reading` (opens them, takes exact quotes, writes the research report). `research_package` joins them for one topic a person chose (unit-tested, one live build observed, not used for a real video). `production` uses `research_providers` and `source_reading` in its research stage. Nothing here verifies a fact: a person does. Status of record: `PROJECT_STATUS.json`.

## 1. Mission

Find timely and evergreen material that can inspire or strengthen videos while preserving the creator’s own point of view and authentic footage.

## 2. Research categories

- Current trends and popular formats.
- Recent events and public-interest topics.
- Scientific discoveries and credible explanations.
- Mycology, biology, DIY and technology information.
- Interesting questions, myths and misconceptions.
- Successful English-language videos/formats that may be adapted for Croatian audiences.
- Professional editing examples and educational sources on storytelling, retention, attention, comprehension and humor.

## 3. Research brief format

Each research brief should contain:
- Topic and potential audience.
- Why it may be interesting now.
- Main factual claims.
- Primary/authoritative sources where possible.
- Publication dates and retrieval dates.
- Disagreements, uncertainty and limitations.
- Potential angles and visual explanations.
- Possible hook/payoff concepts.
- How the idea relates to available footage or a possible future shoot.
- What is fact, what is interpretation and what is opinion.

## 4. Source quality

Prefer primary research, official documentation, original reporting, recognized scientific/educational institutions and direct source material. Use social/community discussion to understand audience reactions or discover leads, not as sole proof of factual claims.

Check dates for current-events research. Do not present old information as current.

## 5. Adaptation, not copying

A successful foreign video can be studied for:
- Topic framing.
- Story structure.
- Demonstration method.
- Visual explanation.
- Pacing and audience promise.

Do not copy a creator’s exact script, footage, graphics, branding or distinctive expression. Adapt the underlying idea or format into the user’s own context and voice.

## 6. Editorial independence

Research should not force the creator into a trend or manufacture an opinion. Present multiple relevant perspectives when the topic is contested. Clearly label uncertain or disputed claims.

## 7. Outputs

- Topic opportunity brief.
- Fact-check packet.
- Reference-video analysis.
- Editing research note.
- Visual research brief for Asset Agent.
- Source list with citations and dates.

What exists today (details in the package READMEs):

| Output | State |
|---|---|
| Source list with citations and dates | `source_reading.build_report`: `report.json` and `report.md` |
| Fact-check packet | quotes marked `unverified`, differences between sources, open questions, and a list of what a person must check |
| Topic opportunity brief | `research_package`: `package.md` with why now, key quotes, differences, what is not known, directions, risks and the day to renew. Implemented, unit-tested; one live build OBSERVED on 2026-12-25 |
| Visual research brief | `research_package`: `visuals.md`, simple suggestions tied to a question or quote. Implemented, unit-tested. It searches no media |
| Reference-video analysis, editing research note | not part of these packages |

### From a topic to a video

```
topic_sources -> topic_radar -> choice (a person) -> research_package -> outline and talking points -> recording -> production
```

| Step | What it does | State |
|---|---|---|
| `topic_sources`, `topic_radar` | collect what is being published and searched for, and rank topics with reasons | being built separately; see their READMEs and `PROJECT_STATUS.json` |
| choice | a named person picks one topic and writes the angle, the audience and the questions. Names of known programs are refused; the name is a statement by whoever wrote the file | the file is read by `research_package` (unit-tested) |
| `research_package` | searches, reads, joins exact quotes with typed analysis and suggestions, checks every quote against the stored page | implemented, unit-tested; live only as described in its README |
| outline and talking points | what to cover, with which evidence, and what only the creator can add; never a line to speak | implemented, unit-tested |
| `production` | takes `production_settings.json` as the project's `production.json`; it searches and reads again by itself | the settings load (unit-tested); a real run with them is NOT TESTED |

Sources in use, all free and without a key: Wikipedia (hr, en), Crossref, Europe PMC, arXiv; on request GDELT (news), Hacker News (discussions, leads only) and a SearXNG web search whose address the user sets. PDFs are read when the optional module `pymupdf` is installed.

## 8. Open implementation questions

- Which further sources/APIs are available and permitted?
- How often should trends be scanned, and how should relevance weigh against popularity? This belongs to `topic_radar`; its rule is an estimate until the creator has judged real lists.
- How should Croatian-language sources and English-language source adaptation be balanced?
- What research budget/time limit should apply per video? Today per run: 25 requests and 180 s for the search, 40 requests and 180 s for reading at most 12 sources. Whether that is enough for a real video is not known.
- When must a package be made again? Today a rule by the state of the topic (1 to 180 days), not measured.
- Should `production` take over the packet of `research_package` instead of searching again?
