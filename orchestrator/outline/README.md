# outline

What a recording should cover, before it is filmed: the viewer's questions, facts with their source, things to show, and what only the
creator can add. Status: **implemented, unit-tested; not tried on a real video.**
The pipeline (`production`, T-PRD-001) runs `compare` when its setting `outline` names a file; building the outline stays a separate step.

**It never writes what the creator says.** `check()` refuses text that reads like a line to speak (`WRITES_DIALOGUE`). That is a
heuristic and can miss one.

```
python -B -m source_reading read --report research_report.json --question "..." --folder pages --out reading.json
python -B -m outline build --topic "..." --reading reading.json --checked s-1a2b=human:Ana --out Projects/<slug>/outline
python -B -m outline check outline.json
python -B -m outline compare outline.json transcript.json        # after filming: which parts the recording seems to cover
```

Exit codes: 0 usable, 1 errors in the outline, 2 bad input. Existing files are not replaced.

- **Facts** are quotes from `source_reading` with their address. Only a named person (`human:<name>`) makes one `checked`. Others are shown as
  not checked, careful (the source says "may") or disputed. Disputed ones are never dropped silently.
- **What is left out is named.** All checked and all disputed quotes stay, with every side of a dispute; of the others up to four per question.
  `FACTS_LEFT_OUT` lists the rest.
- **Questions nobody answered** are listed under "Still open" and are not filled in.
- **Sections** need a question. Advice points at a missing opening question, a missing answer, nothing to show and nothing of the creator's own.
- **`compare`** matches words. It shows where to look and does not judge what was said.

Limits: one section per question in the given order; no estimate of length; built-in wording in Croatian and English only.
