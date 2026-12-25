# story_signals

Reads the transcript of a recording and says which lines may matter, why, and what belongs together. Status: **implemented, unit-tested on
made-up transcripts; NOT TESTED on a real recording; not yet called by `production`.** Python standard library only, no network, no model.

**It understands nothing.** It matches Croatian and English word lists, counts words and compares times. It cannot tell whether something is
funny, true or well said. It finds candidates, so that a person confirms marks instead of starting from an empty file.

```python
from story_signals import analyse, suggest_marks, to_markdown
signals = analyse(material.segments(project, cfg), gaps=material.quiet_gaps(project, cfg))      # levels=[dB or None per segment] if measured
signals.to_dict(); to_markdown(signals)
rows = suggest_marks(signals, all_lines=True)      # rows as in analysis/moments-to-mark.json
```

## What comes back

- `segments`: every input line, in input order. Lines attributed to the creator are `ranked`; all others are `not_ranked` with the reason. Nothing is removed.
  Each ranked line has `scores` from 0 to 1 (`importance`, `hook`, `payoff`, `emotion`, `needs_context`), the `evidence` they add up from, a rank, and a
  suggested kind (`creative_director.MomentKind`).
- `evidence`: rule, exact words, time of the line they are in, weights. A score is 1 - product of (1 - weight).
- `questions` (answered, unclear, no_answer), `promises` (shown, mentioned_again, open, unclear), `callbacks`, `repeats` (which take is better and why),
  `sections`, `transitions` (spoken, pause, abrupt), `pacing`, `pictures`.
- `ask`: what only a person can settle. `notes`: what weakens this result.

## Rules

- Score of a line: 0.8 importance, 0.8 payoff, 0.6 hook, 0.5 emotion, joined like the weights; up to a quarter less when it needs context, half when a better take exists.
- `emotion` counts what can be observed: laughter in the text, a line somebody laughs after, exclamations, words for feelings, 6 dB above the creator's median (from 5
  measured lines on), a pause before. It never means "funny".
- Confidence belongs to the suggested kind and is never above 0.5; 10 % less when no person reviewed the line. Below 0.22, or when two kinds are close, no kind is
  suggested: `alternatives` and a `question` are given.
- "Not important" is not counted as important. "To" and "on" point back in Croatian and not in English; the language is taken from common words of the line or recording.
- A take is better when it is finished, says more, has fewer fillers, or is the later one, in this order. Takes that differ in a number, a negation or
  a content word, or that lie equally complete in different recordings, are not decided.
- The work grows with the length, not with its square: 1500 lines took about 1 s on the development machine.

All weights and limits are PROPOSED values chosen by the implementer.

## Marks are not decisions

The pipeline takes every mark as a judgement: with marks, lines that no mark covers may be left out of the edit. A person has to go through `suggest_marks`
first, delete what is wrong and put `human:<name>` where they agree. Rows without a kind are skipped by the pipeline.

## How often the known moments are found (made-up transcripts only)

The author wrote ten short transcripts (10 to 14 lines) and named the key lines of each before running the rules. Counted: key lines among the first three ranks.

| Transcripts | Found | |
|---|---|---|
| 6 used while the rules were written | 16 of 16 | 15 of 16 at the first run; says only that the rules do what they were written for |
| 4 held out, most key lines in plain words without signal words | 5 of 12 | the more honest number |

Print them with `python -B tests/test_story_signals.py`. Neither number says anything about real footage. The second shows the main limit: **a strong moment told in plain words is not found.**

## Limits

- Word endings are cut off by a simple rule; irregular forms are missed and unrelated words can meet.
- Text without punctuation loses questions, exclamations and unfinished sentences. Recognition errors go straight into the rules.
- An "answer", a "shown" announcement and a callback mean that words return, not that the content fits. Synonyms are not seen, so an open promise may have been kept.
- Sections need at least 12 lines per recording. Lines in different recordings have no known order.
- A picture is suggested for names, numbers, steps and things pointed at; whether one exists or helps is not known.
