# upload_checks

Two questions, answered before time is lost: is this footage usable, and does this finished file fit the place it is meant for? Status: **implemented,
tested with real ffmpeg on generated media; not used on real footage, nothing was ever uploaded.** Standard library, ffmpeg and ffprobe.

From `orchestrator/`:

```
python -B -m upload_checks incoming "<folder>"            # plays every recording through; --quick reads only the headers
python -B -m upload_checks make-constant "<file>" --out "<other folder>" [--rate 25] [--sdr]
python -B -m upload_checks delivery "<video>" --for youtube tiktok reels shorts [--about texts.json]
```

Exit codes: 0 usable, 1 something was refused or could not be checked, 2 wrong call. `--json` prints everything.

| Verdict | Meaning |
|---|---|
| `ok` | nothing found |
| `look` | usable, but a person should know |
| `unknown` | could not be checked (a tool is missing, the file did not finish): never counted as good |
| `refused` | not usable like this; the line says what to do |

## Rules

- Files are only read. `make-constant` writes one new file into another folder, never beside the original and never over a file. The copy gets its name only after
  its rate, length, size and sound were compared with the original; a failed one is removed.
- **Phones and screen recorders** usually record with a changing frame rate, and the pipeline refuses that, because cuts would drift. `make-constant` repeats or
  leaves out single pictures so that every moment stays in place, copies every sound stream ffmpeg can read (others are named), and picks the usual rate nearest to the recording (30 when none is near). The picture is encoded again
  (H.264, CRF 16). A recording that gives errors while it is read is refused, because the copy would hide the damage. It runs only when asked; how such files are handled by default stays open (Q22). Catalogue the folder with the copies, not both.
- An HDR recording is named. `--sdr` turns it into an ordinary picture; a person must judge the colours.
- `delivery` plays the file through and compares with limits read on official pages; every limit has its address and day in `platforms.py`. What YouTube only recommends is a remark, not a refusal.
  Without `--about` the texts count as not checked. Credits that a licence demands must be in the text word for word.

## Limits

`incoming` plays only the first sound stream; damage in a further one is noticed by `make-constant`. A recording whose header states a wrong length gets no copy. Damage that the decoder repairs without a message is not seen. Whether a sound is speech, and whether the picture is sharp, is not judged. The limits of platforms are those of
their posting interfaces; the apps may differ, and accounts can have lower ones. Edit lists inside mp4 files are not checked. The free space is a rough estimate.
HDR conversion was only run on a generated clip; recordings with Dolby Vision were not tried.
