"""Offline tests for costs (T-CST-001). All prices and amounts are invented."""
import contextlib
import io
import json
import sys
import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from costs import CostError, Ledger, PriceList, Recorder, claude_entries, ledger_file, load_prices, render, stage_entries, summarize
from costs.__main__ import main
from creator_state import util
from creator_state.project import Project

TODAY = date(2026, 12, 25)
T = "2026-12-25T10:00:00Z"
ORIGIN = {"source": "https://example.com/prices", "date": "2026-12-01"}
FAST = {"provider": "acme", "model": "fast", "currency": "EUR", "input_per_million": 10, "output_per_million": 100, **ORIGIN}
FAKE_KEY = "s" + "k-" + "abcdefgh12345678"


def prices(*rows, **more):
    return PriceList.from_dict({"schema": 1, "prices": list(rows), **more}, TODAY)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "my-video"
        self.dir.mkdir()
        self.ledger = Ledger(ledger_file(self.dir))

    def add(self, **kw):
        return self.ledger.add(**{"job": "my-video", "stage": "research", "kind": "api_call", "provider": "acme", "model": "fast", "time": T, **kw})

    def total(self, p=None):
        return summarize(self.ledger.read()[0], p)["total"]


class LedgerTests(Base):
    def test_round_trip_keeps_unknown_as_null(self):
        e = self.add(input_tokens=5)
        rows, problems = self.ledger.read()
        self.assertEqual((rows, problems), ([e], []))
        self.assertIsNone(rows[0]["output_tokens"])
        self.assertIsNone(rows[0]["charged"])

    def test_cut_off_last_line_is_reported_and_does_not_harm_the_next_entry(self):
        self.add(input_tokens=1)
        whole = self.ledger.path.read_bytes()
        self.ledger.path.write_bytes(whole + whole[:-20])
        rows, problems = self.ledger.read()
        self.assertEqual(len(rows), 1)
        self.assertIn("line 2 is cut off", problems[0])
        self.add(input_tokens=2)
        rows, problems = self.ledger.read()
        self.assertEqual([r["input_tokens"] for r in rows], [1, 2])
        self.assertEqual(len(problems), 1)
        self.assertIn("line 2", render(summarize(rows, None, problems)))

    def test_damaged_and_repeated_lines_are_named(self):
        self.add()
        line = self.ledger.path.read_bytes()
        self.ledger.path.write_bytes(b"\xff\xfe\n" + line + line + b'{"kind": "gift"}\n[1]\n' + line.replace(b'"calls": 1', b'"calls": NaN'))
        rows, problems = self.ledger.read()
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(problems), 5)

    def test_bad_values_are_refused(self):
        for bad in ({"kind": "gift"}, {"input_tokens": -1}, {"input_tokens": True}, {"input_tokens": 1.5}, {"charged": 1.0}, {"currency": "EUR"},
                    {"charged": float("nan"), "currency": "EUR"}, {"charged": 1, "currency": "euro"}, {"duration_s": float("inf")}, {"duration_s": 10**400},
                    {"time": "2026-12-25T10:00:00"}, {"time": "yesterday"}, {"time": "9999-12-31T00:00:00Z"}, {"calls": 0}, {"attempt": 0}, {"outcome": "great"}, {"prompt": "x"}, {"job": None}):
            with self.subTest(bad), self.assertRaises(CostError):
                self.add(**bad)
        self.assertFalse(self.ledger.path.exists())

    def test_secrets_and_long_text_are_refused_without_repeating_them(self):
        for bad in ({"note": FAKE_KEY}, {"provider": FAKE_KEY}, {"note": "pass" + "word=hunter22"}, {"model": "a1" * 20}, {"id": FAKE_KEY}, {"note": "w " * 150}, {"note": "one\ntwo"}):
            with self.subTest(list(bad)), self.assertRaises(CostError) as c:
                self.add(**bad)
            self.assertNotIn(list(bad.values())[0], str(c.exception))
        with self.assertRaises(CostError) as c:
            self.add(**{FAKE_KEY: 1})
        self.assertNotIn(FAKE_KEY, str(c.exception))

    def test_known_shapes_of_keys_without_a_digit_are_refused(self):
        for key in ("hf" + "_" + "abCdEfGhIjKlMnOpQrStUv", "AK" + "IA" + "ABCDEFGHIJKLMNOP", "aB" * 20):
            with self.assertRaises(CostError):
                self.add(note=f"used {key} here")
        self.assertFalse(self.ledger.path.exists())

    def test_ordinary_names_are_accepted(self):
        for model in ("claude-haiku-4-5-20251001", "anthropic.claude-sonnet-4-5-20250929-v1:0", "ggml-large-v3-turbo-q5_0"):
            self.add(model=model)
        self.assertEqual(len(self.ledger.read()[0]), 3)

    def test_parallel_writers_lose_nothing(self):
        errors = []

        def work():
            try:
                for _ in range(8):
                    self.add()
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
        ts = [threading.Thread(target=work) for _ in range(5)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        rows, problems = self.ledger.read()
        self.assertEqual((errors, len(rows), problems), ([], 40, []))


class PriceTests(Base):
    def test_estimate_of_a_call(self):
        self.add(input_tokens=1_000_000, output_tokens=20_000)
        t = self.total(prices(FAST))
        self.assertEqual(t["estimated"], {"EUR": 12.0})
        self.assertEqual(t["unknown"], [])
        self.assertEqual(t["charged"], {})

    def test_missing_price_is_unknown_not_zero(self):
        self.add(model="other", input_tokens=5, output_tokens=5)
        t = self.total(prices(FAST))
        self.assertEqual(t["estimated"], {})
        self.assertEqual(t["unknown"], [{"what": "acme/other", "why": "no price in the list", "entries": 1}])
        self.assertIn("estimate unknown", render(summarize(self.ledger.read()[0], prices(FAST))))

    def test_a_part_that_is_unknown_is_named_and_the_known_part_counts(self):
        self.add(input_tokens=1_000_000)
        self.add(input_tokens=0, output_tokens=0, cached_tokens=7)
        t = self.total(prices(FAST))
        self.assertEqual(t["estimated"], {"EUR": 10.0})
        self.assertEqual({u["why"] for u in t["unknown"]}, {"output tokens not reported", "no price for cached tokens"})
        self.assertIn("at least 10.00 EUR", render(summarize(self.ledger.read()[0], prices(FAST))))

    def test_charge_and_estimate_and_currencies_stay_apart(self):
        self.add(input_tokens=1_000_000, output_tokens=0, charged=0.1, currency="USD")
        self.add(input_tokens=0, output_tokens=0, charged=0.2, currency="USD")
        self.add(kind="storage", provider="disk", model=None, charged=3, currency="EUR")
        t = self.total(prices(FAST))
        self.assertEqual((t["estimated"], t["charged"]), ({"EUR": 10.0}, {"EUR": 3.0, "USD": 0.3}))

    def test_price_per_call(self):
        self.add(kind="service_call", model=None, calls=3)
        self.assertEqual(self.total(prices({"provider": "ACME", "model": None, "currency": "EUR", "per_call": 0.1, **ORIGIN}))["estimated"], {"EUR": 0.3})

    def test_old_price_is_flagged(self):
        self.assertEqual(prices(FAST).old, ())
        old = prices({**FAST, "date": "2026-01-01"})
        self.assertIn("358 days", old.old[0])
        self.assertIn("358 days", render(summarize([self.add()], old)))

    def test_bad_price_lists_are_refused(self):
        for bad in ([], {}, {"schema": 2, "prices": []}, {"schema": 1, "prices": {}}, {"schema": 1, "price": []}):
            with self.subTest(bad), self.assertRaises(CostError):
                PriceList.from_dict(bad, TODAY)
        for change in ({"source": None}, {"date": "1.12.2026"}, {"date": "2027-12-01"}, {"currency": "€"}, {"input_per_million": -1}, {"input_per_million": "10"},
                       {"input_per_1k": 1}, {"provider": ""}, {"input_per_million": None, "output_per_million": None}):
            with self.subTest(change), self.assertRaises(CostError):
                prices({**FAST, **change})
        with self.assertRaises(CostError):
            prices(FAST, {**FAST, "provider": "Acme"})
        for local in ({"watts": 100}, {}, {"rate": 1}):
            with self.subTest(local), self.assertRaises(CostError):
                prices(local_compute={"currency": "EUR", **ORIGIN, **local})

    def test_example_in_the_readme_loads(self):
        text = (Path(__file__).parents[1] / "costs/README.md").read_text(encoding="utf-8")
        PriceList.from_dict(json.loads(text.split("```json\n")[1].split("```")[0]), TODAY)


class SummaryTests(Base):
    LOCAL = {"rate_per_hour": 2, "watts": 500, "price_per_kwh": 4, "currency": "EUR", **ORIGIN}      # 4 EUR per hour

    def test_local_compute_only_with_a_rate(self):
        self.add(kind="local_compute", provider=None, model=None, duration_s=1800)
        t = self.total()
        self.assertEqual((t["estimated"], t["estimated_local"], t["unknown"][0]["what"]), ({}, {}, "local compute"))
        t = self.total(prices(local_compute=self.LOCAL))
        self.assertEqual((t["estimated"], t["estimated_local"], t["unknown"]), ({"EUR": 2.0}, {"EUR": 2.0}, []))

    def test_time_that_overlaps_counts_once(self):
        self.add(kind="local_compute", duration_s=3600)
        self.add(kind="local_compute", time="2026-12-25T10:10:00Z", duration_s=60)
        self.add(time="2026-12-25T10:59:00+00:00", duration_s=120)
        self.add()
        t = self.total(prices(local_compute=self.LOCAL))
        self.assertEqual((t["wall_s"], t["local_s"], t["without_duration"], t["estimated_local"]), (3660.0, 3600.0, 1, {"EUR": 4.0}))

    def test_retries_fallbacks_and_failures(self):
        a = self.add(outcome="failed")
        self.add(attempt=2, retry_of=a["id"])
        self.add(provider="other", model="slow", fallback_from="acme/fast")
        self.add(calls=2)
        self.add(kind="local_compute", attempt=3)
        t = self.total()
        self.assertEqual((t["calls"], t["retries"], t["retry_share"], t["fallbacks"], t["failed"], t["local_reruns"]), (5, 1, 0.2, 1, 1, 1))

    def test_groups_and_several_jobs(self):
        self.add(input_tokens=1)
        self.add(job="second", stage=None, provider="other", model="slow", input_tokens=2)
        s = summarize(self.ledger.read()[0])
        self.assertEqual({k: g["tokens"]["input_tokens"]["known"] for k, g in s["by_job"].items()}, {"my-video": 1, "second": 2})
        self.assertEqual((set(s["by_stage"]), set(s["by_provider"]), set(s["by_model"])),
                         ({"research", "(not named)"}, {"acme", "other"}, {"acme/fast", "other/slow"}))
        self.assertEqual(s["total"]["tokens"]["output_tokens"], {"known": None, "unknown_in": 2})

    def test_nothing_recorded_is_not_free(self):
        self.assertIn("not mean it was free", render(summarize([])))


class RecorderTests(Base):
    def test_measure_writes_what_the_body_reports(self):
        r = Recorder(self.dir, "my-video")
        with r.measure("research", kind="api_call", provider="acme", model="fast") as m:
            m.set(input_tokens=3, output_tokens=4)
        (e,), _ = self.ledger.read()
        self.assertEqual((e["id"], e["input_tokens"], e["outcome"], e["stage"]), (m.id, 3, "ok", "research"))
        self.assertIsNotNone(e["duration_s"])

    def test_a_failing_body_is_recorded_and_its_error_passes_on(self):
        r = Recorder(self.dir, "my-video")
        for error, outcome in ((RuntimeError, "failed"), (KeyboardInterrupt, "interrupted")):
            with self.assertRaises(error), r.measure("research", kind="api_call", provider="acme"):
                raise error("secret words")
            self.assertEqual(self.ledger.read()[0][-1]["outcome"], outcome)
        self.assertNotIn(b"secret words", self.ledger.path.read_bytes())

    def test_a_body_that_breaks_after_saying_ok_is_not_ok(self):
        with self.assertRaises(ZeroDivisionError), Recorder(self.dir, "my-video").measure("research", kind="api_call") as m:
            m.set(outcome="ok", input_tokens=7)
            1 / 0
        e = self.ledger.read()[0][0]
        self.assertEqual((e["outcome"], e["input_tokens"]), ("failed", 7))

    def test_bad_reported_fields_do_not_lose_the_entry(self):
        said = []
        r = Recorder(self.dir, "my-video", warn=said.append)
        with r.measure("research", kind="api_call", provider="acme") as m:
            m.set(input_tokens="many")
        self.assertEqual((len(self.ledger.read()[0]), len(said), said), (1, 1, r.problems))
        self.assertIsNotNone(m.id)

    def test_an_unwritable_ledger_does_not_hide_the_bodys_error(self):
        (self.dir / "costs").write_text("a file where the folder should be")
        r = Recorder(self.dir, "my-video")
        with self.assertRaises(ZeroDivisionError), r.measure("research", kind="api_call"):
            1 / 0
        with r.measure("research", kind="api_call"):
            pass
        self.assertEqual(len(r.problems), 2)

    def test_wrong_arguments_raise_before_the_body(self):
        ran = []
        with self.assertRaises(CostError), Recorder(self.dir, "my-video").measure("research", kind="gift"):
            ran.append(1)
        self.assertEqual(ran, [])


class AdapterTests(Base):
    def test_stage_times_from_a_real_event_log(self):
        clock = ["2026-12-25T10:00:00Z"]
        with mock.patch.object(util, "utcnow", lambda: clock[0]):
            p = Project.create(self.dir.parent, "Film")
            p.start_stage("ingest")
            clock[0] = "2026-12-25T10:00:30Z"
            p.fail_stage("ingest", "broken")
            p.start_stage("ingest")
            clock[0] = "2026-12-25T10:02:00Z"
            (p.dir / "a.txt").write_text("x")
            p.complete_stage("ingest", ["a.txt"])
            p.start_stage("understand")
            clock[0] = "2026-12-25T10:03:00Z"
            p.start_stage("understand")         # the first attempt crashed
        rows, problems = stage_entries(p.dir)
        self.assertEqual([(r["stage"], r["attempt"], r["duration_s"], r["outcome"]) for r in rows],
                         [("ingest", 1, 30.0, "failed"), ("ingest", 2, 90.0, "ok"), ("understand", 1, None, "interrupted")])
        self.assertEqual(problems, [])
        ledger = Ledger(ledger_file(p.dir))
        self.assertEqual((ledger.add_new(rows), ledger.add_new(rows)), ((3, 0), (0, 3)))
        with open(p.log.jsonl, "a", encoding="utf-8") as f:
            f.write('{"ts": "2026')
        self.assertIn("1 damaged", stage_entries(p.dir)[1][0])

    def test_no_event_log_is_said(self):
        self.assertEqual(stage_entries(self.dir), ([], ["the project has no event log"]))

    def test_claude_lines_are_joined_by_message(self):
        def line(mid, out, stop, **more):
            return {"type": "assistant", "timestamp": T, "message": {"id": mid, "model": "claude-x", "stop_reason": stop, "content": [{"type": "text", "text": "private words"}],
                    "usage": {"input_tokens": 3, "output_tokens": out, "cache_read_input_tokens": 10, "cache_creation_input_tokens": 5}}, **more}
        streamed = line("m3", 1, None)
        del streamed["timestamp"]
        lines = [json.dumps(line("m1", 1, None)), json.dumps(line("m1", 50, "end_turn")).encode(), json.dumps(line("m1", 50, "end_turn")), line("m2", 1, None),
                 "{cut", {"type": "user", "message": {"content": "private words"}}, {"type": "result", "total_cost_usd": 9, "usage": {"input_tokens": 99}}, streamed]
        rows, problems = claude_entries(lines, job="my-video", stage="research", provider="anthropic")
        self.assertEqual([(r["input_tokens"], r["output_tokens"], r["cached_tokens"], r["cache_write_tokens"]) for r in rows], [(3, 50, 10, 5), (3, None, 10, 5)])
        self.assertEqual(len(problems), 2)
        self.ledger.add_new(rows)
        self.assertNotIn(b"private", self.ledger.path.read_bytes())
        self.assertEqual(len(claude_entries(lines, job="j", stage=None, provider="anthropic", at=T)[0]), 3)


class CliTests(Base):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([str(a) for a in args])
        return code, out.getvalue() + err.getvalue()

    def test_record_show_check(self):
        self.assertEqual(self.run_cli("record", self.dir, "--kind", "api_call", "--provider", "acme", "--model", "fast", "--input-tokens", "1000000", "--output-tokens", "0")[0], 0)
        file = self.dir / "prices.json"
        file.write_text(json.dumps({"schema": 1, "prices": [{**FAST, "date": date.today().isoformat()}]}), encoding="utf-8")
        self.assertEqual(load_prices(file).old, ())
        code, text = self.run_cli("show", self.dir, self.dir, "--prices", file)         # the same folder twice counts once
        self.assertEqual(code, 0)
        self.assertIn("estimate 10.00 EUR, no charge reported", text)
        self.assertEqual(json.loads(self.run_cli("show", self.dir, "--json")[1])["total"]["calls"], 1)
        self.assertEqual(self.run_cli("check", self.dir)[0], 0)
        self.add(retry_of="c-nobody", attempt=2)
        self.assertEqual(self.run_cli("check", self.dir)[0], 1)

    def test_a_call_imported_into_two_projects_is_one_call(self):
        other = self.dir.parent / "second"
        other.mkdir()
        usage = {"input_tokens": 1000000, "output_tokens": 0, "server_tool_use": {"web_search_requests": 50}}
        file = self.dir / "s.jsonl"
        file.write_text(json.dumps({"type": "assistant", "timestamp": T, "message": {"id": "m1", "model": "fast", "stop_reason": "end_turn", "usage": usage}}), encoding="utf-8")
        stage = {"id": f"stage:ingest:1:{T}", "time": T, "stage": "ingest", "kind": "local_compute", "duration_s": 1}
        for d in (self.dir, other):
            text = self.run_cli("import-claude", d, file, "--provider", "acme")[1]
            self.assertIn("50 web search(es)", text)
            Ledger(ledger_file(d)).add_new([{**stage, "job": d.name}])                 # two projects that started in the same second
        s = json.loads(self.run_cli("show", self.dir, other, "--json")[1])
        self.assertEqual((s["total"]["entries"], s["total"]["tokens"]["input_tokens"]["known"]), (3, 1000000))
        self.assertIn("1 call(s) are in the ledgers of several projects", self.run_cli("check", self.dir, other)[1])

    def test_missing_ledger_and_folder(self):
        code, text = self.run_cli("show", self.dir)
        self.assertEqual(code, 0)
        self.assertIn("no ledger", text)
        self.assertFalse(self.ledger.path.parent.exists())
        self.assertEqual(self.run_cli("show", self.dir / "none")[0], 2)
        self.assertEqual(self.run_cli("record", self.dir, "--kind", "api_call", "--note", FAKE_KEY)[0], 2)
        self.assertEqual(self.run_cli("import-stages", self.dir)[0], 0)
        self.assertFalse(self.ledger.path.parent.exists())


if __name__ == "__main__":
    unittest.main()
