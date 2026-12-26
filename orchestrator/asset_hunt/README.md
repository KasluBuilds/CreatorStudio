# asset_hunt

From something seen in a reference video to a file with known rights in the asset library.
Status: IMPLEMENTED, unit-tested, and run live on 2026-12-26 for assets identified in five reference videos. No downloaded
file is approved: that needs a person.

```
cd orchestrator
python -m asset_hunt hunt <reference id> <asset id> [--text "WORDS FOR A TITLE BAR"]
python -m asset_hunt find "sunset" --kind video [--usable] [--json]
python -m asset_hunt reject <asset id> --by "<viewer>" --why "<what is wrong>" [--watermark]
python -m asset_hunt words <asset id> "zalazak sunca" "stablo"     # so that a Croatian video finds a file with an English title
python -m asset_hunt approve <asset id> --by "<your name>" --note "<what you checked>" --no-watermark     # for a person only
```

## The way of one asset

1. `reference_analysis` holds the reference (address, creator, licence) and the asset seen in it (kind, time, search words, and
   the exact work if its name is known). It is marked as not reusable from there, always.
2. The exact work is searched first, by its name or maker. It counts only with a licence of its own.
3. Then an equivalent by the search words: Internet Archive, then the category pages of Wikimedia Commons.
4. Every candidate goes through the rights rules of `assets`: a complete Creative Commons statement that allows commercial use
   and changes, a named maker, a licence text that can be stored. Anything unknown or contradictory (a second licence, "all rights
   reserved", "in copyright", "non-commercial", "share alike", "without permission" on the page of the Archive; other wordings and languages can slip
   through to the person who approves) is not even downloaded.
5. At most three files are tried. The file is checked (type, size, checksum, readable by ffprobe) and stored in `Assets/library`
   **in quarantine**, with licence text, credit line and source page.
6. If nothing fits: a simple sound (whoosh, click, pop, hit, riser) is computed, a curved arrow is drawn, or a title bar is drawn from given words. For
   everything else the answer is "not found".
7. `Assets/hunts/<reference>-<asset>.json` keeps the whole way, also every refused candidate with the reason.

`find` is what the Editor asks. `usable` is decided at that moment from the library and the file on disk. After `approve`, the
existing `asset_sources.resolve_needs(library=Assets/library)` picks the file by itself (tested).

## What the program cannot see

Marks in the picture, spoken marks in a sound, and whether the file suits the video. In the live run a "CC0" animation carried the
artist's name in a corner; it was found by looking and rejected. A rejected file is never offered again. Search words are
phrases: "excited reaction" in quotation marks finds less and better than two single words.

## Why a person has to approve

A statement of rights is made by whoever uploaded the file, and it can be false. In the live run the Archive listed a studio film
of 1995 as "CC0" with the studio as maker, which passes every rule a program can check. Open the source page, ask yourself
whether this person can have made this file, look at or listen to it, and only then approve.

## Sources

| Source | State (2026-12-26) |
|---|---|
| Internet Archive | used. Items without a maker and copies of YouTube videos are refused |
| Wikimedia Commons, categories | used through its documented interface, like the older `asset_sources.commons`. Note: its robots.txt closes that path (`/w/`) to crawlers; whether Openverse should be treated the same way is the open question below. It sometimes answers "too many requests" (429), then it is left out and named under `problems` |
| Openverse | **not used**: its robots.txt closes the search addresses to programs, although the interface is publicly documented. A decision for the owner |
| Freesound | without a login only previews can be loaded; previews are refused |
| Stock sites, YouTube Audio Library | need a login or forbid automated loading; not used |

Originals made here copy nothing. How they sound was not judged by a person yet.
