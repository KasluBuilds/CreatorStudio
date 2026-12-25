"""Questions for a size or a count (T-RSR-005). Found with the first real topic: the size stood on three pages and no quote gave it."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from source_reading.statements import HOW_MUCH, find_statements, states_a_number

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
                          ("in 2024 it grew", False), ("the 1950s", False), ("COVID-19 spread", False), ("version v2.0", False), ("none at all", False)):
            self.assertEqual(states_a_number(text), yes, text)

    def test_other_questions_are_left_alone(self):
        for ask in ("Which substrates are used?", "What temperature does fruiting need?", "How does mistletoe take water?", "Kako raste imela?"):
            self.assertIsNone(HOW_MUCH.search(ask), ask)


if __name__ == "__main__":
    unittest.main()
