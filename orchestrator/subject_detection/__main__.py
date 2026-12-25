"""python -B -m subject_detection "<video>" --model <file> [--from S] [--to S] [--json]

Exit codes: 0 looked, 1 the recording could not be read, 2 the model is unavailable or the call is wrong."""
from __future__ import annotations

import argparse
import json
import sys

from creator_state import media

from .detector import FaceDetector, Unavailable
from .hints import hints_from
from .look import look


def main(argv=None, out=None) -> int:
    out = out or sys.stdout
    ap = argparse.ArgumentParser(prog="subject_detection", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video")
    ap.add_argument("--model", required=True)
    ap.add_argument("--from", dest="start", type=float, default=0.0)
    ap.add_argument("--to", dest="end", type=float)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        detector = FaceDetector(a.model)
    except Unavailable as exc:
        print(f"unavailable: {exc}", file=out)
        return 2
    p = media.Prober.detect().probe(a.video)
    info = media.parse_ffprobe(p["data"], "video") if p["status"] == "ok" else None
    if not info or not info["video"] or not info["container"]["duration_seconds"]:
        print("failed: no readable picture in this file", file=out)
        return 1
    v, end = info["video"][0], a.end or info["container"]["duration_seconds"]
    seen = look(a.video, a.start, end, detector, width=v["display_width"], height=v["display_height"])
    rows = hints_from(seen.tracks, a.start, end)
    if a.json:
        print(json.dumps(seen.to_dict() | {"subject_hints": rows}, indent=2), file=out)
    else:
        print(f"{seen.status}: {seen.pictures} picture(s), {len(seen.tracks)} anonymous track(s) {seen.reason}".rstrip(), file=out)
        for k in seen.tracks:
            print(f"  person {k.number}: {k.start_s:.1f}-{k.end_s:.1f} s, seen in {len(k.seen)} picture(s)", file=out)
        for r in rows:
            print(f"  keep in the picture {r['start_s']:.1f}-{r['end_s']:.1f} s: centre {r['x']:.2f}, width {r['width']:.2f}", file=out)
    return int(seen.status != "ok")


if __name__ == "__main__":
    sys.exit(main())
