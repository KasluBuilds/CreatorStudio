"""Offline tests for story_signals (T-CRV-001). Every transcript here was written for the test; none is a recording."""
import json
import random
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from creative_director import Annotation, CreativeDirector, Material, MomentKind
from story_signals import SignalsError, analyse, suggest_marks, to_markdown
from story_signals.words import negates


def talk(*texts, source="cam", start=0.0, gap=0.4, reviewed=True, pace=2.5):
    """Lines one after the other. A tuple is (text, speaker) or (text, speaker, quiet before it)."""
    rows, at = [], start
    for t in texts:
        text, speaker, before = (*t, *("creator", gap)[len(t) - 1:]) if isinstance(t, tuple) else (t, "creator", gap)
        at += before
        end = at + max(1.0, len(text.split()) / pace)
        rows.append({"source_id": source, "start_s": round(at, 3), "end_s": round(end, 3), "text": text, "speaker": speaker,
                     "verification": "reviewed" if reviewed else "unverified"})
        at = end
    return rows


# (name, lines, positions of the lines the author of the case calls the key moments). CASES were used while the rules were written, HELD_OUT were not.
CASES = [
    ("hr mushrooms", talk(
        "Bok svima, dobrodošli natrag u podrum.", "Zašto moje gljive uvijek propadnu nakon tjedan dana?", "Danas ću vam pokazati novu komoru.",
        "Kupio sam ovlaživač zraka i dvije police.", "Police su iz one trgovine na uglu.", "Ovlaživač radi svakih pola sata.", "Napunio sam vreće slamom.",
        "Onda smo čekali.", "Prvi tjedan nije bilo ničega.", "Drugi tjedan isto ništa.", "I onda se ispostavilo da ovlaživač uopće nije bio problem!",
        "Najvažnije je da zrak kruži, jer gljive bez svježeg zraka propadnu.", "Eto, police su sad pune.", "Vidimo se."), {1, 10, 11}),
    ("en desk", talk(
        "Hi everyone, welcome back.", "I ruined this desk twice, and nobody tells you why it happens.", "So I bought new oil.", "The oil is from a small shop.",
        "I sanded the top on Monday.", "Then I sanded it again.", "It was raining the whole week.", "The first coat went on in the evening.",
        "It turns out the wood was still wet, and that is why the oil never dried.", "So I waited four days.", "The most important thing is to measure the moisture first.",
        "I put the drawers back.", "Thanks for watching."), {1, 8, 10}),
    ("hr no punctuation", talk(
        "bok svima evo me opet", "danas smo na krovu", "vrijeme je dosta oblačno", "zašto krov uvijek procuri na istom mjestu", "skinuli smo prvi red crijepa",
        "ispod je bila daska", "daska je stara", "stavili smo novu foliju", "rezultat je da voda više ne ulazi", "folija je bila jeftina",
        "zapamtite da crijep nije problem nego spoj", "to je sve za danas"), {3, 8, 10}),
    ("en two speakers", talk(
        "Today I have a guest in the shop.", ("Thanks for having me.", "other"), ("What was the worst mistake you ever made with a lathe?", "other"),
        "I never locked the chuck, and the whole bowl flew past my head.", ("[laughs]", "other"), "We moved the machine after that.", "The new place has a window.",
        "There is more light there.", "The key thing is that you check the lock every single time.", ("The result was amazing, it finally worked!", "other"), "We have coffee at ten."), {3, 8}),
    ("en promise", talk(
        "At the end I'll show you the hidden compartment.", "First we need some plywood.", "The plywood is from last year.", "I cut it into six pieces.", "The glue takes a while.",
        "I had lunch.", "The clamps are old.", "Here it is, the hidden compartment, and it finally opens!", "I like the colour.", "See you next week."), {0, 7}),
    ("hr engine", talk(
        "Ovaj motor stoji u garaži deset godina.", "Jeste li ikad pokušali pokrenuti motor bez ulja?", "Ja jesam i to je bila najgora greška u mom životu.", "Garaža je bila hladna.",
        "Donio sam lampu.", "Skinuo sam poklopac.", "Ispod poklopca je bila prašina.", "Očistio sam sve krpom.", "Krpa je bila stara majica.", "Napokon je upalio, ajme!", "Susjed je došao pogledati.",
        "Sutra idem po gume."), {1, 2, 9}),
]
HELD_OUT = [
    ("en bread, plain words", talk(
        "Morning.", "This loaf cost me three months of my life.", "The flour comes from the mill down the road.", "I mix it by hand.", "My hands get cold.", "It rests on the table.",
        "Look inside, there are no holes at all.", "The oven was forty degrees colder than the dial said.", "Every loaf before this one was baked in a lie.", "I bought a thermometer.", "It is blue.",
        "Check your oven before you blame your flour."), {1, 7, 11}),
    ("hr bees", talk(
        "Dobro jutro iz pčelinjaka.", "Prošle zime izgubio sam sve košnice osim jedne.", "Danas je sunčano.", "Nosim novo odijelo.", "Odijelo je malo veliko.", "Otvaram prvi poklopac.",
        "Unutra je mirno.", "Kriv je bio vlažan krov, a ne hladnoća.", "Kupio sam nove daske.", "Daske su od smreke.", "Tko ima suh krov, ima žive pčele.", "Pozdrav do idući put."), {1, 7, 10}),
    ("en camera, no punctuation", talk(
        "okay so we are in the studio", "i dropped my camera in a lake last summer", "the studio is new", "we painted it white", "the paint smells", "everyone said it was dead",
        "i left it in rice for a month", "rice is cheap", "and then it just turned on", "the lens is a bit foggy", "do not throw broken things away before you have tried", "bye"), {1, 8, 10}),
    ("hr knife", talk(
        "Bok, ja sam u radionici.", "Koliko oštar može biti nož od trideset kuna?", "Kamen sam namočio.", "Voda je hladna.", "Vučem oštricu prema sebi.", "To traje.", "Radio svira.",
        "Reže papir kao da ga nema!", "Kut je važniji od cijene noža.", "Kamen spremam u kutiju.", "Hvala na gledanju."), {1, 7, 8}),
]


def top_three(cases):
    """(key moments among the first three ranks, key moments)"""
    got = [len({s.index for s in analyse(rows).ranked()[:3]} & key) for _, rows, key in cases]
    return sum(got), sum(len(k) for _, _, k in cases), got


class InvariantTests(unittest.TestCase):
    def check(self, rows, **kw):
        r = analyse(rows, **kw)
        self.assertEqual([(s.index, s.text) for s in r.segments], [(n, x["text"]) for n, x in enumerate(rows)])
        for s, x in zip(r.segments, rows):
            self.assertIn(s.state, ("ranked", "not_ranked"))
            if x["speaker"] != "creator":
                self.assertEqual((s.state, s.rank, s.score, s.kind, s.evidence), ("not_ranked", None, 0.0, None, []))
            if s.state == "not_ranked":
                self.assertTrue(s.reason)
            for e in s.evidence:
                source = next(y for y in rows if (y["source_id"], y["start_s"], y["end_s"]) == (e.source_id, e.start_s, e.end_s))
                self.assertTrue(e.words and all(w and w in source["text"] for w in e.words), e)
            self.assertTrue(all(0 <= v <= 1 for v in s.scores.values()) and 0 <= s.score <= 1 and 0 <= s.confidence <= 0.5)
            for k, v in s.scores.items():           # a score is what its evidence adds up to
                left = 1.0
                for e in s.evidence:
                    left *= 1 - e.adds.get(k, 0)
                self.assertAlmostEqual(v, 1 - left, 2)
        self.assertEqual([s.rank for s in r.ranked()], list(range(1, sum(s.state == "ranked" for s in r.segments) + 1)))
        json.dumps(r.to_dict(), allow_nan=False)
        self.assertEqual(r.to_dict(), analyse(rows, **kw).to_dict())
        to_markdown(r)
        return r

    def test_every_line_is_in_the_result_and_only_the_creator_is_ranked(self):
        for name, rows, _ in CASES + HELD_OUT:
            with self.subTest(name):
                self.check(rows)

    def test_odd_text(self):
        rng = random.Random(4)
        pool = ["Zas\u030cto", "\u0161to", "ha-ha", "[laughs]", "(smijeh)", "?", "!!", "\u2026", "3,5", "\U0001f600", "I'll", "show", "you", "\u201cthe", "end\u201d", "-", "a\nb", "\x07", "NIKAD", "it", "\u0130", "\u00df", "said"]
        rows = talk(*[(" ".join(rng.choices(pool, k=rng.randint(0, 9))), rng.choice(["creator", "creator", "other", None])) for _ in range(300)])
        r = self.check(rows, levels=[rng.choice([None, -20.0, -9, float("-inf")]) for _ in rows], gaps={"cam": [{"start_s": x["end_s"], "end_s": x["end_s"] + 1} for x in rows[::3]]})
        self.assertTrue(plan(rows, suggest_marks(r)))

    def test_empty_and_single(self):
        r = self.check([])
        self.assertEqual((r.segments, r.ask, suggest_marks(r)), ([], [], []))
        self.assertIn("no segments", " ".join(r.notes))
        r = self.check(talk("Zašto baš gljive?"))
        self.assertEqual((r.segments[0].rank, r.segments[0].kind, r.questions[0]["state"]), (1, "question", "no_answer"))
        r = self.check(talk(("Hello.", None), ("Hi.", "other"), "", "[music]"))
        self.assertEqual((r.ranked(), suggest_marks(r, all_lines=True)), ([], []))

    def test_the_pipelines_reason_is_kept(self):
        rows = talk(("Hello there.", None))
        rows[0]["not_used_because"] = "the statements name two different speakers for this line"
        self.assertEqual(analyse(rows).segments[0].reason, rows[0]["not_used_because"])

    def test_bad_input_is_named(self):
        good = talk("One line.", "Two lines.")
        for bad in ([{**good[0], "end_s": 0.0}], [{**good[0], "start_s": "x"}], [{**good[0], "text": None}], [good[0], good[0]], [7], [{}]):
            with self.subTest(bad=bad), self.assertRaisesRegex(SignalsError, "segment"):
                analyse(bad)
        with self.assertRaisesRegex(SignalsError, "segment 0 has no text"):
            analyse([{k: v for k, v in good[0].items() if k != "text"}])
        for kw in ({"creator": None}, {"creator": ""}, {"creator": 7}, {"levels": [1.0]}, {"levels": ["loud", None]}, {"gaps": {"cam": [{"start_s": 1}]}}):
            with self.subTest(kw=kw), self.assertRaises(SignalsError):
                analyse(good, **kw)

    def test_a_long_recording(self):
        rng = random.Random(1)
        pool = [w for _, rows, _ in CASES for x in rows for w in x["text"].split()]
        for rows in (talk(*[" ".join(rng.choices(pool, k=rng.randint(3, 18))) for _ in range(1500)]), talk(*["Same words again and again here."] * 1500)):
            began = time.perf_counter()
            r = analyse(rows)
            self.assertLess(time.perf_counter() - began, 15)        # about 1 s here; a slow runner may take longer
            self.assertEqual(len(r.segments), 1500)


class MeaningTests(unittest.TestCase):
    """The sentences of the four lists were written after the rules; at the first run 2 of 46 came out differently ("nažalost" was unknown; of the last pair the longer line was expected)."""
    DENIED = [
        "Boja uopće nije ona najvažnija stvar kod kuhinje.",
        "Ne mislim da je cijena toliko ključna stvar.",
        "To nikome nije glavni razlog za kupnju.",
        "Rezultata nažalost još uvijek nema.",
        "Nisam vidjela nikakav rezultat.",
        "Nemamo još odgovor je li to rezultat kvara.",
        "The brand was never the most important part of it.",
        "I don't believe that speed is the main thing.",
        "We haven't seen any results so far.",
        "It isn't, to be honest, the key thing here.",
        "None of this is crucial.",
        "Nothing about the colour is very important.",
        "The test didn't give us the answer.",
        "Ne gledajte cijenu.",
    ]
    AFFIRMED = [
        "Nije skupo, ali najvažnije je da traje.",
        "Ne brinite: ključna stvar je mir.",
        "Nemojte zaboraviti najvažniji korak.",
        "Nema sumnje da je ključna stvar toplina.",
        "Boja nije bitna nego je najvažnije vrijeme.",
        "Nismo stali – rezultat je novi krov.",
        "Nitko vam ne kaže najvažnije.",
        "Don't forget the most important step.",
        "It wasn't cheap, but the key thing is that it lasts.",
        "No, no, the main reason is the damp.",
        "I couldn't sleep; it turns out the pump was on.",
        "Never skip the most important part.",
        "It is not only fast, it is also the most important tool here.",
        "I didn't know the most important thing was the angle.",
    ]
    OPPOSITE = [
        ("Uključite grijanje prije nego što krenete.", "Isključite grijanje prije nego što krenete."),
        ("Nemojte brusiti drvo dok je mokro.", "Brusite drvo dok je mokro."),
        ("Ovdje nema nikakve struje u zidu.", "Ovdje ima struje u zidu."),
        ("Skoro smo završili cijeli pod u sobi.", "Završili smo cijeli pod u sobi."),
        ("Mačka je veća od našeg psa.", "Pas je veći od naše mačke."),
        ("Na 5 stupnjeva ovo ljepilo drži.", "Na -5 stupnjeva ovo ljepilo drži."),
        ("We could open the old valve by hand.", "We couldn't open the old valve by hand."),
        ("The left pipe is hot and the right pipe is cold.", "The right pipe is hot and the left pipe is cold."),
        ("Put the lid on before the water boils.", "Put the lid on after the water boils."),
        ("You hardly need any glue for this joint.", "You need glue for this joint."),
        ("The dog can sleep in the kitchen.", "The dog can never sleep in the kitchen."),
        ("This wood is dry enough to paint?", "This wood is dry enough to paint."),
    ]
    SAME = [
        (("Prvo skinemo stari sloj boje s", "Prvo skinemo stari sloj boje s vrata."), 1),
        (("Eee, ploča ide na zid u kuhinji.", "Ploča ide na zid u kuhinji."), 1),
        (("Pilu držimo objema ruk-", "Pilu držimo objema rukama, nikad jednom."), 1),
        (("The bench goes against the", "The bench goes against the wall."), 1),
        (("We cut the board along the line.", "We cut the board along the line."), 1),
    ]

    def marked(self, text):
        return [e.words for e in analyse(talk(text)).segments[0].evidence if e.rule in ("stressed_as_important", "states_a_result", "shows_something")]

    def better(self, *lines):
        return [x["better"] for x in analyse(talk(*lines)).repeats]

    def test_what_is_denied_is_not_marked(self):
        for text in (*self.DENIED, "Nije mi uopće važno je li ormar crven ili plav.", "It's not really that important to sand it.", "Još nema rezultata.", "Nismo dobili rezultat.",
                     "Nije, kako kažu, važno da sjaji.", "Nije istina, da je najvažnija boja."):
            with self.subTest(text):
                self.assertEqual(self.marked(text), [])
        self.assertEqual(analyse(talk("I will not show you the drawer.")).promises, [])

    def test_a_negation_ends_with_its_clause(self):
        for text in (*self.AFFIRMED, "Ne, najvažnije je da zrak kruži.", "No, the most important thing is the lock.", "Nije problem, važno je da zrak kruži.", "There was no doubt, the key is air.",
                     "Skupo je, no najvažnije je da radi.", "No, as I said, the key is air."):
            with self.subTest(text):
                self.assertTrue(self.marked(text))

    def test_takes_with_another_meaning_are_never_decided(self):
        pairs = (*self.OPPOSITE, ("Ovaj lak nije dobar za vlažno drvo.", "Ovaj lak je dobar za vlažno drvo u podrumu."), ("Skinuli smo stari krov prije zime.", "Nismo skinuli stari krov prije zime."),
                 ("The wood was dry when we painted it.", "The wood wasn't dry when we painted it."), ("You shouldn't use this oil on wet wood.", "You should use this oil on wet wood."),
                 ("Nećemo koristiti ovaj lak na drvu.", "Koristiti ćemo ovaj lak na drvu."), ("Dodajte malo soli u hladnu vodu.", "Dodajte puno soli u hladnu vodu."),
                 ("Turn the heat off before you pour.", "Turn the heat on before you pour."), ("The oil is good and the lacquer is bad.", "The oil is bad and the lacquer is good."),
                 ("Hold the saw with both hands today.", "Hold the saw with both hands."),            # one word more: a person decides
                 ("Najvažnije je da lak stavite na suho drvo.", "Najvažnije je da lak stavite na drvo."),
                 ("Zapamtite da je ovaj lak rijetko dobar za stol.", "Zapamtite da je ovaj lak dobar za stol."),
                 ("The most important thing is to avoid using oil here.", "The most important thing is using oil here."),
                 ("Uvijek prvo isključite pilu iz struje.", "Prvo isključite pilu iz struje."),
                 ("The fake result came after two weeks.", "The result came after two weeks."),
                 ("Stavite dvije žlice soli u toplu vodu.", "Ne, stavite tri žlice soli u toplu vodu-"))
        for a, b in pairs:
            for lines in ((a, b), (b, a), (a, b, a)):
                with self.subTest(lines):
                    self.assertFalse([x for x in analyse(talk(*lines)).repeats if x["better"] is not None and 1 in x["lines"]])
        r = analyse(talk(*pairs[-1])).repeats[0]
        self.assertTrue(r["better"] is None and r["question"])

    def test_takes_that_say_the_same_are_still_decided(self):
        for lines, better in self.SAME:
            with self.subTest(lines):
                self.assertEqual(self.better(*lines), [better])

    def test_only_real_negations(self):
        for word in "nije nismo necemo nemaju nemojte nitko nikakve wasn't shouldn't couldnt cannot".split():
            self.assertTrue(negates(word), word)
        for word in "nizak niska nit nekoliko neki nedjelja nebo note nose want front".split():
            self.assertFalse(negates(word), word)

    def test_brackets_do_not_take_long(self):
        for text in ("(" * 5000, "(a" * 5000, "[" * 5000, "(" + "a " * 5000, "( " * 5000 + ")"):
            began = time.perf_counter()
            analyse(talk(text))
            self.assertLess(time.perf_counter() - began, 1)
        self.assertEqual([s.state for s in analyse(talk("(tihi smijeh u sobi)", "(tihi smijeh)")).segments], ["ranked", "not_ranked"])

    def test_words_that_only_look_alike(self):
        rules = lambda text: [e.rule for e in analyse(talk(text)).segments[0].evidence]
        for text in ("Pokazat ću vam što danas radimo.", "Znate što godinama radim?", "Gledam što godina donosi.", "Vidim sto danas radimo."):
            self.assertNotIn("names_a_number", rules(text), text)
        for text in ("Čekali smo sto dana.", "Trajalo je dva mjeseca."):
            self.assertIn("names_a_number", rules(text), text)
        self.assertNotIn("exclaims", rules("Dao sam joj vode."))
        self.assertIn("exclaims", rules("Joj, opet curi."))

    def test_questions_are_quoted_whole(self):
        for text, words in (("Stvarno??", "Stvarno??"), ("Koliko...?", "Koliko...?"), ("Je li 2.5 kg dovoljno?", "Je li 2.5 kg dovoljno?"), ("Dobro. Treba li npr. 5 kg više?", "Treba li npr. 5 kg više?"),
                            ("Hm... kako to? Ne znam.", "Hm... kako to?")):
            self.assertEqual(analyse(talk(text)).questions[0]["words"], words)
        self.assertIn(("Gotovo je!!",), [e.words for e in analyse(talk("Kupio sam 2.5 kg. Gotovo je!! Idemo.")).segments[0].evidence])


class SignalTests(unittest.TestCase):
    def test_known_moments_of_the_cases_the_rules_were_written_with(self):
        hit, of, _ = top_three(CASES)
        self.assertGreaterEqual(hit / of, 0.9)

    def test_negation_and_language(self):
        a, b, c, d = analyse(talk("This is the most important screw.", "Colour is not the most important here.", "To je stari vijak.", "To open the box you need a key.")).segments
        self.assertIn("stressed_as_important", [e.rule for e in a.evidence])
        self.assertNotIn("stressed_as_important", [e.rule for e in b.evidence])
        self.assertGreater(c.scores["needs_context"], 0)            # Croatian "to" points back, English "to" does not
        self.assertEqual(d.scores["needs_context"], 0)

    def test_inflection_and_missing_diacritics(self):
        for text in ("Najvažnijem dijelu dajem vremena.", "najvaznije je vrijeme", "NAJVAŽNIJA stvar je vrijeme."):
            self.assertIn("stressed_as_important", [e.rule for e in analyse(talk(text)).segments[0].evidence], text)

    def test_what_can_be_heard_around_a_line(self):
        rows = talk("The shelf is up.", "The shelf holds nothing.", "The box is red.", "The box is blue.", ("Well, the shelf fell.", "creator", 1.5), ("[laughs]", "other"), "The paint is dry.")
        r = analyse(rows, levels=[-20, -20, -21, -19, -8, None, -20])
        fell = r.segments[4]
        self.assertEqual({e.rule for e in fell.evidence} & {"laughter_follows", "louder_than_usual", "pause_before"}, {"laughter_follows", "louder_than_usual", "pause_before"})
        self.assertEqual((fell.rank, fell.kind), (1, "humor_or_reaction"))
        quiet = {"cam": [{"start_s": rows[3]["end_s"], "end_s": rows[3]["end_s"] + 0.2, "kind": "quiet"}]}
        self.assertNotIn("pause_before", [e.rule for e in analyse(rows, gaps=quiet).segments[4].evidence])       # the sound says there was no pause

    def test_undecided_gives_alternatives_and_a_question(self):
        s = analyse(talk("It turns out this is how it works, and that is why I think so.", reviewed=False)).segments[0]
        self.assertIsNone(s.kind)
        self.assertGreater(len(s.alternatives), 1)
        self.assertIn("?", s.question)
        s = analyse(talk("The table is brown.")).segments[0]
        self.assertEqual((s.kind, s.question, s.confidence), (None, None, 0.0))

    def test_unreviewed_words_count_less(self):
        both = [analyse(talk("Zašto baš gljive?", reviewed=v)).segments[0].confidence for v in (True, False)]
        self.assertGreater(*both)


class StructureTests(unittest.TestCase):
    def test_questions(self):
        r = analyse(talk("Why does the pump leak?", "The weather is nice.", "I like this garden.", "The dog sleeps.", "The fence is new.", "The pump leaks because the seal is old.", "Who built the gate?"))
        self.assertEqual([(q["line"], q["state"], q["answer"] and q["answer"]["line"]) for q in r.questions], [(0, "answered", 5), (6, "no_answer", None)])
        self.assertIn("answers_a_question", [e.rule for e in r.segments[5].evidence])
        r = analyse(talk(("Do you sleep well?", "other"), "Never."))
        self.assertEqual((r.questions[0]["speaker"], r.questions[0]["answer"]["line"], r.segments[0].state), ("other", 1, "not_ranked"))
        self.assertEqual(analyse(talk("Why does the pump leak?", "The weather is nice.")).questions[0]["state"], "unclear")

    def test_announcements(self):
        r = analyse(talk("Pokazat ću vam tajni pretinac u ormaru.", "Kasnije ćemo testirati pilu na hrastu.", "Ormar je star.", "Boja je zelena.", "Evo ovako se otvara tajni pretinac u ormaru.",
                         ("Pila na hrastu radi.", "other")))
        self.assertEqual([(p["line"], p["state"], p["where"] and p["where"]["line"]) for p in r.promises], [(0, "shown", 4), (1, "open", None)])
        self.assertEqual(len([a for a in r.ask if "pilu" in a]), 1)
        self.assertEqual(analyse(talk("I'll show you.", "The box is red.")).promises[0]["state"], "unclear")

    def test_takes(self):
        def one(*lines, **kw):
            return analyse(talk(*lines, **kw)).repeats
        r = one("The pump needs three litres of", "The pump needs three litres of oil.", "The dog sleeps.")
        self.assertEqual([(x["lines"], x["better"]) for x in r], [([0, 1], 1)])
        r = one("The pump needs three litres of oil.", "The pump needs three litres of")
        self.assertEqual((r[0]["better"], "finished" in r[0]["why"]), (0, True))
        self.assertEqual(one("Um, the pump, um, needs three litres of oil.", "The pump needs three litres of oil.", "Um, the pump needs three litres of oil.")[0]["better"], 1)
        self.assertEqual(one("The pump needs oil today.", "The pump needs oil today.")[0]["better"], 1)
        for other in ("The pump needs four litres of oil.", "The pump never needs three litres of oil.", "The pump needs three litres of water."):
            r = one("The pump needs three litres of oil.", other)
            self.assertEqual([(x["better"], bool(x["question"])) for x in r], [(None, True)], other)
        self.assertEqual(one("The dog sleeps in the garden.", "The pump needs three litres of oil."), [])
        far = one("The pump needs three litres of oil.", *[f"Line number {n} is about item {n * 7}." for n in range(40)], "The pump needs three litres of oil.")
        self.assertIn([0, 41], [x["lines"] for x in far])
        rows = talk("The pump needs three litres of oil.") + talk("The pump needs three litres of oil.", source="phone")
        self.assertIsNone(analyse(rows).repeats[0]["better"])
        rows = talk("The pump needs three litres of oil.", ("The pump needs three litres of oil.", "other"))
        self.assertEqual(analyse(rows).repeats, [])

    COMPOST = ("The compost heap needs dry leaves.", "Turn the compost every week.", "Dry leaves keep the heap warm.", "A warm heap eats kitchen scraps.", "Kitchen scraps make the compost wet.",
               "Add leaves when the compost is wet.", "The heap shrinks by half.", "Compost smells of forest when ready.")
    BICYCLE = ("The chain on this bicycle is rusty.", "Rust eats the chain links.", "I clean the chain with a brush.", "The brush reaches every link.", "Oil goes on the clean chain.",
               "Too much oil collects sand.", "The bicycle wheel is bent too.", "I true the wheel with a spoke key.")

    def test_sections_and_transitions(self):
        for first, before, kind in (("Now for the bicycle.", 0.4, "spoken"), ("The bicycle is old.", 3.0, "pause"), ("The bicycle is old.", 0.4, "abrupt")):
            r = analyse(talk(*self.COMPOST, (first, "creator", before), *self.BICYCLE))
            self.assertEqual([(s["first_line"], s["last_line"]) for s in r.sections], [(0, 7), (8, 16)])
            self.assertEqual([t["kind"] for t in r.transitions], [kind])
            self.assertIn("compost", r.sections[0]["frequent_words"])
        self.assertEqual(len(analyse(talk(*self.COMPOST[:4], *self.BICYCLE[:4])).sections), 1)          # too short to tell

    def test_callback(self):
        r = analyse(talk("Djed mi je ostavio stari kompas.", *self.COMPOST, *self.BICYCLE, "I kompas je opet pokazao sjever."))
        self.assertEqual([(c["setup"]["line"], c["payoff"]["line"], c["shared_words"]) for c in r.callbacks], [(0, 17, [["kompas", "kompas"]])])
        self.assertLessEqual(r.callbacks[0]["confidence"], 0.3)

    def test_pace(self):
        rows = talk(*self.COMPOST, *self.BICYCLE)
        rows[3]["end_s"] = rows[3]["start_s"] + 1.0
        got = analyse(rows).pacing
        self.assertEqual([(u["line"], u["pace"]) for u in got["unusual"]], [(3, "fast")])
        rows = talk(*self.COMPOST * 4)
        self.assertEqual([r["first_line"] for r in analyse(rows).pacing["long_stretches"]], [0])
        middle = rows[16]["start_s"]
        self.assertEqual(analyse(rows, gaps={"cam": [{"start_s": middle + 0.5, "end_s": middle + 1.5}]}).pacing["long_stretches"], [])     # measured quiet inside a line is a break

    def test_pictures(self):
        r = analyse(talk("We drove to Zagreb.", "It weighs 40 kg.", "Zove se dleto.", "First we soak it.", "I was tired."))
        self.assertEqual([(p["line"], p["why"][0]["names"], p["why"][0]["words"]) for p in r.pictures],
                         [(0, "name", "Zagreb"), (1, "number", "40"), (2, "thing", "Zove se dleto"), (3, "process", "First we")])


def plan(rows, marks):
    """The Creative Director with these marks; True when it refused none of them."""
    notes = [Annotation(**{k: v for k, v in m.items() if k != "text"}) for m in marks]
    brief = CreativeDirector().plan(Material.build(rows, creator_speakers=["creator"], annotations=notes), mode="both")
    return not [i for i in brief.issues if i.kind == "input_rejected"]


class MarksTests(unittest.TestCase):
    def test_rows_fit_the_pipeline_and_the_creative_director(self):
        fields = {"source_id", "start_s", "end_s", "text", "kind", "annotator", "confidence", "rationale"}      # as in analysis/moments-to-mark.json
        for name, rows, _ in CASES + HELD_OUT:
            with self.subTest(name):
                marks = suggest_marks(analyse(rows))
                for m in marks:
                    self.assertEqual(set(m), fields)
                    MomentKind(m["kind"])
                    self.assertEqual((m["annotator"], m["confidence"] <= 0.5), ("model:story_signals/0.1", True))
                self.assertTrue(plan(rows, marks))

    def test_quotations_in_the_speech_do_not_get_a_mark_refused(self):
        rows = talk('He said "never again" and finally "the pump runs".', "Zašto je rekao „to je najvažnije na svijetu“?", "Creator: finally it works!")
        marks = suggest_marks(analyse(rows))
        self.assertEqual(len(marks), 3)
        self.assertTrue(plan(rows, marks))

    def test_all_lines_leaves_the_others_open(self):
        rows = CASES[3][1]
        r = analyse(rows)
        marks = suggest_marks(r, all_lines=True, limit=1)
        self.assertEqual([m["text"] for m in marks], [x["text"] for x in rows if x["speaker"] == "creator"])
        self.assertEqual(sum(m["kind"] is not None for m in marks), 1)
        self.assertEqual(suggest_marks(r, limit=0), [])


if __name__ == "__main__":
    print("top three, cases used while writing the rules:", top_three(CASES)[:2], "held out:", top_three(HELD_OUT)[:2])
    unittest.main()
