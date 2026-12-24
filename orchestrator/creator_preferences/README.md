# creator_preferences

Remembers what the creator says about finished videos and turns it into settings for the next one. Status: **implemented, unit-tested with
made-up feedback; read by `production` through its setting `preferences`, never used with real feedback.** Creator DNA (`creator_dna`) is something else: it
describes how the creator speaks, from recordings.

```
python -B -m creator_preferences --store FOLDER ask
python -B -m creator_preferences --store FOLDER remark pauses less --used 0.5 --project my-video --by human:Ana
python -B -m creator_preferences --store FOLDER always captions on --by human:Ana
python -B -m creator_preferences --store FOLDER show [--project my-video]
```

`less` means a smaller value of the setting: for `pauses` shorter, for `broll_gap` pictures more often. `ask` prints the meaning of each.

| State | When | Used? |
|---|---|---|
| `instructed` | the creator said "always"; the project's own instruction comes before the general one, the newest one counts | yes |
| `learned` | remarks from at least 3 projects fit one value, and 75 % of all votes do | yes |
| `mixed` | the feedback disagrees; both sides are listed | no: ask |
| `too_little` | fewer projects | no |
| `out_of_reach` | the wish lies outside the limits, for example longer than the longest short | no: set it by hand |

- One vote per project, its newest remark; people are not kept apart, so on one project the last word counts. Upper and lower case do not make two projects. A remark asks for one step from the value the judged video had, so learning stops where the creator is content.
- An accepted video without a remark counts half and can never make a rule. A rejected one alone teaches nothing; ask what was wrong.
- `apply()` returns the settings, every change with its reason and the feedback behind it, and what was left alone. Settings fixed for a project win. Rules between settings
  belong to the editor and the shorts: they refuse a combination that cannot work.
- Limits per aspect are in `aspects.py`; a test compares names and defaults with the editor and the shorts.

**Data.** One file, `feedback.jsonl`, only ever added to. `withdraw` takes an entry back and keeps the history. `export` copies all of it.
`erase` removes a person's or project's lines, or everything, for good; what an erased person had taken back stays taken back, without the name. The folder may not lie in a Git repository unless ignored there. Nothing is sent
anywhere. A damaged line stops everything and is named.

Limits: ten aspects; 3 projects and 75 % are PROPOSED values; no learning from views or watch time; one writer at a time.
