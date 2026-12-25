# creator_preferences

Remembers what the creator says about finished videos, turns it into settings for the next one, and shows all of it as a profile that the creator can
check and correct. Status: **implemented, unit-tested with made-up feedback; the settings are read by `production` through its setting `preferences`;
never used with real feedback.** Creator DNA (`creator_dna`) is something else: it describes how the creator speaks, from recordings.

```
python -B -m creator_preferences --store FOLDER ask
python -B -m creator_preferences --store FOLDER remark pauses less --used 0.5 --project my-video --by human:Ana
python -B -m creator_preferences --store FOLDER always captions on --by human:Ana
python -B -m creator_preferences --store FOLDER show [--project my-video]
python -B -m creator_preferences --store FOLDER profile | explain pauses | history [pauses]
python -B -m creator_preferences --store FOLDER confirm pauses --by human:Ana          (or reject; or limit pauses --project my-video)
python -B -m creator_preferences --store FOLDER export profile.md                      (any other name: all entries as JSON)
```

`less` means a smaller value of the setting: for `pauses` shorter, for `broll_gap` pictures more often. `ask` prints the meaning of each.
`accepted` and `rejected` are about a video, `confirm` and `reject` about a learned rule.

| State | When | Used? |
|---|---|---|
| `instructed` | the creator said "always"; the project's own instruction comes before the general one, the newest one counts | yes |
| `learned` | remarks from at least 3 projects fit one value, and 75 % of all votes do | yes |
| `review_due` | learned, but nothing has supported it for more than 365 days | yes, and the reason of the change says so |
| `mixed` | the feedback disagrees; both sides are listed | no: ask |
| `too_little` | fewer projects | no |
| `out_of_reach` | the wish lies outside the limits, for example longer than the longest short | no: set it by hand |

- One vote per project, its newest remark; people are not kept apart, so on one project the last word counts. Upper and lower case do not make two projects. A remark asks for one step from the value the judged video had, so learning stops where the creator is content.
- An accepted video without a remark counts half and can never make a rule. A rejected one alone teaches nothing; ask what was wrong.
- `apply()` returns the settings, every change with its reason and the feedback behind it, and what was left alone. Settings fixed for a project win. Rules between settings
  belong to the editor and the shorts: they refuse a combination that cannot work.
- Limits per aspect are in `aspects.py`; a test compares names and defaults with the editor and the shorts.

## Profile

`profile(store.valid())` lists every preference, used or not: scope (`general` or the project), origin (`stated`, `learned`), state, value, confidence and how it was
computed, ids of the feedback for and against, first and last date, conflict.

- **Confidence** of a learned rule = agreement (share of the votes that fit) x projects (fitting remarks / 4, at most 1; 1 when confirmed and at
  least 3 projects still fit) x age, at most 0.95.
  Age is 1 for the first half of the 365 days since the newest support, falls evenly to 0.5 at the end, and stays there. Unknown dates count as 0.5.
  An instruction has 0.95 and does not age; it is divided by 1 + the number of projects with a later remark that asks for something else and of people
  whose last word (instruction or confirmation) is another value.
  It is a rule of thumb, not a probability, and does not change what is used.
- **Conflict**: an instruction against later remarks that do not fit it, against another person's instruction or a confirmation of another value, a learned rule against an earlier confirmation of another
  value, or remarks that disagree. Both sides and a question are shown; nothing is decided. The instruction holds until the creator answers.
- **Review**: feedback that contradicts a rule does not make it younger; support and `confirm` do.
- `confirm` agrees with a learned rule. `reject` sets aside all remarks, acceptances and confirmations so far for that aspect, whatever they say, because no to a rule is not yes to its
  opposite: only remarks from 3 projects made afterwards can form a general rule, this one or another. An instruction stays.
  `limit` makes what holds in general (stated or learned) an instruction for one project and ends it everywhere else; it sets aside the same feedback and the general instructions. Each is one entry and can be taken back with `withdraw`.
- `history` works out from the entries what changed when. That time alone made a rule due for review is not an entry and not listed.

## Data

One file, `feedback.jsonl`, only ever added to. Files from before the profile are read as they are. `withdraw` takes an entry back and keeps the history. `export` copies all of it.
`erase` removes a person's or project's lines, or everything, for good; what an erased person had taken back, rejected or limited stays so, without the name, as long as the feedback it is about exists. The folder may not lie in a Git repository unless ignored there. Nothing is sent
anywhere. A damaged line stops everything and is named. The Markdown profile holds names and notes: keep it as private as the store.

A new note that seems to speak of health, religion, politics, sexuality, origin or a criminal record is refused. This is a **word list, not a safeguard to rely on**:
it misses whatever is said in other words, and refuses harmless notes with a listed word ("the church scene is too long"). Notes in old files are not checked.
**Project names and the names of people are not checked at all.** The list does not suit them: Christian and Islam are names, and a project about a church or an illness has to
be called something. They are stored as given, so keep personal information out of them.

New feedback by a placeholder (`human:<name>`) or by the bare name of a model (`human:claude`) is refused; also a word list. A person whose name is on it writes the full name.

Limits: 14 aspects; 3 projects, 75 %, 365 days and the confidence rule are PROPOSED values; no learning from views or watch time; one writer at a time.
