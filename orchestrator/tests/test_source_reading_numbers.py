"""Questions for a size or a count (T-RSR-005). Found with the first real topic: the size stood on three pages and no quote gave it."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from source_reading.report import to_markdown
from source_reading.statements import HOW_MUCH, amounts, differences, find_statements, states_a_number

PAGE = "\n".join(["Mistletoe has taken a record this week, and people talk about it.",
                  "By studying the workings of large genomes, scientists hope to learn how plants grow.",
                  "European mistletoe has a genome of 94 billion letters, they reported on Monday.",
                  "The plant grows on trees and is known from winter customs in many countries.",
                  "The mistletoe genome was discussed at a meeting in 2024 by several groups."])
TOPIC = "Mistletoe claims a record for its genome"


def quotes(question, page=PAGE, topic=TOPIC):
    return [s.quote for s in find_statements("https://a.example.org", page, [question], topic=topic, language="en")[0]]


class NumberTests(unittest.TestCase):
    def test_the_sentence_with_the_number_is_found_and_goes_first(self):
        for ask in ("How large is the mistletoe genome?", "How big is the genome of mistletoe?", "How many letters does the mistletoe genome have?"):
            with self.subTest(ask):
                only = [s.quote for s in find_statements("https://a.example.org", PAGE, [ask], topic=TOPIC, language="en", per_question=1)[0]]
                self.assertEqual(only, ["European mistletoe has a genome of 94 billion letters, they reported on Monday."])

    def test_the_size_word_alone_is_no_answer(self):
        self.assertNotIn("By studying the workings of large genomes, scientists hope to learn how plants grow.",
                         [s.quote for s in find_statements("https://a.example.org", PAGE, ["How large is the mistletoe genome?"], topic=TOPIC, language="en", per_question=1)[0]])

    def test_croatian(self):
        page = "Genom imele opisali su znanstvenici iz više zemalja ovoga tjedna.\nGenom imele ima 94 milijarde slova, objavili su u ponedjeljak."
        for ask in ("Kolik je genom imele?", "Koliko je velik genom imele?"):
            self.assertEqual(find_statements("https://a.example.org", page, [ask], topic="Imela", language="hr", per_question=1)[0][0].quote,
                             "Genom imele ima 94 milijarde slova, objavili su u ponedjeljak.")

    def test_what_counts_as_a_number(self):
        for text, yes in (("94 billion", True), ("94bn", True), ("a 94-billion-letter genome", True), ("30 times", True), ("1,500 plants", True), ("15 to 20 °C", True),
                          ("in 2024 it grew", False), ("the 1950s", False), ("COVID-19 spread", False), ("version v2.0", False), ("none at all", False),
                          ("frost at -40 °C", True), ("GPT-4 was used", False), ("Figure 3 shows the genome", False), ("as was shown [12] before", False), ("two million people", True),
                          ("about 1800 plants were counted", True), ("it costs 2000 euros", True), ("around 1800 the practice began", False), ("founded in 1998 by growers", False),
                          ("više od 2000 ljudi", True), ("od 1998 uzgajaju gljive", False), ("milijun ljudi", True),
                          ("There are 1600 species of it", True), ("is 2000 years old", True), ("weighs 1700 kg", True), ("star je 2000 godina", True), ("od 1998 godine rastu", False),
                          ("on 12 May 2024 it grew", False), ("at 10:30 it opened", False), ("version 3.5 is out", False), ("12. svibnja 2024. počinje", False), ("In 2019 plants grew", False),
                          ("Smith and Jones 2019 show it", False), ("1600 species live in the lake", True), ("Fakultet ima 50 studenata", True), ("In May 20 plants flowered", True), ("stara je osamsto godina", True), ("5 mlrd eura", True), ("twice a day", True)):
            self.assertEqual(states_a_number(text), yes, text)

    def test_the_same_question_in_other_words(self):
        for ask, page, answer in (
                ("What is the size of the mistletoe genome?", PAGE, "European mistletoe has a genome of 94 billion letters, they reported on Monday."),
                ("How many plants were counted on the island?", "In 2019 plants were counted on the island by volunteers.\nAbout 1800 plants were counted on the island by volunteers.",
                 "About 1800 plants were counted on the island by volunteers."),
                ("How cold a winter does the mushroom survive?", "The mushroom does survive winter in the open, growers say.\nThe mushroom does survive a winter of -40 °C in the open.",
                 "The mushroom does survive a winter of -40 °C in the open.")):
            with self.subTest(ask):
                self.assertEqual([s.quote for s in find_statements("https://a.example.org", page, [ask], language="en", per_question=1)[0]], [answer])
        self.assertTrue(HOW_MUCH.search("Koja je veličina genoma imele?"))

    def test_the_size_that_was_asked_for_goes_before_every_other_number(self):
        """Seen in review: every sentence with the subject and any digit counted the same, so the order on the page decided."""
        lake = ["Lake Baikal holds about 23 percent of the fresh surface water of the world.", "In summer the water of Lake Baikal reaches 16 °C in some bays.",
                "Lake Baikal is home to more than 1,000 species of plants.", "Lake Baikal is fed by some 330 rivers and streams.", "Lake Baikal is 636 km long from end to end.",
                "Around 80 settlements stand on the shore of Lake Baikal today.", "With a depth of 1,642 m, Lake Baikal is the deepest lake in the world.",
                "Lake Baikal is 25 million years old, which makes it the oldest lake."]
        for ask, answer in (("How deep is Lake Baikal?", lake[6]), ("What is the depth of Lake Baikal?", lake[6]), ("How old is Lake Baikal?", lake[7]), ("How long is Lake Baikal?", lake[4])):
            with self.subTest(ask):
                self.assertEqual([s.quote for s in find_statements("https://a.example.org", "\n".join(lake), [ask], language="en", per_question=1)[0]], [answer])
        noise = ["Lake Baikal has 330 rivers that feed it all year.", "Lake Baikal is home to 1,000 species of plants.", "Lake Baikal sees 5 storms in a usual month.",
                 "Lake Baikal has 80 settlements on its shore today.", "Lake Baikal has 27 islands and most are empty."]
        for ask, answer in (("How large is Lake Baikal?", "Lake Baikal is as large as Belgium, with a surface of 31,722 square kilometres."), ("How old is Lake Baikal?", "Lake Baikal is old, it was formed long before 1650 or any map.")):
            with self.subTest(ask):
                self.assertEqual([s.quote for s in find_statements("https://a.example.org", "\n".join([*noise, answer]), [ask], language="en", per_question=1)[0]], [answer])
        for ask, page in (("Koliko je velik park prirode Učka?", ["Park prirode Učka ima 12 staza za šetnju.", "Park prirode Učka velik je 160 četvornih kilometara."]),
                          ("Koliko je dugačak Pelješki most?", ["Pelješki most ima 6 pilona i 4 trake.", "Pelješki most dugačak je 2404 m."])):
            with self.subTest(ask):
                self.assertEqual([s.quote for s in find_statements("https://a.example.org", "\n".join(page), [ask], language="hr", per_question=1)[0]], [page[1]])
        hill = ["Na planini Dinara živi 12 vrsta šišmiša, kažu biolozi.", "Planinarska kuća na planini Dinara ima 30 ležajeva za goste.", "Dinara je visoka 1831 m i najviša je planina Hrvatske."]
        for ask in ("Koliko je visoka Dinara?", "Koja je visina planine Dinara?"):
            with self.subTest(ask):
                self.assertEqual([s.quote for s in find_statements("https://a.example.org", "\n".join(hill), [ask], language="hr", per_question=1)[0]], [hill[2]])

    def test_an_estimate_is_marked_and_two_sizes_are_a_difference(self):
        def read(site, sentence):
            return find_statements(f"https://{site}.example.org", sentence, ["How large is the mistletoe genome?"], language="en")[0]
        first, second = read("a", "The mistletoe genome is estimated at 94 billion base pairs."), read("b", "The mistletoe genome has 70 billion base pairs in total.")
        self.assertEqual((first[0].careful, second[0].careful), (True, False))
        self.assertEqual([(d.kind, d.what) for d in differences(first + second)], [("amount", "count")])
        self.assertEqual(differences(first + read("b", "The mistletoe genome has 94bn base pairs in total.")), [])                 # the same size, written otherwise
        self.assertEqual(differences(first + read("b", "Scientists of the genome project got 3 million euros.")), [])              # millions of something else

    def test_a_count_keeps_its_words(self):
        self.assertEqual([(a.what, a.low, a.high, a.as_written) for a in amounts("between 5 and 10 million letters", "en")], [("count", 5e6, 1e7, "5 and 10 million")])
        self.assertEqual([(a.what, a.low) for a in amounts("ima 94 milijarde slova", "hr")], [("count", 9.4e10)])
        for text, language, what, low in (("150 million km away", "en", "length", 1.5e11), ("25 million years old", "en", "time", 25e6 * 365.25), ("5 mil. eura", "hr", "count", 5e6), ("between 5 million and 10 million years ago", "en", "time", 5e6 * 365.25),
                                          ("between 2010 and 3 million people", "en", "count", 3e6)):
            self.assertEqual([(a.what, a.low) for a in amounts(text, language) if a.what != "year"], [(what, low)], text)

    def test_the_day_a_page_was_read_is_no_count(self):
        self.assertFalse(states_a_number("Citation: Mistletoe genome claims a record (2026, December 23) retrieved 25 December 2026 from a journal"))
        for text in ("About 1800 from Croatia took part.", "On 25 December 1800 plants from Croatia were shown."):
            self.assertTrue(states_a_number(text), text)

    def test_a_comparison_is_no_second_size(self):
        def read(site, sentence):
            return find_statements(f"https://{site}.example.org", sentence, ["How large is the genome of mistletoe?"], language="en")[0]
        self.assertEqual(differences(read("a", "The genome of European mistletoe has 94 billion letters.")
                                     + read("b", "The genome of European mistletoe is 30 times larger than the 3 billion letters of the human genome.")), [])

    def test_other_questions_are_left_alone(self):
        for ask in ("Which substrates are used?", "What temperature does fruiting need?", "How does mistletoe take water?", "Kako raste imela?"):
            self.assertIsNone(HOW_MUCH.search(ask), ask)

    def test_an_encyclopaedia_states_when_an_article_was_created(self):
        def shown(kind):
            quote = {"quote": "It is old.", "title": "Oak", "kind": kind, "authors": [], "publisher": "", "published": "2005-07-08", "modified": "2026-12-18", "retrieved_on": "2026-12-25",
                     "id": "s-1", "place": "", "url": "https://a.example.org", "careful": False, "cut": False, "differs_from": []}
            return to_markdown({"topic": "Oak", "note": "", "searches": None, "questions": [{"question": "How old is it?", "quotes": [quote]}], "conflicts": [], "unanswered": [], "to_check": [], "sources": [], "not_read": [], "quotes_left_out": []})
        self.assertIn("created 2005-07-08 and changed 2026-12-18", shown("reference"))
        self.assertIn("published 2005-07-08 and changed 2026-12-18", shown("journalism"))


if __name__ == "__main__":
    unittest.main()
