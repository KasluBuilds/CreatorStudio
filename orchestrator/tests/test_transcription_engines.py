"""Tests for transcription_engines (T-TRN-001). No model file, network or real footage; ffmpeg is faked except for one
class that checks the installed build when it is there."""

import contextlib
import io
import json
import math
import random
import shutil
import struct
import sys
import tempfile
import time
import unittest
import wave
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from media_analysis.audio_analysis import analyze_wav
from media_analysis.models import CapabilityError, MediaAnalysisError, MediaRef
from media_analysis.transcription import (Transcript, TranscriptionProvider, TranscriptionRequest, load_transcript,
                                          run_transcription, save_transcript)
from transcription_engines import (EngineError, ExternalProvider, FfmpegWhisperProvider, RunResult, choose, default_runner,
                                   discover, evaluate, load_engine_file,
                                   export_transcript, format_table, import_transcript, plan_chunks, to_srt, to_vtt,
                                   transcribe_wav)
from transcription_engines.__main__ import main
from transcription_engines.ffmpeg_whisper import escape_filter_value, parse_output

RATE = 8000


def write_wav(path, parts):
    """parts: (seconds, loud). A loud part is a tone, a quiet one is silence."""
    pcm = array("h")
    for seconds, loud in parts:
        pcm.extend(int(9000 * math.sin(i * 0.3)) if loud else 0 for i in range(int(seconds * RATE)))
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, RATE, 0, "NONE", ""))
        w.writeframes(pcm.tobytes())
    return path


def write_model(path, vocab=51865, body=b"weights"):
    path.write_bytes(struct.pack("<II", 0x67676D6C, vocab) + body)
    return path


class Seg:
    def __init__(self, start_s, end_s, text):
        self.start_s, self.end_s, self.text = start_s, end_s, text


class FakeFfmpeg:
    """Answers like the real filter. `reply(start_s, duration_s) -> [(start_ms, end_ms, text)]`."""

    def __init__(self, reply=None, *, has_filter=True, returncode=0, log="", stdout=None, processed=None):
        self.reply = reply or (lambda s, d: [(0, int(d * 1000), f"text from {s:.0f}")])
        self.has_filter, self.returncode, self.log, self.stdout = has_filter, returncode, log, stdout
        self.processed, self.calls = processed, []

    def __call__(self, argv, timeout_s):
        assert isinstance(argv, list) and all(isinstance(a, str) for a in argv) and timeout_s > 0
        if "-version" in argv:
            return RunResult(0, b"ffmpeg version 9.0-test Copyright", b"")
        if "-h" in argv:
            return RunResult(0, b"whisper AVOptions:" if self.has_filter else b"Unknown filter 'whisper'.", b"")
        self.calls.append(argv)
        start, duration = float(argv[argv.index("-ss") + 1]), float(argv[argv.index("-t") + 1])
        out = self.stdout
        if out is None:
            out = "".join(json.dumps({"start": a, "end": b, "text": t}, ensure_ascii=False) + "\n"
                          for a, b, t in self.reply(start, duration)).encode("utf-8")
        n = int((duration if self.processed is None else self.processed) * 16000)
        log = f"[w @ 0] run transcription at 0 ms, {n}/{n} samples ({duration:.2f} seconds)...\n{self.log}"
        return RunResult(self.returncode, out, log.encode("utf-8"), 200 * 2**20)


class TempCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def assertCode(self, code, fn, *args, **kw):
        with self.assertRaises(EngineError) as cm:
            fn(*args, **kw)
        self.assertEqual(cm.exception.code, code, str(cm.exception))
        return str(cm.exception)

    def file(self, name, content):
        p = self.dir / name
        p.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return p


class TestChunks(TempCase):
    def plan(self, parts, **kw):
        a = analyze_wav(write_wav(self.dir / "a.wav", parts), "m1")
        chunks = plan_chunks(a, **kw)
        self.assertEqual(chunks[0].start_s, 0.0)
        self.assertAlmostEqual(chunks[-1].end_s, a.duration_s, places=3)
        for x, y in zip(chunks, chunks[1:]):
            self.assertEqual(x.end_s, y.start_s)                     # nothing left out, nothing twice
        return chunks

    def test_cuts_in_the_longest_pause(self):
        chunks = self.plan([(6, 1), (0.5, 0), (2, 1), (1, 0), (6, 1)], max_chunk_s=10.0)
        self.assertEqual([c.end_cut for c in chunks], ["pause", "end"])
        self.assertAlmostEqual(chunks[0].end_s, 9.0, delta=0.15)

    def test_no_pause_is_reported_as_forced(self):
        chunks = self.plan([(23, 1)], max_chunk_s=10.0)
        self.assertEqual([c.end_cut for c in chunks[:-1]], ["forced"] * (len(chunks) - 1))
        self.assertTrue(all(1.0 <= c.duration_s <= 10.0 for c in chunks))

    def test_long_pause_is_isolated_not_dropped(self):
        chunks = self.plan([(3, 1), (5, 0), (3, 1)])
        self.assertEqual([c.kind for c in chunks], ["speech_possible", "long_quiet", "speech_possible"])
        self.assertGreater(chunks[0].end_s, 3.0)                     # the soft end of the speech stays with it
        self.assertEqual(len(self.plan([(3, 1), (5, 0), (3, 1)], isolate_quiet_s=None)), 1)

    def test_edges_silence_and_settings(self):
        self.assertEqual([c.kind for c in self.plan([(4, 0), (3, 1), (4, 0)])],
                         ["long_quiet", "speech_possible", "long_quiet"])
        self.assertTrue(all(c.duration_s <= 28 for c in self.plan([(60, 0)])))
        a = analyze_wav(write_wav(self.dir / "b.wav", [(1, 1)]), "m1")
        self.assertCode("BAD_SETTING", plan_chunks, a, 40)
        self.assertCode("BAD_SETTING", plan_chunks, a, 20, 0.1)


class TestProvider(TempCase):
    def setUp(self):
        super().setUp()
        self.model = write_model(self.dir / "ggml-test.bin")
        self.wav = write_wav(self.dir / "talk.wav", [(3, 1), (5, 0), (3, 1)])

    def provider(self, fake=None, language="hr", model=None, **kw):
        return FfmpegWhisperProvider(model or self.model, language, ffmpeg="ffmpeg", runner=fake or FakeFfmpeg(), **kw)

    def run_it(self, fake=None, language="hr", request_language=None, **kw):
        p = self.provider(fake, language, **kw)
        ref = MediaRef("vid1", str(self.wav), duration_s=11.0)
        return p, run_transcription(p, TranscriptionRequest(ref, str(self.wav), request_language))

    def test_result_is_validated_unverified_and_on_the_recording_timeline(self):
        text = '  Šta\u0107 je "ovo", ovaj, ovaj\\?'                 # decomposed or odd text must survive as it is
        fake = FakeFfmpeg(lambda s, d: [] if s and s < 5 else [(500, 1500, text)])
        p, t = self.run_it(fake)
        self.assertIsInstance(p, TranscriptionProvider)
        self.assertEqual([s.text for s in t.segments], [text, text])
        self.assertAlmostEqual(t.segments[1].start_s, 7.7 + 0.5, places=3)
        self.assertEqual((t.verification, t.word_timestamps), ("unverified", "none"))
        self.assertIsNone(t.segments[0].words)
        self.assertIsNone(t.segments[0].language)                     # our own hint is not an engine finding
        self.assertIn("ggml-test.bin+sha256-", t.provenance.version)
        self.assertNotIn(str(self.dir), json.dumps(t.to_dict()))
        self.assertEqual(len(p.last_run["chunks"]), 3)
        self.assertEqual(p.last_run["peak_memory_bytes"], 200 * 2**20)

    def test_command_line_is_safe_and_covers_the_audio(self):
        fake = FakeFfmpeg()
        self.run_it(fake)
        argv = fake.calls[0]
        graph = argv[argv.index("-af") + 1]
        self.assertIn(":language=hr:", graph)
        self.assertIn("destination=-", graph)
        self.assertNotIn("translate", graph)
        total = sum(float(a[a.index("-t") + 1]) for a in fake.calls)
        self.assertAlmostEqual(total, 11.0, places=2)

    def test_escaping(self):
        self.assertEqual(escape_filter_value("C:/a b/x.bin"), "C\\\\:/a b/x.bin")
        self.assertEqual(escape_filter_value("a'[1],b;c"), "a\\\\\\'\\[1\\]\\,b\\;c")

    def test_unavailable_reasons_are_specific(self):
        cases = {"MODEL_MISSING": dict(model=self.dir / "none.bin"),
                 "MODEL_INVALID": dict(model=self.file("junk.bin", b"not a model at all")),
                 "MODEL_PATH_UNSUPPORTED": dict(model=write_model(self.dir / "ggml-č.bin")),
                 "FILTER_MISSING": dict(fake=FakeFfmpeg(has_filter=False)),
                 "LANGUAGE_UNSUPPORTED": dict(model=write_model(self.dir / "en.bin", 51864))}
        for code, kw in cases.items():
            with self.subTest(code):
                p = self.provider(**kw)
                self.assertFalse(p.capabilities().available)
                self.assertIn(code, p.capabilities().reason)
                with self.assertRaisesRegex(CapabilityError, code):
                    run_transcription(p, TranscriptionRequest(MediaRef("v", "x"), str(self.wav)))
                if code in ("MODEL_MISSING", "FILTER_MISSING"):
                    self.assertIn(code, p.version)                    # the pipeline reads the version first
                self.assertCode(code, transcribe_wav, p, self.wav, "v")

    def test_language_is_checked_because_the_filter_does_not(self):
        self.assertCode("LANGUAGE_UNSUPPORTED", self.provider, language="xx")
        with self.assertRaisesRegex(CapabilityError, "xx"):
            self.run_it(language="auto", request_language="xx")
        fake = FakeFfmpeg()
        self.run_it(fake, language="auto", request_language="hr-HR")
        self.assertIn(":language=hr:", " ".join(fake.calls[0]))

    def test_detected_language_is_recorded_only_in_auto_mode(self):
        fake = FakeFfmpeg(log="[w @ 0] whisper_full_with_state: auto-detected language: hr (p = 0.75)")
        _, t = self.run_it(fake, language="auto")
        self.assertEqual((t.segments[0].language, t.segments[0].language_confidence), ("hr", 0.75))

    def test_engine_failures(self):
        cases = [("ENGINE_FAILED", dict(returncode=1, log="[x @ 0] Error: boom")),
                 ("MODEL_LOAD_FAILED", dict(returncode=1, log="[x @ 0] Failed to initialize whisper context from model: "
                                                              "C:/Users/someone/m.bin")),
                 ("ENGINE_FAILED", dict(log="[w @ 0] Failed to process audio with whisper.cpp")),
                 ("AUDIO_NOT_PROCESSED", dict(processed=1.0)),
                 ("EMPTY_OUTPUT", dict(stdout=b"")),
                 ("ENGINE_BAD_OUTPUT", dict(stdout=b"garbage\n")),
                 ("ENGINE_BAD_OUTPUT", dict(stdout=b'{"start":0,"end":100,"text":"\xff"}\n')),
                 ("ENGINE_BAD_OUTPUT", dict(stdout=b'{"start":0,"end":100,"text":"x\\ud800"}\n')),
                 ("ENGINE_BAD_OUTPUT", dict(stdout=b'{"start":900,"end":100,"text":"a"}\n')),
                 ("ENGINE_BAD_OUTPUT", dict(stdout=b'{"start":0.5,"end":100,"text":"a"}\n'))]
        for code, kw in cases:
            with self.subTest(code=code, **kw):
                message = self.assertCode(code, self.run_it, FakeFfmpeg(**kw))
                self.assertNotIn("someone", message)

    def test_spoken_words_in_the_log_are_not_errors(self):
        fake = FakeFfmpeg(log='[w @ 0]   [0-900]: "it failed to process audio, unknown language"')
        self.assertEqual(len(self.run_it(fake)[1].segments), 3)

    def test_unescaped_quotes_in_filter_output(self):
        self.assertEqual(parse_output('{"start":0,"end":10,"text":"she said "hi" to me"}\n'),
                         [(0, 10, 'she said "hi" to me')])

    def test_suspicious_places_are_marked_and_kept(self):
        fake = FakeFfmpeg(lambda s, d: [(0, 90000, "Hvala na gledanju.")])
        p, t = self.run_it(fake)
        codes = [w["code"] for w in p.last_run["warnings"]]
        for code in ("TIME_CLAMPED", "TEXT_IN_QUIET", "REPEATED_TEXT"):
            self.assertIn(code, codes)
        self.assertEqual(len(t.segments), 3)
        self.assertLessEqual(t.segments[-1].end_s, 11.0)

    def test_sound_without_text_is_reported(self):
        wav = write_wav(self.dir / "long.wav", [(20, 1), (1, 0), (20, 1), (1, 0), (10, 1)])
        def missing(reply):
            p = self.provider(FakeFfmpeg(reply))
            transcribe_wav(p, wav, "v")
            return [(w["start_s"], w["end_s"]) for w in p.last_run["warnings"] if w["code"] == "SOUND_WITHOUT_TEXT"]
        full = lambda s, d: [(0, int(d * 1000), f"text {s}")]
        self.assertEqual(missing(full), [])
        for reply, start in ((lambda s, d: [] if 10 < s < 30 else full(s, d), 21.0),
                             (lambda s, d: [(0, 1000, "short")] if 10 < s < 30 else full(s, d), 21.5)):
            (a, b), = missing(reply)
            self.assertAlmostEqual(a, start, delta=0.2)
            self.assertAlmostEqual(b, 41.0, delta=0.2)
        self.assertEqual(self.run_it(FakeFfmpeg(lambda s, d: [] if 3 < s < 5 else full(s, d)))[0].last_run["warnings"], [])

    def test_sound_labels_are_marked(self):
        texts = iter(["[Music]", "(zvono)", "Rekao je [nešto] tiho."])
        p, t = self.run_it(FakeFfmpeg(lambda s, d: [(0, 900, next(texts))]))
        self.assertEqual([w["text"] for w in p.last_run["warnings"] if w["code"] == "SOUND_LABEL"], ["[Music]", "(zvono)"])
        self.assertEqual(len(t.segments), 3)

    def test_settings_in_the_provenance_cannot_lie(self):
        p = self.provider()
        t = transcribe_wav(p, self.wav, "vid1")
        self.assertEqual(t.provenance.settings["model_file"], "ggml-test.bin")
        self.assertEqual(len(t.provenance.settings["model_sha256"]), 64)
        self.assertEqual((t.provenance.settings["language"], t.requested_language), ("hr", "hr"))
        self.assertIsNone(transcribe_wav(self.provider(language="auto"), self.wav, "v").requested_language)
        self.assertCode("BAD_SETTING", p.transcribe,
                        TranscriptionRequest(MediaRef("v", "x"), str(self.wav), None, {"beam_size": 5}))

    def test_two_models_never_share_a_transcript_id(self):
        other = write_model(self.dir / "ggml-other.bin", body=b"different")
        self.assertNotEqual(self.run_it()[1].transcript_id, self.run_it(model=other)[1].transcript_id)

    def test_bad_audio(self):
        p = self.provider()
        self.assertCode("AUDIO_MISSING", transcribe_wav, p, self.dir / "none.wav", "v")
        self.assertCode("AUDIO_INVALID", transcribe_wav, p, self.file("x.wav", "not audio"), "v")
        self.assertCode("AUDIO_TOO_SHORT", transcribe_wav, p, write_wav(self.dir / "s.wav", [(0.1, 1)]), "v")

    def test_default_runner(self):
        r = default_runner([sys.executable, "-c", "print('ok')"], 60)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, b"ok"))
        self.assertCode("ENGINE_TIMEOUT", default_runner, [sys.executable, "-c", "import time; time.sleep(30)"], 0.5)
        self.assertCode("FFMPEG_NOT_STARTED", default_runner, [str(self.dir / "no-such-program")], 5)


SRT = "1\n00:00:01,000 --> 00:00:02,500\nŠto će ovaj, ovaj kaj?\ndrugi red \n\n2\n00:00:03,000 --> 00:00:04,000\nBu, bu.\n"


class TestImport(TempCase):
    def load(self, name, content, **kw):
        return import_transcript(self.file(name, content), "vid1", **kw)

    def test_srt_text_is_exact(self):
        for encoded in (SRT.encode("utf-8"), SRT.encode("utf-8-sig"), SRT.replace("\n", "\r\n").encode("utf-8")):
            t = self.load("a.srt", encoded, duration_s=10, language="hr")
            self.assertEqual([s.text for s in t.segments], ["Što će ovaj, ovaj kaj?\ndrugi red ", "Bu, bu."])
            self.assertEqual((t.segments[0].start_s, t.segments[0].end_s), (1.0, 2.5))
        self.assertEqual((t.verification, t.requested_language, t.segments[0].language), ("unverified", "hr", None))
        self.assertIn("imported, unverified", t.provenance.notes)
        self.assertEqual(Transcript.from_dict(json.loads(json.dumps(t.to_dict()))), t)

    def test_unicode_form_is_kept_and_reported(self):
        t = self.load("a.srt", "1\n00:00:01,000 --> 00:00:02,000\nc\u030covjek\u2028x\n")
        self.assertEqual(t.segments[0].text, "c\u030covjek\u2028x")
        self.assertIn("decomposed", t.provenance.notes)

    def test_encodings_other_than_utf8_are_refused(self):
        self.assertCode("IMPORT_ENCODING", self.load, "a.srt", SRT.encode("cp1250"))
        self.assertCode("IMPORT_ENCODING", self.load, "b.srt", SRT.encode("utf-16"))
        self.assertCode("IMPORT_ENCODING", self.load, "c.srt", SRT.encode("utf-16-le"))

    def test_bad_times_refuse_the_file_and_name_every_problem(self):
        bad = ("1\n00:00:05,000 --> 00:00:04,000\na\n\n2\n00:00:99,000 --> 00:01:00,000\nb\n\n"
               "3\n00:00:06,000 --> 00:09:00,000\nc\n\nno timing here\n")
        message = self.assertCode("IMPORT_MALFORMED", self.load, "a.srt", bad, duration_s=20)
        for part in ("line 1", "line 5", "line 9", "line 13"):
            self.assertIn(part, message)
        self.assertCode("IMPORT_MALFORMED", self.load, "b.srt",
                        "1\n00:00:05,000 --> 00:00:06,000\na\n\n2\n00:00:01,000 --> 00:00:02,000\nb\n")
        self.assertCode("IMPORT_EMPTY", self.load, "c.srt", "\n")
        self.assertCode("IMPORT_MALFORMED", self.load, "d.srt", "1\n" + "9" * 400 + ":00:05,000 --> 00:00:06,000\na\n")

    def test_missing_empty_line_between_cues_is_refused(self):
        srt = "1\n00:00:01,000 --> 00:00:02,000\nHello\n2\n{}\nWorld\n"
        for timing in ("00:00:03,000 --> 00:00:04,000", "00:00:03 --> 00:00:04", "00:00:03,000 -> 00:00:04,000"):
            with self.subTest(timing):
                self.assertIn("line 5", self.assertCode("IMPORT_MALFORMED", self.load, "a.srt", srt.format(timing)))
        for text in ("WEBVTT\n\n00:01.000 --> 00:02.000\nHello\n00:03.000 --> 00:04.000\nWorld\n",
                     "WEBVTT\n\nNOTE a comment\nmore of it\n00:03.000 --> 00:04.000\nWorld\n\n"
                     "00:05.000 --> 00:06.000\nx\n"):
            self.assertCode("IMPORT_MALFORMED", self.load, "a.vtt", text)
        ordinary = self.load("b.srt", "1\n00:00:01,000 --> 00:00:02,000\nOd 10:30 do 11:00 -> 5\n2\n")
        self.assertEqual(ordinary.segments[0].text, "Od 10:30 do 11:00 -> 5\n2")

    def test_text_on_the_timing_line_is_refused(self):
        message = self.assertCode("IMPORT_MALFORMED", self.load, "a.srt",
                                  "1\n00:00:01,000 --> 00:00:02,000 Hello there\nfriend\n")
        self.assertIn("Hello there", message)
        self.assertCode("IMPORT_MALFORMED", self.load, "a.vtt", "WEBVTT\n\n00:01.000 --> 00:02.000 Hello\nfriend\n")
        t = self.load("b.srt", "1\n00:00:01,000 --> 00:00:02,000  X1:10 X2:20 Y1:30 Y2:40\nfriend\n")
        self.assertEqual(t.segments[0].text, "friend")
        t = self.load("b.vtt", "WEBVTT\n\n00:01.000 --> 00:02.000 position:10%,line-left align:start line:0\nfriend\n")
        self.assertEqual(t.segments[0].text, "friend")

    def test_gap_in_the_cue_numbers_is_reported(self):
        self.assertNotIn("may be missing", self.load("a.srt", SRT).provenance.notes)
        self.assertIn("may be missing", self.load("a.srt", SRT.replace("\n\n2\n", "\n\n4\n")).provenance.notes)

    def test_unit_of_a_bare_list_needs_evidence(self):
        def rows(*times):
            return json.dumps([{"start": a, "end": b, "text": "Hello world"} for a, b in times])
        for content in (rows((1.5, 3.0), (61.2, 63.0)), rows((1, 3), (61, 63))):
            for kw in ({}, {"duration_s": 70}):
                t = self.load("a.json", content, **kw)
                self.assertGreater(t.segments[1].start_s, 60)
                self.assertIn("read as seconds", t.provenance.notes)
        t = self.load("a.json", rows((1500, 3000), (61200, 63000)), duration_s=70)
        self.assertEqual(t.segments[1].start_s, 61.2)
        self.assertIn("read as milliseconds", t.provenance.notes)
        for content, kw in ((rows((61, 63), (80, 82)), {"duration_s": 70}),      # neither the text nor the length fits
                            (rows((1500.5, 3000.5)), {}),                        # fractions, but far too slow for seconds
                            (rows((5, 5)), {})):
            self.assertCode("IMPORT_AMBIGUOUS_UNIT", self.load, "a.json", content, **kw)

    def test_character_references(self):
        body = "I don&#39;t &quot;know&quot; &#x10D;a&scaron; &amp;lt; &nope; &#0; R&D"
        t = self.load("a.vtt", f"WEBVTT\n\n00:01.000 --> 00:02.000\n{body}\n")
        self.assertEqual(t.segments[0].text, "I don't \"know\" čaš &lt; &nope; &#0; R&D")
        self.assertIn("&nope; is not a known character", t.provenance.notes)
        self.assertEqual(self.load("a.srt", "1\n00:00:01,000 --> 00:00:02,000\nR&amp;D\n").segments[0].text, "R&amp;D")

    def test_broken_characters_and_foreign_words(self):
        self.assertCode("IMPORT_MALFORMED", self.load, "a.json", '{"segments":[{"start":0,"end":1,"text":"x\\ud800"}]}')
        t = self.load("a.json", json.dumps({"segments": [{"start": 0, "end": 1, "text": "Hello", "words": [
            {"word": "Bye", "start": 0, "end": 1}]}]}))
        self.assertIsNone(t.segments[0].words)

    def test_overlap_zero_length_and_empty_cues_are_reported(self):
        t = self.load("a.srt", "1\n00:00:01,000 --> 00:00:03,000\na\n\n2\n00:00:02,000 --> 00:00:02,000\nb\n\n"
                               "3\n00:00:04,000 --> 00:00:05,000\n\n")
        self.assertEqual(len(t.segments), 2)
        for word in ("overlaps", "no duration", "empty cue"):
            self.assertIn(word, t.provenance.notes)

    def test_vtt(self):
        t = self.load("a.vtt", "WEBVTT - title\nKind: captions\n\nNOTE\nnot speech\n\nSTYLE\n::cue { color: red }\n\nintro\n"
                               "00:01.000 --> 00:02.000 align:start\n<v Ana>Rock &amp; roll <i>a &lt; b</i>\n\n"
                               "01:00:03.000 --> 01:00:04.000\ndva\n")
        self.assertEqual([s.text for s in t.segments], ["Rock & roll a < b", "dva"])
        self.assertEqual(t.segments[1].start_s, 3603.0)
        self.assertIn("markup removed (speaker: Ana)", t.provenance.notes)
        self.assertCode("IMPORT_MALFORMED", self.load, "b.vtt", "00:01.000 --> 00:02.000\nx\n")
        self.assertCode("IMPORT_UNSUPPORTED", self.load, "c.vtt",
                        "WEBVTT\nX-TIMESTAMP-MAP=LOCAL:00:00:00.000,MPEGTS:900000\n\n00:01.000 --> 00:02.000\nx\n")
        self.assertCode("IMPORT_MALFORMED", self.load, "d.vtt", "WEBVTT\n00:01.000 --> 00:02.000\nx\n")

    def test_json_shapes(self):
        cpp = {"result": {"language": "hr"}, "transcription": [{"offsets": {"from": 1000, "to": 2000}, "text": " Kaj"}]}
        openai = {"language": "hr", "segments": [
            {"start": 1.0, "end": 2.0, "text": " Kaj", "words": [{"word": " Kaj", "start": 1.0, "end": 2.0,
                                                                  "probability": 0.5}]},
            {"start": 2.0, "end": 3.0, "text": " je", "words": [{"word": " je", "start": 9.0, "end": 9.5}]}]}
        lines = '{"start":1000,"end":2000,"text":" Kaj"}\n{"start":2000,"end":2500,"text":"je"}\n'
        for name, content in (("a.json", json.dumps(cpp)), ("b.json", json.dumps(openai)), ("c.json", lines)):
            t = self.load(name, content, duration_s=5)
            self.assertEqual((t.segments[0].start_s, t.segments[0].end_s, t.segments[0].text), (1.0, 2.0, " Kaj"))
        t = import_transcript(self.dir / "b.json", "vid1")
        self.assertEqual((t.word_timestamps, t.segments[0].language), ("engine", "hr"))
        self.assertIsNone(t.segments[1].words)
        self.assertIn("word times were dropped", t.provenance.notes)

    def test_hostile_json(self):
        for content in ("{", "[]", "[" * 100000, '{"segments": 5}', '{"segments":[{"start":true,"end":1,"text":"a"}]}',
                        '{"segments":[{"start":0,"end":1e999,"text":"a"}]}', '{"segments":[{"start":0,"end":NaN,"text":"a"}]}',
                        '{"segments":[{"start":-1,"end":1,"text":"a"}]}', '{"segments":[7]}', '[1,2]', '"x"',
                        '{"segments":[{"start":0,"end":1' + "0" * 400 + ',"text":"a"}]}',
                        '{"transcription":[{"offsets":[1],"text":"a"}]}'):
            with self.subTest(content[:50]), self.assertRaises(EngineError):
                self.load("a.json", content)

    def test_bad_arguments(self):
        self.assertCode("IMPORT_UNSUPPORTED", self.load, "a.txt", "x")
        self.assertCode("IMPORT_UNREADABLE", import_transcript, self.dir / "none.srt", "v")
        self.assertCode("BAD_SETTING", self.load, "a.srt", SRT, language="croatian!")
        self.assertCode("BAD_SETTING", self.load, "a.srt", SRT, duration_s=float("nan"))

    def test_export_round_trip(self):
        t = self.load("a.srt", SRT.replace("Bu, bu.", "a < b & c --> <i>d</i>"))
        for name in ("out.srt", "out.vtt"):
            back = import_transcript(export_transcript(t, self.dir / name), "vid1")
            self.assertEqual([(s.start_s, s.end_s, s.text) for s in back.segments],
                             [(s.start_s, s.end_s, s.text) for s in t.segments])
        self.assertIn("unverified", to_vtt(t))
        self.assertTrue(to_srt(t).startswith("1\n00:00:01,000 --> 00:00:02,500\n"))
        self.assertCode("EXPORT_EXISTS", export_transcript, t, self.dir / "out.srt")
        self.assertCode("EXPORT_UNSUPPORTED", export_transcript, t, self.dir / "out.txt")


class TestEvaluate(TempCase):
    def test_counts(self):
        ref = [Seg(1, 3, "Um, što je to? Ja ja idem."), Seg(10, 12, "Čista riječ, dvije ptice")]
        hyp = [Seg(1.2, 3, "sto je to ja idem"), Seg(5, 7, "Thanks for watching!"), Seg(10.5, 12.5, "Čista riječ tri ptice")]
        r = evaluate(ref, hyp, audio_s=20, runtime_s=5, peak_memory_bytes=2**20)
        self.assertEqual(r.reference_words, 11)
        self.assertEqual(r.substituted, (("što", "sto"), ("dvije", "tri")))
        self.assertEqual(sorted(r.dropped), ["ja", "um"])
        self.assertEqual(r.added, ("thanks", "for", "watching"))
        self.assertEqual(r.word_error_rate, round(7 / 11, 4))
        self.assertEqual((r.fillers_lost, r.repetitions_lost), (("um",), ("ja ja",)))
        self.assertEqual((r.diacritic_words_spoken, r.diacritics_lost), (3, (("što", "sto"),)))
        self.assertEqual([d["text"] for d in r.invented_in_silence], ["Thanks for watching!"])
        self.assertEqual(r.reference_silence_s, 1 + 7 + 8)
        self.assertEqual((r.start_drift.count, r.start_drift.median_s), (1, 0.5))
        self.assertEqual((r.end_drift.count, r.end_drift.median_s), (2, 0.25))
        self.assertEqual((r.real_time_factor, r.peak_memory_mb), (0.25, 1.0))
        json.dumps(r.to_dict())
        self.assertIn("što -> sto", format_table([r, r]))

    def test_perfect_and_empty(self):
        ref = [Seg(0, 1, "Đak ide."), Seg(1, 2, "“Dobro”, reče.")]
        self.assertEqual(evaluate(ref, ref).word_error_rate, 0)
        self.assertEqual(evaluate(ref, []).word_error_rate, 1.0)
        self.assertEqual(evaluate(ref, [Seg(0, 1, "dak ide"), Seg(1, 2, "dobro reče")]).diacritics_lost, (("đak", "dak"),))
        self.assertCode("EMPTY_REFERENCE", evaluate, [], ref)
        long = [Seg(0, 1, "a " * 7000)]
        self.assertCode("SAMPLE_TOO_LONG", evaluate, long, long)

    def test_word_error_rate_equals_the_edit_distance(self):
        def distance(a, b):
            row = list(range(len(b) + 1))
            for i, x in enumerate(a, 1):
                diag, row[0] = row[0], i
                for j, y in enumerate(b, 1):
                    diag, row[j] = row[j], min(diag + (x != y), row[j] + 1, row[j - 1] + 1)
            return row[-1]
        rng = random.Random(1)
        for _ in range(60):
            a = [rng.choice("abc") for _ in range(rng.randint(1, 12))]
            b = [rng.choice("abc") for _ in range(rng.randint(0, 12))]
            r = evaluate([Seg(0, 1, " ".join(a))], [Seg(0, 1, " ".join(b))])
            self.assertEqual(len(r.substituted) + len(r.dropped) + len(r.added), distance(a, b))
            self.assertEqual(r.hypothesis_words, len(b))

    def test_growing_drift_is_visible(self):
        ref = [Seg(10 * i, 10 * i + 2, f"word{i} x{i}") for i in range(30)]
        hyp = [Seg(s.start_s * 1.01, s.end_s * 1.01, s.text) for s in ref]
        r = evaluate(ref, hyp)
        self.assertGreater(r.drift_last_third.median_s, r.drift_first_third.median_s + 1)


class TestCommandLine(TempCase):
    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([str(a) for a in argv])
        return code, out.getvalue(), err.getvalue()

    def test_import_then_evaluate(self):
        source = self.file("ref.srt", SRT)
        code, _, err = self.cli("import", source, "--out", self.dir / "o", "--language", "hr", "--duration", 10)
        self.assertEqual(code, 0, err)
        saved = next((self.dir / "o").glob("*.transcript.json"))
        self.assertEqual(load_transcript(saved).media_id, "ref")
        Path(str(saved).replace(".transcript.json", ".run.json")).write_text(
            json.dumps({"audio_s": 10, "runtime_s": 5, "peak_memory_bytes": 2**20}), encoding="utf-8")
        report = self.dir / "r.json"
        code, out, err = self.cli("evaluate", "--reference", source, "--hypothesis", f"same={saved}", "--json", report)
        self.assertEqual(code, 0, err)
        self.assertIn("0.500", out)
        self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["results"][0]["word_error_rate"], 0)
        self.assertEqual(self.cli("import", source, "--out", self.dir / "o", "--language", "hr", "--duration", 10)[0], 1)

    def test_text_that_cannot_be_exported_leaves_no_files(self):
        out = self.dir / "o"
        for text in ("a\n\nb", "00:00:01,000 --> 00:00:02,000"):
            source = self.file("a.json", json.dumps({"segments": [{"start": 0, "end": 1, "text": text}]}))
            code, _, err = self.cli("import", source, "--out", out)
            self.assertEqual(code, 1)
            self.assertIn("EXPORT_TEXT", err)
            self.assertFalse(out.exists() and list(out.iterdir()))

    def test_errors_are_coded_not_tracebacks(self):
        wav = write_wav(self.dir / "a.wav", [(1, 1)])
        self.assertIn("MODEL_MISSING", self.cli("transcribe", wav, "--model", self.dir / "no.bin", "--out", self.dir)[2])
        for content in ('{"schema": "media_analysis.transcript/1"}', "[]"):
            broken = self.file("x.transcript.json", content)
            self.assertIn("BAD_TRANSCRIPT_FILE", self.cli("evaluate", "--reference", broken, "--hypothesis", "a=b.srt")[2])
        self.file("y.run.json", '{"audio_s": "long"}')
        self.assertIn("BAD_RUN_FILE", self.cli("evaluate", "--reference", self.file("r.srt", SRT), "--hypothesis",
                                               f"a={self.dir / 'y.transcript.json'}")[2])
        self.assertIn("BAD_SETTING", self.cli("evaluate", "--reference", self.file("r.srt", SRT), "--hypothesis", "b")[2])


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
class TestInstalledFfmpeg(TempCase):
    """What can be checked without a model: the real build is recognised and a broken model fails with its reason."""

    def test_real_build(self):
        folder = self.dir / "it's [a], b;c"
        folder.mkdir()
        model = write_model(folder / "ggml x.bin", body=bytes(400))                    # right header, no weights
        wav = write_wav(self.dir / "a.wav", [(1, 1)])
        p = FfmpegWhisperProvider(model, "en")
        if "FILTER_MISSING" in (p.capabilities().reason or ""):
            self.skipTest("this ffmpeg has no whisper filter")
        self.assertTrue(p.capabilities().available, p.capabilities().reason)
        message = self.assertCode("MODEL_LOAD_FAILED", transcribe_wav, p, wav, "v")
        self.assertNotIn("failed to open", message)                   # the escaped path did reach whisper.cpp

    @unittest.skipUnless(shutil.which("ffprobe"), "ffprobe is not installed")
    def test_through_the_project_pipeline(self):
        from creator_state import ingest
        from creator_state.project import Project
        from media_analysis import pipeline
        folder = self.dir / "Incoming" / "trip"
        folder.mkdir(parents=True)
        write_wav(folder / "talk.wav", [(2, 1), (0.5, 0), (2, 1)])
        ingest.ingest(self.dir, "trip", project_slug="trip")
        project = Project(self.dir / "Projects" / "trip")
        media_id = ingest.load_manifest(project)["items"][0]["id"]
        pipeline.begin(project)
        provider = FfmpegWhisperProvider(write_model(self.dir / "m.bin"), "hr", ffmpeg="ffmpeg", runner=FakeFfmpeg())
        result = pipeline.transcribe(project, media_id, provider)
        saved = load_transcript(result["path"])
        self.assertEqual(saved, result["transcript"])
        self.assertEqual(saved.segments[0].text, "text from 0")
        self.assertIsNotNone(saved.audio_copy_id)
        self.assertRegex(saved.provenance.version, r"m\.bin\+sha256-[0-9a-f]{64}")


STAND_IN = """
import json, sys, time, wave
P = "creatorstudio-transcription/1"
here = json.load(open(sys.argv[1], encoding="utf-8"))
def answer(d, code=0):
    sys.stdout.buffer.write(json.dumps({"protocol": P, **d}, ensure_ascii=False).encode("utf-8")); sys.exit(code)
print("loading", file=sys.stderr)
if sys.argv[2] == "capabilities":
    answer(here["capabilities"])
ask = json.load(open(sys.argv[4], encoding="utf-8"))
wave.open(ask["audio_path"]).close()
time.sleep(here.get("sleep", 0))
if "raw" in here:
    sys.stdout.write(here["raw"]); sys.exit(here.get("code", 0))
json.dump(ask, open(sys.argv[1] + ".asked", "w", encoding="utf-8"))
answer(here["answer"], here.get("code", 0))
"""
CAPS = {"version": "1.0+m1", "available": True, "synthetic": True, "languages": ["hr", "en"], "varieties": ["kajkavian"],
        "word_timestamps": True, "speaker_labels": True}
ROW = {"start_s": 0.5, "end_s": 1.5, "text": "Kaj je to, šećer?", "language": "hr", "variety": "kajkavian", "confidence": 0.9,
       "speaker_id": "S1", "words": [{"text": "Kaj", "start_s": 0.5, "end_s": 0.7, "confidence": 0.8}, {"text": "je", "start_s": 0.7, "end_s": 0.8},
                                     {"text": "to,", "start_s": 0.8, "end_s": 1.0}, {"text": "šećer?", "start_s": 1.0, "end_s": 1.5}],
       "language_spans": [{"start_char": 0, "end_char": 17, "language": "hr"}]}


class TestExternalEngine(TempCase):
    """A real child process that answers from a script: it proves the connection, not recognition."""

    def engine(self, caps=None, segments=(ROW,), *, options=None, name="stand-in", **behaviour):
        script = self.file("engine.py", STAND_IN)
        data = self.file(f"{name}.json", json.dumps({"capabilities": {**CAPS, **(caps or {})},
                                                     "answer": {"version": "1.0+m1", "segments": list(segments)}, **behaviour}))
        f = self.file(f"{name}.engine.json", json.dumps({
            "protocol": "creatorstudio-transcription/1", "name": name, "command": [sys.executable, "-I", str(script), str(data)],
            "options": options or {}, "timeout_s": behaviour.get("timeout", 30)}))
        self.asked = Path(str(data) + ".asked")
        return ExternalProvider(load_engine_file(f))

    def wav(self):
        return write_wav(self.dir / "šum.wav", [(2, True)])

    def test_everything_the_engine_reports_reaches_the_transcript(self):
        p = self.engine(options={"beam": 5})
        self.assertIsInstance(p, TranscriptionProvider)
        t = transcribe_wav(p, self.wav(), "m1", language="hr")
        s = t.segments[0]
        self.assertEqual((s.text, s.variety, s.speaker_id, s.confidence, len(s.words), s.words[3].text), ("Kaj je to, šećer?", "kajkavian", "S1", 0.9, 4, "šećer?"))
        self.assertEqual((t.provenance.engine, t.provenance.version, t.provenance.kind, t.verification, t.word_timestamps),
                         ("stand-in", "1.0+m1+beam-5", "synthetic_fixture", "unverified", "engine"))
        self.assertEqual(t.provenance.settings["option_beam"], 5)
        asked = json.loads(self.asked.read_text(encoding="utf-8"))
        self.assertEqual((asked["language"], asked["options"], asked["duration_s"]), ("hr", {"beam": 5}, 2.0))
        self.assertEqual(load_transcript(save_transcript(self.dir / "out", t)), t)
        self.assertGreater(p.last_run["runtime_s"], 0)

    def test_answers_that_do_not_hold_are_refused(self):
        def row(**change):
            return [{**ROW, **change}]
        word = {"text": "Kaj je to, šećer?", "start_s": 0.5, "end_s": 1.5}
        cases = [row(end_s=9.0), row(start_s=1.5), row(start_s=-1), row(text=" "), row(text=None), row(confidence=1.4), row(confidence="high"),
                 row(speaker="S1"), row(words=[{**word, "text": "Što je to?"}]), row(words=[{**word, "end_s": 1.9}]), row(words=[{"text": "Kaj"}]),
                 row(words=5), row(words=[{**ROW["words"][0], "confidance": 1}, *ROW["words"][1:]]), row(words=[{**word, "text": "Kaj je to,šećer?"}]), row(speaker_id=""), row(language_spans=[{"start_char": 3, "end_char": 1, "language": "hr"}]), ["text"],
                 [{**ROW, "start_s": 1.0, "words": None}, {**ROW, "words": None}]]
        wav = self.wav()

        def refused(segments):
            p = ExternalProvider(engine, runner=lambda argv, t: RunResult(0, json.dumps(
                {"protocol": "creatorstudio-transcription/1", **(CAPS if "capabilities" in argv else {"version": "1.0+m1", "segments": segments})}).encode(), b""))
            return self.assertCode("ENGINE_ANSWER_INVALID", transcribe_wav, p, wav, "m1")
        engine = self.engine().engine
        for segments in cases:
            with self.subTest(segments=str(segments)[:90]):
                refused(segments)
        self.assertCode("EMPTY_OUTPUT", transcribe_wav, self.engine(segments=[]), wav, "m1")

    def test_a_stand_in_cannot_pass_as_a_real_engine(self):
        for caps in ({"synthetic": "true"}, {"synthetic": 1}, {"syntetic": True}):
            with self.subTest(caps=caps):
                self.assertIn("ENGINE_ANSWER_INVALID", self.engine(caps).capabilities().reason)

    def test_no_path_or_login_reaches_a_transcript(self):
        for value in ("C:/Users/somebody/hr.bin", "C:\\models\\hr.bin", "\\\\server\\x", "/home/somebody/hr.bin", "~/hr.bin", "model:C:/x/hr.bin", "https://u:pw" + "@host",
                      "Bearer " + "abc123"):
            with self.subTest(value=value):
                self.assertCode("ENGINE_FILE_INVALID", self.engine, options={"model": value})
                self.assertIn("ENGINE_ANSWER_INVALID", self.engine({"version": "1+" + value}).capabilities().reason)
        for name in ("auth", "passwd", "user_name", "api_key"):
            self.assertCode("ENGINE_FILE_INVALID", self.engine, options={name: "x"})
        self.engine({"version": "2.1/hr"}, options={"model": "large/v3", "ratio": "1:2", "url": "https://localhost:8000/x", "name": "hf-whisper-large-v3"})
        p = self.engine(answer={"version": "1.0+m1", "segments": [ROW, {**ROW, "words": None}], "warnings": [
            {"code": "X", "message": "see C:/Users/somebody/log.txt", "start_s": 1, "more": "y"}]})
        transcribe_wav(p, self.wav(), "m1")
        self.assertEqual([w["code"] for w in p.last_run["warnings"]], ["X", "REPEATED_SEGMENT"])
        self.assertNotIn("somebody", json.dumps(p.last_run))

    def test_a_helper_of_the_engine_does_not_outlive_the_timeout(self):
        sleeper = "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(18)'])"
        # the second one leaves the tree: its own parent has ended before the timeout, and it keeps the output pipe open
        for text in (sleeper + "\ntime.sleep(18)",
                     f"subprocess.run([sys.executable, '-c', {'import subprocess, sys; ' + sleeper!r}])\ntime.sleep(18)"):
            with self.subTest(text=text[:20]):
                script = self.file("parent.py", "import subprocess, sys, time\n" + text)
                started = time.monotonic()
                self.assertCode("ENGINE_TIMEOUT", default_runner, [sys.executable, "-I", str(script)], 2)
                self.assertLess(time.monotonic() - started, 12)

    def test_a_little_past_the_end_is_cut(self):
        t = transcribe_wav(self.engine(segments=[{**ROW, "end_s": 2.2, "words": None}]), self.wav(), "m1")
        self.assertEqual(t.segments[0].end_s, 2.0)

    def test_failures_keep_their_reason(self):
        wav = self.wav()
        error = {"protocol": "creatorstudio-transcription/1", "error": {"code": "OUT_OF_MEMORY", "message": "needs 6 GB"}}
        for code, kw in (("OUT_OF_MEMORY", dict(raw=json.dumps(error), code=3)), ("ENGINE_FAILED", dict(raw="Traceback", code=1)),
                         ("ENGINE_FAILED", dict(code=4)), ("ENGINE_ANSWER_INVALID", dict(raw="done")), ("ENGINE_ANSWER_INVALID", dict(raw="NaN")),
                         ("ENGINE_PROTOCOL_MISMATCH", dict(raw="{}")), ("ENGINE_TIMEOUT", dict(sleep=20, timeout=1)),
                         ("ENGINE_VERSION_CHANGED", dict(answer={"version": "2", "segments": [ROW]}))):
            with self.subTest(code=code, kw=str(kw)[:50]):
                self.assertCode(code, transcribe_wav, self.engine(**kw), wav, "m1")

    def test_an_engine_that_cannot_run_says_why(self):
        self.assertIn("model not installed", self.engine({"available": False, "reason": "model not installed", "version": None}).capabilities().reason)
        self.assertIn("ENGINE_ANSWER_INVALID", self.engine({"version": ""}).capabilities().reason)
        gone = self.file("gone.json", json.dumps({"protocol": "creatorstudio-transcription/1", "name": "gone", "command": [str(self.dir / "no.exe")]}))
        p = ExternalProvider(load_engine_file(gone))
        self.assertIn("ENGINE_NOT_STARTED", p.capabilities().reason)
        self.assertEqual(p.version, "unavailable-ENGINE_NOT_STARTED")
        with self.assertRaises(CapabilityError):
            run_transcription(p, TranscriptionRequest(MediaRef("m1", "x", duration_s=1.0), "x"))

    def test_undeclared_abilities_are_refused(self):
        with self.assertRaises(MediaAnalysisError):
            transcribe_wav(self.engine({"word_timestamps": False}), self.wav(), "m1")

    def test_the_fallback_is_named(self):
        jarvis, other = self.engine({"available": False, "reason": "not built yet"}, name="jarvis"), self.engine({"languages": ["en"]}, name="other")
        third = self.engine(name="third")
        chosen, passed = choose([jarvis, other, third], "hr-HR")
        self.assertIs(chosen, third)
        self.assertEqual([x.split(":")[0] for x in passed], ["jarvis", "other"])
        self.assertIn("not built yet", passed[0])
        self.assertIn("jarvis", self.assertCode("NO_ENGINE", choose, [jarvis], "hr"))
        self.assertEqual([r["available"] for r in discover([jarvis, third])], [False, True])

    def test_engine_file_rules(self):
        good = {"protocol": "creatorstudio-transcription/1", "name": "a", "command": ["x"]}
        for change in ({"protocol": "other"}, {"name": "a b"}, {"command": "x"}, {"command": []}, {"options": {"api_key": "x"}}, {"options": {"a": [1]}},
                       {"timeout_s": 0}, {"timeout_s": True}, {"extra": 1}):
            with self.subTest(change=change):
                self.assertCode("ENGINE_FILE_INVALID", load_engine_file, self.file("e.json", json.dumps({**good, **change})))
        self.assertCode("ENGINE_FILE_INVALID", load_engine_file, self.file("e.json", "{"))
        self.assertCode("ENGINE_FILE_MISSING", load_engine_file, self.dir / "none.json")

    def test_command_line(self):
        self.engine()
        engine, wav, out = str(self.dir / "stand-in.engine.json"), str(self.wav()), io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["engines", engine]), 0)
            self.assertEqual(main(["transcribe", wav, "--engine", engine, "--media-id", "m1", "--language", "hr", "--out", str(self.dir / "o")]), 0)
        self.assertIn("word times, speakers", out.getvalue())
        self.assertEqual(len(list((self.dir / "o").glob("*.srt"))), 1)


if __name__ == "__main__":
    unittest.main()
