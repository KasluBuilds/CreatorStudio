"""ffmpeg arguments and filter graphs. Pure string building; every number comes from layout.py or the probe.

Frames are chosen by index, never by letting ffmpeg round timestamps: each source frame gets its index from its own
timestamp, that index decides whether it is shown, and the chosen frames are then numbered in order. A missing source
frame therefore gives a short chunk, which render.py refuses, instead of a silently repeated or black picture.

Inputs are read with -copyts. Without it ffmpeg shifts timestamps by an amount that depends on the container, on the
streams in use and on whether it seeked (observed: MPEG-TS was one frame off).
"""
from __future__ import annotations

from fractions import Fraction

from .layout import AudioClip, Interval, Layer, Picture
from .media import SourceMedia
from .model import PEAK_CEILING_DB, SAMPLE_RATE, Profile

DECLICK = SAMPLE_RATE // 200                 # 5 ms, inside the segment, at a hard cut
AUDIO_PREROLL = Fraction(1, 2)               # decoded and thrown away: codecs need a moment after a seek
QUIET = ["-hide_banner", "-nostdin", "-y", "-v", "error"]
_BT709 = "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709"


def scaled_size(pic: Picture, media: SourceMedia, out: tuple[int, int]) -> tuple[float, float]:
    """Size of the whole scaled picture in output pixels; a large zoom makes it larger than the frame."""
    f = min(out[0] / media.width, out[1] / media.height) * pic.transform.zoom_permille / 1000
    return media.width * f, media.height * f


def _seek(at: Fraction) -> tuple[list, Fraction]:
    """`-ss` in whole microseconds (ffmpeg's resolution), counted from the container start, and its exact value."""
    at = max(Fraction(0), Fraction(int(at * 1000000), 1000000))
    return (["-ss", f"{int(at * 1000000)}us"] if at else []), at


class ChunkGraph:
    """The picture of consecutive intervals: one ffmpeg process, one H.264 piece."""

    def __init__(self, items: list[Interval], media: dict[str, SourceMedia], rate: Fraction,
                 timeline: tuple[int, int], out: tuple[int, int]):
        self.media, self.rate, self.timeline, self.out = media, rate, timeline, out
        self.start, self.frames = items[0].start, items[-1].end - items[0].start
        # Many short intervals: starting thread pools costs more than they save.
        self.threads = "4" if sum(x.inputs for x in items) <= 2 else "1"
        self.inputs: list[str] = ["-copyts", "-filter_complex_threads", self.threads]
        self._n_inputs = self._n_labels = 0
        self.parts: list[str] = []
        ends = [self._interval(x) for x in items]
        self.last = ends[0]
        if len(ends) > 1:
            self.last = self._add("".join(f"[{x}]" for x in ends), f"concat=n={len(ends)}:v=1:a=0")

    def finish(self, ass_name: str | None) -> str:
        """The complete graph, ending in [out]. Text is drawn on its own clock (see text.py)."""
        tb = f"settb={self._tb}"
        text = f"settb=1/10,setpts=N+{self.start},ass={ass_name}," if ass_name else ""
        fps = f"fps={self.rate.numerator}/{self.rate.denominator}:start_time=0"   # gives every frame its duration
        return ";".join([*self.parts, f"[{self.last}]{text}{tb},setpts=N,{fps},format=yuv420p,{_BT709}[out]"])

    @property
    def _tb(self) -> str:
        return f"{self.rate.denominator}/{self.rate.numerator}"

    def _add(self, sources: str, filters: str) -> str:
        self._n_labels += 1
        self.parts.append(f"{sources}{filters}[n{self._n_labels}]")
        return f"n{self._n_labels}"

    def _black(self, frames: int) -> str:
        r = f"{self.rate.numerator}/{self.rate.denominator}"
        return self._add("", f"color=c=black:s={self.out[0]}x{self.out[1]}:r={r},format=yuv444p,"
                             f"trim=end_frame={frames},{_BT709}")

    def _interval(self, it: Interval) -> str:
        label = self._black(it.end - it.start)
        for layer in it.layers:
            label = self._layer(label, layer, it)
        return label

    def _layer(self, below: str, layer: Layer, it: Interval) -> str:
        if layer.kind == "clip":
            return self._over(below, layer.pictures[0], it)
        done, n = it.start - layer.blend_start, layer.blend
        if layer.kind == "dissolve":         # both pictures over the same background, then mixed
            self._n_labels += 1
            a, b = f"n{self._n_labels}a", f"n{self._n_labels}b"
            self.parts.append(f"[{below}]split[{a}][{b}]")
            return self._mix(self._over(a, layer.pictures[0], it), self._over(b, layer.pictures[1], it), done, n + 1)
        shown, black = self._over(below, layer.pictures[0], it), self._black(it.end - it.start)
        # Out: the last frame before the cut is fully black. In: the first frame after it already shows a little.
        return self._mix(shown, black, done, n) if layer.kind == "dip_out" else self._mix(black, shown, done, n + 1)

    def _mix(self, a: str, b: str, done: int, steps: int) -> str:
        """Frame k of this interval shows (done + k + 1) / steps of `b`."""
        return self._add(f"[{a}][{b}]", f"xfade=transition=fade:duration={float(steps / self.rate):.6f}:"
                                        f"offset={float(-(done + 1) / self.rate):.6f}")

    def _over(self, below: str, pic: Picture, it: Interval) -> str:
        m, t = self.media[pic.source_id], pic.transform
        (w, h), (tw, th) = self.out, self.timeline
        # The size is computed inside ffmpeg from the decoded picture, after its automatic rotation.
        f = f"min({w}/(iw*sar),{h}/ih)*{t.zoom_permille}/1000"
        matrix = f":in_color_matrix={m.matrix}" if m.matrix else ""
        scale = (f"scale=w='max(1,round(iw*sar*{f}))':h='max(1,round(ih*{f}))'{matrix}:out_color_matrix=bt709"
                 f":out_range=tv:flags=bicubic+accurate_rnd+full_chroma_int,setsar=1,"
                 f"format={'yuva444p' if m.alpha else 'yuv444p'},{_BT709}")
        picture = self._add(f"[{self._n_inputs}:{m.video}]", self._frames(pic, m, it, scale))
        self._n_inputs += 1
        x, y = f"floor((W-w)/2+{t.pan_px}*{w}/{tw})", f"floor((H-h)/2-({t.tilt_px})*{h}/{th})"
        return self._add(f"[{below}][{picture}]", f"overlay=x='{x}':y='{y}':eval=init:format=yuv444:shortest=1")

    def _frames(self, pic: Picture, m: SourceMedia, it: Interval, scale: str) -> str:
        """Exactly one picture per timeline frame of the interval, numbered 0, 1, 2 ... in the timeline's time base."""
        n = it.end - it.start
        if pic.still:
            self.inputs += ["-protocol_whitelist", "file", "-i", m.path]
            return f"trim=end_frame=1,{scale},tpad=stop={n - 1}:stop_mode=clone,settb={self._tb},setpts=N"
        first, last = pic.source_frame(it.start), pic.source_frame(it.end - 1)
        # Aim half a frame early, so timestamp rounding in the container cannot skip the wanted frame.
        seek, _ = _seek(m.video_start + (first - Fraction(1, 2)) / pic.rate - m.seek_margin)
        self.inputs += ["-threads", self.threads, *seek, "-protocol_whitelist", "file", "-i", m.path]
        s, r, offset = pic.rate, self.rate, it.start - pic.record_in
        inv = 1 / pic.step

        def shown_at(index: str) -> str:     # the timeline frame, from record_in, at which a source frame appears
            return f"ceil(({index}-{pic.first})*{inv.numerator}/{inv.denominator})"

        keep = f"between(pts,{first},{last})"
        if pic.step > 1:                     # drop source frames that never reach the screen
            keep += f"*gt({shown_at('pts+1')},{shown_at('pts')})"
        chain = (f"settb=AVTB,setpts='round((T-({float(m.container_start + m.video_start):.6f}))"
                 f"*{s.numerator}/{s.denominator})',select='{keep}',")
        if pic.step >= 1:
            return f"{chain}settb={self._tb},setpts=N,{scale}"
        # Slower source: repeat frames. The repeats of the last one are added explicitly.
        k = -((-(last - pic.first) * inv.numerator) // inv.denominator)
        chain += (f"setpts='round(max(0,{shown_at(f'(N+{first})')}-({offset}))*1000000*{r.denominator}/{r.numerator})',"
                  f"settb={self._tb},fps={r.numerator}/{r.denominator}:start_time=0,"
                  f"tpad=stop={n - 1 - max(0, k - offset)}:stop_mode=clone,trim=end_frame={n},")
        return chain + scale


def video_encoder(profile: Profile, rate: Fraction) -> list[str]:
    """Pieces are joined by stream copy, so all share one parameter set. Without B-frames decode order is display
    order, and pieces of any length (even one frame) join without timestamp repairs."""
    return ["-an", "-c:v", "libx264", "-preset", profile.preset, "-crf", str(profile.crf), "-bf", "0",
            "-g", str(max(1, round(2 * rate))), "-x264-params", "stitchable=1", "-pix_fmt", "yuv420p", *color_tags(),
            "-video_track_timescale", str(timescale(rate)), "-fps_mode", "passthrough"]


def color_tags() -> list[str]:
    return ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]


def timescale(rate: Fraction) -> int:
    """A multiple of the rate's numerator, so one frame is a whole number of ticks."""
    return rate.numerator * -(-10000 // rate.numerator)


def audio_extract(batch: list[tuple[AudioClip, SourceMedia, str]]) -> list[str]:
    """Each clip becomes raw 48 kHz stereo float samples, at most the exact number the timeline has room for."""
    inputs, parts, outputs = [], [], []
    for i, (clip, m, name) in enumerate(batch):
        at = m.zero + clip.start_s
        seek, real = _seek(at - AUDIO_PREROLL)
        skip = max(0, round((at - real) * SAMPLE_RATE))
        inputs += [*seek, "-protocol_whitelist", "file", "-i", m.path]
        n, ramp = clip.samples, min(DECLICK, clip.samples // 2)
        stereo = "pan=stereo|c0=c0|c1=c0" if m.channels == 1 else "aformat=channel_layouts=stereo"
        zero = round((m.container_start + real) * SAMPLE_RATE)       # late sound is preceded by silence
        # Two steps: with a rate change in the same step, first_pts is not applied at the output rate and the sound shifts.
        f = [stereo, f"aresample={SAMPLE_RATE}", f"aresample={SAMPLE_RATE}:async=1:first_pts={zero}", "aformat=sample_fmts=fltp",
             f"atrim=start_sample={skip}:end_sample={skip + n}", "asetpts=N"]
        if clip.gain_db:
            f.append(f"volume={clip.gain_db}dB:precision=float")
        if clip.fade_in and ramp:
            f.append(f"afade=t=in:ss=0:ns={ramp}")
        if clip.fade_out and ramp:
            f.append(f"afade=t=out:ss={n - ramp}:ns={ramp}")
        parts.append(f"[{i}:{m.audio}]{','.join(f)}[a{i}]")
        outputs += ["-map", f"[a{i}]", "-f", "f32le", name]
    return [*QUIET, "-copyts", *inputs, "-filter_complex", ";".join(parts), *outputs]


def raw_inputs(names: list[str]) -> list[str]:
    return [x for n in names for x in ("-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", "2", "-i", n)]


def mix(count: int, first_input: int, samples: int, *, gain_db: float = 0.0, limit: bool = True) -> str:
    """Plain sum of the tracks (no level riding), then a limiter that leaves everything below the ceiling alone."""
    if not count:
        return f"anullsrc=r={SAMPLE_RATE}:cl=stereo,atrim=end_sample={samples}"
    f = "".join(f"[{first_input + i}:a]" for i in range(count))
    f += f"amix=inputs={count}:normalize=0:duration=longest," if count > 1 else ""
    f += f"volume={gain_db:.2f}dB:precision=float" if gain_db else "anull"
    if limit:
        f += f",alimiter=limit={10 ** (PEAK_CEILING_DB / 20):.4f}:level=0:latency=1:attack=5:release=50"
    return f + f",atrim=end_sample={samples}"
