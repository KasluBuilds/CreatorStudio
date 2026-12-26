# asset_sources

Turns the editor's asset needs into media the edit can use. Status: IMPLEMENTED, unit-tested on synthetic data; what
was seen with real tools is listed under OBSERVED. The rights rules are those of `orchestrator/assets/`, unchanged.

## Use

```python
from asset_sources import resolve_needs, manifest_to_sources

result = resolve_needs(needs, workdir=..., library=None, providers=(), attestations=None, allow_external=False,
                       transport=None, size=(1920, 1080), frame_rate=(25, 1), private_terms=())
sources = manifest_to_sources(result.manifest)      # also after json.dump / json.load
```

- `needs`: `editor.AssetNeed` objects or their dicts. Two optional extras: `title` (exact words for a card or label) and
  `data` (diagram data).
- `library`: an `AssetLibrary`, its folder (with `index.json`), or a folder of files with `.rights.json` sidecars.
- `attestations`: a JSON file or a list, see "Quarantine".
- `size` and `frame_rate`: those of the timeline. `size` is 1920x1080 or 1080x1920.
- `private_terms`: a list of names or titles that must not be sent to an outside search (see "Wikimedia Commons").
- `transport`: by default the one the provider holds.

Command line (from `orchestrator/`):

```
python -B -m asset_sources search "<terms>" [--media image|video|audio]
python -B -m asset_sources card "<title>" --out file.png [--subtitle ...] [--size 1080x1920]
python -B -m asset_sources needs needs.json --workdir D [--library F] [--attestations A.json] [--search-external] [--allow-external]
```

Exit codes: 0 done, 1 some need is not satisfied, 2 refused with a coded message. `needs` writes `asset_manifest.json` and
`need_outcomes.json` into the work folder.

## How a need is resolved

1. The creator's library, then the project's own `<workdir>/library`, then folders with sidecars.
2. Local drawing, for `title_card`, `label` and `diagram`.
3. Outside search, for `b_roll`, `diagram`, `music`, `sfx`, when a provider is given. Files are downloaded only with
   `allow_external=True`, and then one per need.

Each need ends as `satisfied`, `quarantined` or `unmet`, with reason codes and up to 8 candidates for a person. One asset
serves one need. A title match is lexical: at least half of the keywords must appear (case and accents are ignored, word
endings are not); weaker matches are only listed. Moving pictures with a variable frame rate, or shorter than the need, are
refused. A second run with the same `workdir` downloads nothing again. Pictures are drawn again and compared with the files
of the earlier run; a file or record that differs is refused (`GENERATED_FILE_CHANGED`), never used.

A wrong library path, a damaged index or a damaged work folder raises `AssetSourceError` (`.code`, `.message`).

## Quarantine

An outside file, or an own file from a sidecar folder, stays quarantined until a named person attests it. The outcome holds
an `attestation_template`. The person checks the file and its source page, fills in `verifier` and `note`, sets
`watermark_checked` to true, and saves the entries as a JSON list for `attestations`. It counts only while the recorded facts
are the ones that person saw (`fingerprint`). This package never writes an attestation.

The name is recorded, **not proven**: anyone who can write the file can write any name. As a guard against mistakes only, it
must have a first and a last name and may not contain a tool or role word (`claude`, `agent`, `worker`, `coordinator`, ...;
list in `resolver.py`). A real person whose name contains such a word ("Ai Tanaka") is refused with a message that names the
word.

## Manifest

`{"schema_version", "width", "height", "frame_rate", "assets": [...], "attribution_text"}`. An asset has every
`edit_plan.SourceEntry` field plus `need_id`, `kind`, `keywords`, size, licence facts, `attribution`, `provenance` (drawn
pictures) and `warnings`: `LOW_RESOLUTION` (must be enlarged to reach the frame) and `DOES_NOT_FILL_FRAME` (another shape than
the frame, so bars stay unless it is zoomed). The file hash is called `content_hash`, as in the edit plan. For a still,
`duration_frames` is nominal (at least 10 s and twice the need). `attribution_text` goes into the video description.

## Drawn graphics

`title_card`, `label` (PNG with alpha) and `diagram` (`steps`, `comparison`, `bars`; data format in the docstring). Layout uses the
metrics of the installed font (Segoe UI, Arial or DejaVu Sans), libass draws, and the finished PNG is read back: every line
must be there, no line may be wider than measured, the outer margin must be empty. Text that does not fit is refused.
Contrast is checked (at least 4.5:1). `<name>.provenance.json` records generator, version, parameters and sha256.

`arrow` draws one curved arrow (PNG with alpha; right, down, left or up). The resolver does not use it; `asset_hunt` does.

Words come only from the need. Without `title`, a card or label shows the **description word for word**. A diagram needs
`data`, or a description in one of these forms; otherwise the need is unmet (`DIAGRAM_NEEDS_DATA`), nothing is invented:

```
Title: first -> second -> third
Title: straw = 2,4 kg; sawdust = 3,1 kg
Title: Left: a; b | Right: c; d
```

Two steps need the title; without one there must be at least three. A chart value written as text with exactly three
decimals (`1.200`, `1,200`) is refused as `CHART_VALUE_AMBIGUOUS`, because it may mean 1200; `0,125` is fine.

## Wikimedia Commons

`WikimediaCommonsProvider(HttpsTransport())`. API host `commons.wikimedia.org`, files only from `upload.wikimedia.org`,
no redirects, no cookies, a generic client name, at most 60 requests per transport. Only keywords are sent, never the
description or a project name.

A keyword is dropped when the text that would be sent contains a word of a private term: case and accents are ignored, and
from three letters on it also matches inside a longer word (`Kovač` stops `Kovačeva`, `Ana` stops `AnaKovac` but also
`banana`). From four letters on a final vowel is ignored (`Ivana` stops `Ivanin`). One or two letters match only a whole word.
**What still gets through:** other endings of three-letter names (`Anin` for `Ana`), endings that change a consonant, nicknames,
misspellings and translations. Add those forms to the list. The `search` command sends what is typed, without this check.

A licence counts only if name, URL, code and usage terms (the last two when present) all state the same
unported Creative Commons licence. Held for a person and not downloaded: public-domain statements, share-alike (the assets package does not accept it
by default), ported or contradictory licences, trademark or personality notes, CC BY without an author. The supplied sha1 is
compared after the download; a difference rejects the file.

The author field is free text and can be wrong or point elsewhere; the attesting person must read the source page and check
the credit line. Known placeholders ("see below", "own work", "unknown") count as no author.

## OBSERVED

2026-12-24, Windows 11, Python 3.14, ffmpeg 9.0.1, by the author of this package.

- **Live search**, topic "Pleurotus ostreatus", anonymous, 6 requests in total. The first three searches (one with
  `python -B -m asset_sources search "Pleurotus ostreatus" --limit 10`, over about 10 minutes) were answered with
  `API_ERROR: cirrussearch-too-busy-error` and ended as a coded refusal. The fourth, made by a script outside the
  repository through `WikimediaCommonsProvider`, returned 20 images, all parsed, 0 problems: 17 CC BY-SA (held:
  `SHARE_ALIKE`) and 3 CC BY 3.0 (could be acquired). Expect most Commons pictures to be share-alike.
- **Live quarantine**: `resolve_needs(..., allow_external=True)` fetched the licence page and the smallest CC BY picture (JPEG,
  2,377,124 bytes, 2272x1704, sha256 `5670f533...`) into a temp folder. The supplied sha1 matched, the file ended
  `quarantined` with no attestation and the manifest stayed empty; a second, offline run gave the same status without a
  request. The file was deleted. Its author field read "voir ci-dessous / see below"; the placeholder rule was added
  after this and is covered by a unit test only.
- **Drawing**: all templates in both sizes were drawn with real ffmpeg and looked at; Croatian letters are correct. A bar chart need
  went through `needs --size 1080x1920 --fps 30000/1001`, and its source passed `edit_plan.validate_plan(backend="local")`.


The rules for usage terms, more placeholder authors and private words were added after this run, in answer to a review. Of two
later live searches one was answered "too busy"; the other returned 25 images, whose usage terms all stated the same licence
as the other fields: 20 CC BY-SA (held), 5 CC BY (3 could be acquired, 2 were held). Nothing was downloaded.

## NOT TESTED

- Attesting a real outside file and using it in an edit; a live video or audio download; behaviour under long rate limits.
- Real creator footage or a real creator library.
- Drawing on a computer without Segoe UI.
