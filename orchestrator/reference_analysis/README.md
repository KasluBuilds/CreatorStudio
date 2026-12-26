# reference_analysis

How well-received public videos are made, as one structured record per video that a planning step can search.
Status: IMPLEMENTED, unit-tested, and run live on 2026-12-26 with five openly licensed videos and one chart. The
conclusions were not judged by a person yet.

```
cd orchestrator
python -m reference_analysis find "how to linux"             # openly licensed videos, most views first
python -m reference_analysis add <address> --topic "..." --sheet   # measure one, delete the file, keep record and overview
python -m reference_analysis chart --count 5 --save          # music videos on a public chart: identity and numbers only
python -m reference_analysis observe <id> --section visuals --topic captions --at 145 --text "..." --by "<viewer>" --principle "..."
python -m reference_analysis asset <id> --kind graphic --what "..." --at 145 --words "title bar" --by "<viewer>"
python -m reference_analysis show [<id>]
python -m reference_analysis guide --tags zoom audio --json  # principles for a planning step
```

Records are kept in `Research/references/` on this computer (git-ignored).

## What a record holds

| Part | Contents |
|---|---|
| identity | address, title, creator, platform, dates of publication and retrieval |
| `popularity` | every number with who stated it, where, when, and what it counts |
| `licence` | what the uploader states; empty if it does not allow a copy |
| `findings` | `measured`: cuts, soft changes, punch-ins, zooms, shot lengths, pace by quarter, colour, loudness, pauses |
| `observations` | `observed`: what a named viewer saw at stated times |
| `principles` | `interpreted`: general rules, each with the findings it rests on |
| `identified_assets` | things worth searching for, with `reusable_from_reference: false`, always |
| `unknown`, `limits` | what nobody looked at, and why something was not measured |

## Rules

- A video is downloaded only if its uploader states CC BY, CC BY-SA or public domain **and** downloads are switched on, from
  the addresses its own server gives, after robots.txt. Videos longer than 20 minutes are refused. It is measured and deleted (unless `--keep`).
- Reading a reference again renews its facts and keeps observations, assets, earlier numbers and measurements.
- YouTube, TikTok and other platforms: identity and stated numbers only. No download, no way around their limits.
- A YouTube video of a creator you admire: `add <address>` (watch, shorts or youtu.be) stores its title and channel. Then watch it yourself and write down what you see with `observe`, with the time, your name and, in
  `--principle`, the general rule. These rules stand in `guide` beside the measured ones, always with who saw them.
- The licence of a video does not cover everything inside it. One public-domain video of the live run contains a clip of a
  known television series. Nothing is ever taken out of a reference.
- The word "trending" in topic or observations is refused unless a chart says so. Popularity does not prove that a technique caused it.

## Accuracy

- Checked on a made video with known edits (tests): cuts, a punch-in and a slow zoom are found at the right times.
- Checked by eye on one real video: of five soft changes, four were clearly visible, one could not be decided. Times of soft
  changes are accurate to about one second.
- Missed: jump cuts between nearly equal pictures, soft changes between moving pictures. Not recognised: speech, music, sound
  effects, captions, graphics. Whether a sound is music or room noise is not known.
- `sudden_rises_at_cuts` is compared with chance because speech alone rises suddenly several times per second.

robots.txt is asked under the name of the page reader; the file itself is loaded under the name of the asset client.

## Sources tried (2026-12-26)

| Source | Result |
|---|---|
| PeerTube through Sepia Search | works: views, licence, file. Views count one server only, so they are small |
| kworb.net charts | works: YouTube music videos; says nothing about other videos |
| YouTube oEmbed | works: title and channel; no views |
| YouTube pages, feeds and search; Reddit; Dailymotion | closed to programs by robots.txt; not asked. The YouTube Data API needs a key |
| TikTok Creative Center | gives a page without data unless a browser with a login is used; not used |
| Internet Archive copies of YouTube videos | the CC BY there was set by the person who copied them, not by the maker; not used |
| Wikimedia Commons | overloaded or refusing (429) on this day |

Needs ffmpeg and numpy. Without them the record is not measured; nothing is guessed.
