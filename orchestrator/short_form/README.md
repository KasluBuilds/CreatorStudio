# short_form: independent vertical shorts from a story brief (T-SFE-001, M-SFE-01)

**Evidence level: unit tests on synthetic data, plus ffmpeg checks on generated pictures (see "Observed"). Nothing here is
VERIFIED.** No real footage, no Resolve, no network. Standard library only.

## What it does
```python
from short_form import derive_shorts, ShortsConfig
result = derive_shorts(brief, inventory, transcript, config=ShortsConfig(), backend="local", project_slug=None,
                       subject_hints=None, quiet=None, material=None)
```
It takes the brief's `short_concepts`, refuses those that cannot stand alone, removes duplicates, and builds one validated
`edit_plan.EditPlan` (1080x1920, burned-in verbatim captions) per remaining short. It never invents a range: every short
is made of whole transcript segments the brief already named.

* `brief`: a creative_director `StoryBrief` or its `to_dict()`; it is checked with `validate_brief_dict` first.
* `inventory`: as in `edit_plan/planner.py`; every source also needs `width` and `height`, the DISPLAYED size (after rotation
  and pixel aspect). Without them the source is refused (`SOURCE_SIZE_MISSING`), its shape is never assumed.
* `transcript`: `{source_id: [{"start_frame", "end_frame", "text", "words"?}]}`, source frames, half-open. `words` time the
  captions if they match the text word for word; otherwise caption times are estimated from text length.
* `subject_hints`: `{source_id: [{"start_s", "end_s", "x", "width"?}]}`, parts (0..1) of the source picture's width.
  `short_form.motion.subject_hints(path, start_s, end_s, width=, height=)` estimates them from movement: right for one person in front of a
  fixed camera; no answer for a moving camera, two moving places or a still picture. It knows no faces, and a screen that flickers
  behind somebody can win. Such framings carry the flag `SUBJECT_ESTIMATED`.
* `quiet`: `{source_id: [(start_s, end_s)]}`, silence MEASURED in the sound; see "Pauses".
* `material`: the creative_director `Material` the brief was planned from. Pass it whenever it exists. A brief quotes only its
  moments, so a changed word in a segment between them can only be noticed with the material; without it such a short
  carries the flag `WORDS_NOT_CONFIRMED`. Extra, missing or moved segments are refused in both cases (`TRANSCRIPT_MISMATCH`).
* A transcript row may name its `speaker`; anyone but the creator is refused (`NOT_CREATOR_SPEECH`).
* Result: `ShortsResult(shorts, rejected, problems, profiles)`. `Short(concept_id, plan, platforms, checks)`. Bad data never
  raises; a bad `ShortsConfig` does (`ValueError`).

| Module | Purpose |
|---|---|
| `derive.py` | entry point, input checks, plan building, safe-area estimate |
| `selection.py` | refusals, sentence borders, handles, score, duplicates, promotional limit |
| `framing.py` | exact crop arithmetic, splitting for a moving subject |
| `captions.py` | splitting text into short chunks |
| `platforms.py` | platform limits as data, each with source, date and whether an official page confirms it |

## Refusals and flags
A refused concept has one or more of: `NO_PAYOFF`, `NO_HOOK`, `CONTEXT_DEPENDENCY`, `NOT_CREATOR_SPEECH`, `SENTENCE_CUT`,
`TOO_SHORT`, `TOO_LONG`, `NO_PLATFORM`, `DUPLICATE`, `LOWER_RANKED`, `PROMOTIONAL_LIMIT`, `SEVERAL_SOURCES`,
`SOURCE_UNAVAILABLE`, `NO_TRANSCRIPT`, `TRANSCRIPT_MISMATCH`, `RANGE_OUT_OF_SOURCE`, `CONCEPT_ID_INVALID`, `CONCEPT_INVALID`,
`PLAN_INVALID`.
Problems with the input: `BRIEF_INVALID`, `BRIEF_UNUSABLE`, `INVENTORY_INVALID`, `SOURCE_INVALID`, `SOURCE_SIZE_MISSING`,
`TRANSCRIPT_INVALID`, `HINT_INVALID`, `QUIET_INVALID`, `BACKEND_UNKNOWN`.

An accepted short lists in `checks["flags"]` what a person must look at: `CONTEXT_UNKNOWN`, `SENTENCE_UNKNOWN`, `NO_HOOK`,
`LATE_HOOK`, `JUMP`, `NEIGHBOUR_OVERLAPS`, `TRANSCRIPT_NOT_REVIEWED`, `WORDS_NOT_CONFIRMED`, `PAUSE_SHORTENED`, `BRIEF_NOTE` (the brief's own issues and doubts),
`SUBJECT_ESTIMATED`, `FRAMING_UNCHECKED`, `FRAMING_PARTLY_UNCHECKED`, `SUBJECT_MOVES`, `SUBJECT_DOES_NOT_FIT`, `CROPPED_TOP_BOTTOM`,
`PICTURE_ENLARGED`, `SAFE_AREA`, `TITLE_IS_A_LABEL`. An "unknown" is always a flag, never a pass.

* A concept without its own hook is refused by default (`require_hook=False` flags it instead).
* If the transcript has punctuation and what was said before the short has no end mark, the start is refused, even after a
  pause or with a capital letter. An unclear END after a long pause is only flagged (`SENTENCE_UNKNOWN`).
* Two shorts never share footage of the same speech and never say nearly the same words.
* Promotional shorts (`promotes_long_form`) only join independent ones and stay within `max_promotional_share` (default 0.34,
  always below 0.5). None is ever added to reach a share.
* Handles (0.10 s before, 0.25 s after) stop at neighbouring transcript segments.
* Several ranges of one recording keep their order; each jump gets a red marker, a check entry and a flag. Ranges of several
  recordings are refused.

## Framing
The plan's Transform acts on the picture fitted into the frame. For a source w x h in a frame W x H, f = min(W/w, H/h):
zoom = max(W/(w f), H/(h f)), rounded up to a permille; with S = w f zoom, pan = (1/2 - x) S, limited to +-(S - W)/2, so no
empty edge can show. A 1920x1080 source gets zoom 3161 and a pan within +-1166 px, and is enlarged 1.78 times. An already
vertical 9:16 source gets no Transform. A taller source is cut equally at top and bottom.
Without hints the centre is used and flagged. If the known subject is wider than the visible part, the whole picture is shown
with bars ("fit"). A framing change is only made in the middle of a transcript pause (default at least 0.3 s).

## Pauses
Only with `quiet`: a pause of more than 0.7 s between two transcript segments is cut down to about 0.35 s. Only frames that are
both between the segments and inside ONE measured quiet range are removed, so less goes if the quiet is shorter or a sound
lies in between; under 0.2 s nothing is cut. A pause directly after a moment for which the brief says "keep the beat after it"
stays whole. Each cut is in `checks["pauses_shortened"]`; the picture jumps there. Captions and lengths follow.

## Platforms and safe areas
Limits read on 2026-12-24 are in `platforms.py` with their URLs. Not confirmed by an official page, therefore implementer
defaults: the pixel size (all), the minimum length for TikTok and YouTube Shorts. No frame-rate range was found for YouTube.
The safe-area insets are official, but published for ADS; the controls over ordinary posts may differ.
The plan has no per-platform caption position: all variants of a short share one plan and differ in file name and checks. The
safe-area check compares an ESTIMATED text box (size and position from `edit_plan.capability`) with the insets; if they
collide, the variant has `safe_area_ok=False` and the short a `SAFE_AREA` flag. The plan is still returned.
With the default limit of 15 letters per caption the estimated box is clear of all three. The limit is hard: fast speech
gives shorter captions (at 3.5 words per second a few are under 0.4 s), not wider ones. Only a single word of more than 15
letters is wider; it is flagged.

## Backends
Every plan is validated for both backends; `backend` decides which one must pass, `checks["backends"]` shows both.
* `local`: the ffmpeg renderer burns the captions in and applies the Transform.
* `resolve`: captions and title become Text+ clips (`place_title`), the Transform becomes `set_transform`. Text size and
  position there are implementer defaults that were never seen in Resolve. Frame rates without a Resolve setting are refused.

## Observed
2026-12-24, Windows 11, Python 3.14, ffmpeg 9.0.1:
* `cd orchestrator && python -B -I -m unittest discover -s tests -p test_short_form.py`: 67 tests OK. The class `RealCrop`
  lets ffmpeg draw a marker column at a known place, applies the computed zoom and pan, and finds the marker within 2 pixels of
  the computed place with no empty edge, for 16:9, 4:3 and 9:16 pictures.
* One generated 320x180 clip whose marker jumps from 0.4 to 0.7 of the width in a pause was derived and then rendered once with
  `local_render.render_plan(profile="review")` (development version a69df7b and the caption size before edit-plan commit
  bc9e425; not part of this package's tests): 358 planned and
  358 rendered frames, 540x960, the marker at the centre in both framings, no black edge, captions readable.
* A generated clip with a tone and 4 s of silence, `quiet` given, rendered with `local_render` of main (f59d5f7): 342 planned and
  342 rendered frames; ffmpeg's `silencedetect` finds 0.37 s where the 4 s were.

## Limits, NOT TESTED
* Never run on real footage, a real transcript or in Resolve. No upload to any platform was tried.
* Hook, payoff and context are the brief's judgement plus a word list. Sentence borders are read from punctuation: "npr." looks
  like an end, and a transcript without punctuation gives "unknown".
* The brief says who speaks only per moment and in a warning text on the concept; a structured field would be safer.
* A hint gives only a horizontal position. Nothing detects faces or subjects here.
* Transcript times are trusted: a wrong time cuts a word. Handles do not look at the sound; `quiet` is trusted as given.
* Mean letter widths are used for text boxes; real text can be wider.
* The score weights, the ideal length and all `ShortsConfig` values are implementer defaults, not creator decisions.
