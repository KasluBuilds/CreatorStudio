"""topic_radar on made-up items. No network."""
import contextlib
import datetime as dt
import io
import json
import random
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from topic_radar import WEIGHTS, choose, clean_address, make_report, stories, to_markdown  # noqa: E402
from topic_radar.__main__ import main  # noqa: E402
from trends import FetchError, Point, Signal, change  # noqa: E402

NOW = dt.datetime(2026, 12, 25, 18, 0, tzinfo=dt.timezone.utc)
_n = 0


def item(title, publisher="Portal A", published="2026-12-25T12:00:00Z", **kw):
    global _n
    _n += 1
    slug = publisher.lower().replace(" ", "")
    d = {"schema": "topic_sources.item/1", "id": f"i-{_n:016x}", "source": slug, "kind": "article", "title": title, "summary": "", "url": f"https://{slug}.example/{_n}",
         "publisher": publisher, "author": "", "language": "hr", "region": "HR", "category": "", "published": published, "collected_at": "2026-12-25T17:00:00Z",
         "signals": [], "references": [], "provenance": {}}
    return {**d, **kw}


def views(value, day, at_least=False):
    return {"name": "views", "value": value, "at_least": at_least, "unit": "views", "counted": "daily views", "counted_by": "Wikimedia", "day": day}


def history(values, last=dt.date(2026, 12, 24)):
    n = len(values)
    return [{"at": f"{last - dt.timedelta(n - 1 - k)}T20:00:00Z", "signals": [views(v, str(last - dt.timedelta(n - 1 - k)))]} for k, v in enumerate(values)]


def signal(state, source="news", change=None):
    return Signal(source, "tema", "articles", "GDELT", "articles", state=state, change=change)


def one(items, **kw):
    r = make_report(items, now=NOW, **kw)
    assert len(r["topics"]) == 1, [t["title"] for t in r["topics"]]
    return r["topics"][0]


def part(topic, name):
    return next(p for p in topic["score_parts"] if p["name"] == name)


class SameStory(unittest.TestCase):
    def groups(self, *items):
        return sorted(sorted(d.item["title"] for d in s.docs) for s in stories(items))

    def together(self, *items):
        self.assertEqual(len(stories(items)), 1, self.groups(*items))

    def apart(self, *items):
        self.assertEqual(len(stories(items)), len(items), self.groups(*items))

    def test_addresses_without_tracking(self):
        same = ["https://www.a.example/x/?utm_source=rss&fbclid=1", "http://a.example/x", "https://A.example/x/#top", "https://m.a.example/x?utm_medium=social"]
        self.assertEqual(len({clean_address(u) for u in same}), 1)
        self.assertNotEqual(clean_address("https://a.example/x?id=1"), clean_address("https://a.example/x?id=2"))
        for bad in ("", "javascript:alert(1)", "https://[bad", "ftp://a.example/x"):
            self.assertEqual(clean_address(bad), "")
        a, b = item("Prvi naslov o gljivama", url=same[0]), item("Drugi naslov", "Portal B", url=same[1])
        t = one([a, b])
        self.assertEqual([i["url"] for i in t["items"]], [a["url"], b["url"]])
        self.assertEqual(t["independent_publishers"], 1)
        self.assertEqual(t["items"][1]["copy_of"], a["id"])

    def test_syndicated_copy_is_no_further_publisher(self):
        a = item("Hrvatska turistička zajednica predstavila novu kampanju za zimu", published="2026-12-25T08:00:00Z")
        b = item("Hrvatska turistička zajednica predstavila novu kampanju za zimu - Portal B", "Portal B", "2026-12-25T10:00:00Z")
        t = one([b, a])
        self.assertEqual((t["independent_publishers"], t["items"][0]["id"], t["items"][1]["copy_of"]), (1, a["id"], a["id"]))
        self.assertEqual({i["publisher"] for i in t["items"]}, {"Portal A", "Portal B"})
        text = "Agencija javlja da je tvrtka jučer potpisala ugovor o gradnji solarne elektrane vrijedne trideset milijuna eura kraj Benkovca, radovi počinju na proljeće."
        self.together(item("Potpisan ugovor za elektranu", summary=text), item("Velika solarna elektrana kraj Benkovca", "Portal B", summary=text))

    def test_one_event_in_different_words(self):
        a = item("Potres magnitude 4,2 pogodio Petrinju", summary="Epicentar je bio kod Petrinje, štete nema.")
        b = item("Petrinja se ponovno tresla: zabilježen potres jačine 4,2", "Portal B", "2026-12-25T13:00:00Z")
        t = one([a, b])
        self.assertEqual(t["independent_publishers"], 2)
        self.assertTrue(all(i["copy_of"] is None for i in t["items"]))
        self.assertTrue(any("check that they mean one event" in u for u in t["unknown"]))

    def test_croatian_endings(self):
        self.together(item("Tvrtka Rimac predstavila električne autobuse u Zagrebu"), item("Rimčeva flota? Rimac voli Zagreb, električnim autobusima i njegovim ulicama", "Portal B"))

    def test_common_and_subject_words_do_not_join(self):
        self.apart(item("Kako uzgojiti bukovače kod kuće"), item("Uzgoj bukovača na slami za početnike", "Portal B"), item("Bukovače u umaku: recept za ručak", "Portal C"))
        self.apart(item("Vlada objavila nove mjere za poduzetnike"), item("Vlada objavila nove mjere za poljoprivrednike", "Portal B"))
        self.apart(item("Apple releases new iPhone colours for spring"), item("Apple sued over new iPhone battery claims", "Portal B"))

    def test_same_kind_of_event_elsewhere_or_on_another_date(self):
        self.apart(item("Požar u Splitu: izgorio krov stambene zgrade, vatrogasci na terenu"), item("Požar u Zadru: izgorio krov stambene zgrade, vatrogasci na terenu", "Portal B"))
        a, b = "Potres magnitude 4,2 pogodio Petrinju", "Petrinja se ponovno tresla: zabilježen potres jačine 4,2"
        self.apart(item(a, published="2026-12-01T12:00:00Z"), item(b, "Portal B"))
        self.apart(item("Rezultati 15. kola HNL-a: Dinamo slavio protiv Rijeke"), item("Rezultati 16. kola HNL-a: Dinamo slavio protiv Rijeke", "Portal B"))
        self.apart(item("Koncert na Trgu 12. prosinca: nastupa Gibonni"), item("Koncert na Trgu 19. prosinca: nastupa Gibonni", "Portal B"))
        self.apart(item("Vremenska prognoza za Dalmaciju i Liku danas", published="2026-12-10"), item("Vremenska prognoza za Dalmaciju i Liku danas", published="2026-12-25"))

    def test_two_studies_of_one_subject_at_one_publisher(self):
        a = item("James Webb’s mysterious Little Red Dots may not be what we thought", published="2026-12-21T11:10:00Z",
                 summary="A new explanation for little red dots seen by the James Webb Space Telescope across the early universe.")
        b = item("James Webb spots a tiny red dot that could solve a giant black hole mystery", published="2026-12-23T12:41:00Z",
                 summary="Little red dots puzzle astronomers; the Webb telescope found one object in the early universe.")
        self.apart(a, b)

    def test_words_that_come_back_every_week_are_not_enough(self):
        old = [item(f"Agencija NASA i raketa Artemis: {x}", published=f"2026-{d}T12:00:00Z") for x, d in (("proračun", "11-20"), ("odgoda", "12-01"), ("ispitivanje", "12-10"), ("motori", "12-17"))]
        a, b = item("Senat ispituje: raketa Artemis i agencija NASA"), item("Nova posada za Artemis, raketa čeka, javlja agencija NASA", "Portal B")
        self.together(a, b)
        groups = [{d.id for d in s.docs} for s in stories([*old, a, b])]
        self.assertNotIn({a["id"], b["id"]}, groups, "with the history it is seen that these words are the subject")

    def test_daily_column_and_front_page(self):
        name = "Dnevni horoskop: pogledajte što vas čeka danas na poslu"
        self.apart(item(name, published="2026-12-24T06:00:00Z", summary="Ovnovi imaju sreće, a rakovi neka miruju."),
                   item(name, published="2026-12-25T06:00:00Z", summary="Bikovi putuju, vage neka štede novac."))
        self.apart(item("Prva stvar", url="https://a.example/"), item("Nešto deseto", url="https://www.a.example"))

    def test_headlines_that_follow_a_pattern(self):
        other = ("Bez štete na zgradama, kažu u stožeru civilne zaštite.", "Građani su se uplašili, a škole danas rade normalno.")
        pairs = [("Potres magnitude 4,2 pogodio Petrinju", "Potres magnitude 3,1 pogodio Petrinju"),
                 ("Policija u Splitu uhitila 35-godišnjaka zbog krađe automobila", "Policija u Splitu uhitila 42-godišnjaka zbog krađe bicikla"),
                 ("Policija u Splitu uhitila muškarca zbog krađe automobila", "Policija u Splitu uhitila muškarca zbog krađe bicikla"),
                 ("Samsung Galaxy S26 review: the camera is great", "Samsung Galaxy S27 review: the camera is great"),
                 ("Recenzija: Samsung Galaxy S26 ima odličnu kameru", "Recenzija: Samsung Galaxy S27 ima odličnu kameru"),
                 ("Ryanair uvodi novu liniju Zadar - Beč", "Ryanair uvodi novu liniju Pula - Beč"),
                 ("Cijena zlata na burzi u Londonu dosegnula rekord", "Cijena srebra na burzi u Londonu dosegnula rekord"),
                 ("Nobelova nagrada za fiziku dodijeljena u Stockholmu", "Nobelova nagrada za kemiju dodijeljena u Stockholmu")]
        for a, b in pairs:
            for sa, sb in (("", ""), other):
                for later in ("2026-12-24T10:00:00Z", "2026-12-25T12:00:00Z"):
                    with self.subTest(a=a, summary=bool(sa), later=later):
                        self.apart(item(a, published="2026-12-24T10:00:00Z", summary=sa), item(b, "Portal B", later, summary=sb))
        self.apart(item("Galaxy S27 dobiva novi način podvodnog snimanja"), item("Samsung Galaxy S27 review", "Portal B"))
        # the same pattern, but one report tells what the title of the other says
        self.together(item("Mistletoe claims world record for its super-sized genome", summary="The European mistletoe has the largest genome ever assembled, Guinness says."),
                      item("Mistletoe claims world record for largest genome ever assembled", "Portal B", summary="Guinness lists the European mistletoe."))

    def test_what_is_no_copy(self):
        standing = "Pratite nas na društvenim mrežama, preuzmite aplikaciju, pretplatite se na newsletter i uključite obavijesti za najnovije sadržaje s portala."
        self.apart(item("Jutarnji pregled vijesti iz gospodarstva", summary=standing), item("Pregled sportskih rezultata", "Portal B", summary=standing))
        lung, breast = "Scientists test new treatment for lung cancer in large clinical trial", "Scientists test new treatment for breast cancer in large clinical trial"
        for sa, sb in (("", ""), ("Smokers in Oslo took part.", "Women from Madrid were asked."), (standing, standing)):
            self.apart(item(lung, summary=sa), item(breast, "Portal B", summary=sb))
        t = one([item("Hrvatska turistička zajednica predstavila novu kampanju za zimu"), item("Hrvatska turistička zajednica predstavila novu kampanju za zimu", "Portal B")])
        self.assertTrue(any("called a copy because of the same title" in u for u in t["unknown"]))

    def test_a_single_letter_names_another_thing(self):
        pairs = [("Doctors warn of rising cases of Hepatitis A in Oslo", "Doctors warn of rising cases of Hepatitis B in Oslo"),
                 ("Hrvatska u skupini A igra protiv Slovenije u Zagrebu", "Hrvatska u skupini B igra protiv Slovenije u Zagrebu"),
                 ("Tesla cuts the price of the Model 3 in Germany again", "Tesla cuts the price of the Model Y in Germany again"),
                 ("New season of Formula 1 opens in Bahrain with record crowd", "New season of Formula E opens in Bahrain with record crowd"),
                 ("Study links Vitamin D to better sleep in older adults", "Study links Vitamin B to better sleep in older adults"),
                 ("HEPATITIS A OUTBREAK REPORTED AMONG CHILDREN IN ITALY", "HEPATITIS B OUTBREAK REPORTED AMONG CHILDREN IN ITALY"),
                 ("Sony cuts price of PlayStation 5 in Germany and Austria", "Sony cuts price of PlayStation Portal in Germany and Austria"),
                 ("Government picks 'Plan A' for the new railway line to Rijeka", "Government picks 'Plan B' for the new railway line to Rijeka"),
                 ("US raises tariffs on steel imports from China after talks fail", "UK raises tariffs on steel imports from China after talks fail"),
                 ("VW zatvara tvornicu automobila u Njemačkoj i otpušta radnike", "BMW zatvara tvornicu automobila u Njemačkoj i otpušta radnike"),
                 ("NASA delays Artemis II launch from Florida to spring", "NASA delays Artemis III launch from Florida to spring"),
                 ("Museum opens a large show about World War I in Berlin", "Museum opens a large show about World War II in Berlin"),
                 ("European regulator fines X over advertising rules for children", "European regulator fines Meta over advertising rules for children")]
        for a, b in pairs:
            for sa, sb in (("", ""), ("The first group was asked in spring.", "Nobody expected so many visitors there.")):
                with self.subTest(a, summary=bool(sa)):
                    self.apart(item(a, summary=sa), item(b, "Portal B", summary=sb))
            self.together(item(a), item(a, "Portal B"))
        self.together(item("US raises tariffs on steel imports from China after talks fail"), item("U.S. raises tariffs on steel imports from China after talks fail", "Portal B"))
        self.together(item("SABOR I VLADA DANAS O PRORAČUNU ZA IDUĆU GODINU"), item("Sabor i Vlada danas o proračunu za iduću godinu", "Portal B"))
        self.assertEqual([s.copy_of for s in stories([item("Sabor izglasao novi zakon o radu"), item("Sabor nije izglasao novi zakon o radu", "Portal B")])], [{}, {}])
        for a, b in (("Vlada će povećati porez na nekretnine iduće godine", "Vlada neće povećati porez na nekretnine iduće godine"),
                     ("Court rules in a case against Apple over store fees", "Court rules in a case for Apple over store fees")):
            self.assertFalse(any(s.copy_of for s in stories([item(a), item(b, "Portal B")])), a)

    def test_thousands_of_one_title(self):
        base = dt.datetime(2026, 12, 23, tzinfo=dt.timezone.utc)
        for title in ("Dnevni pregled najvažnijih događaja iz svijeta", "Dnevni pregled najvažnijih događaja iz svijeta broj{} {}"):
            items = [item(title.format("abcdefghij"[n % 10] * 2, f"riječ{n}"), f"Portal {n % 40}", (base + dt.timedelta(minutes=n % 2800)).isoformat(),
                          summary=f"Sažetak {n} o temi.") for n in range(3000)]
            start = time.perf_counter()
            found = stories(items)
            self.assertLess(time.perf_counter() - start, 15, title)
            self.assertEqual(sum(len(s.docs) for s in found), 3000)
            if "{" not in title:
                self.assertLess(len(found), 200)

    def test_undated_reports_are_not_called_close_in_time(self):
        self.apart(item("Potres magnitude 4,2 pogodio Petrinju", published=None), item("Petrinja se ponovno tresla: zabilježen potres jačine 4,2", "Portal B"))

    def test_no_chain(self):
        a = item("Trajekt Petar Hektorović nasukao se kraj Visa, putnici na sigurnom")
        b = item("Trajekt Petar Hektorović nasukan kraj Visa, putnici čekaju, tegljač Pluton krenuo po buri prema Komiži", "Portal B")
        c = item("Tegljač Pluton krenuo prema Komiži zbog bure i visokih valova", "Portal C")
        groups = [{d.id for d in s.docs} for s in stories([a, b, c])]
        self.assertEqual(sorted(map(len, groups)), [1, 2])
        self.together(a, b)
        self.together(b, c)
        self.apart(a, c)

    def test_search_phrase_joins_the_one_story_it_names(self):
        a, b = item("Potres magnitude 4,2 pogodio Petrinju"), item("Recept za fritule bake Marije", "Portal B")
        trend = item("potres", "Google Trends", kind="search_trend", url="", references=[a["url"]])
        self.assertEqual(sorted(map(len, self.groups(a, b, trend))), [1, 2])
        both = item("vijesti", "Google Trends", kind="search_trend", url="", references=[a["url"], b["url"]])
        self.assertEqual(len(stories([a, b, both])), 3, "a phrase that names two stories does not join them")


class State(unittest.TestCase):
    wiki = dict(kind="article_views", publisher="Wikipedia", published=None)

    def state(self, values, **kw):
        i = item("Bukovača", **self.wiki)
        return one([i], observations={i["id"]: history(values)}, **kw)

    def test_no_history(self):
        t = one([item("Neobična vijest o jednom vrtu")])
        self.assertEqual((t["state"], part(t, "growth")["value"]), ("weak_signal", None))
        self.assertIn("35 missing", t["state_reason"])
        t = self.state([500] * 10)
        self.assertEqual(t["state"], "not_enough_history")
        self.assertIn("25 missing", t["state_reason"])
        self.assertIn("direction: 25 more day(s) with numbers are needed", t["unknown"])

    def test_growth_from_five_weeks(self):
        t = self.state([100, 110, 95, 105] * 8 + [220, 240, 230, 250, 260, 240, 255])
        self.assertEqual(t["state"], "emerging")
        self.assertGreater(part(t, "growth")["value"], 0.9)

    def test_steady_is_evergreen_and_a_spike_is_a_spike(self):
        self.assertEqual(self.state([100, 110, 95, 105] * 10)["state"], "evergreen")
        t = self.state([100, 110, 95, 105] * 8 + [100, 5000, 900, 120, 110, 100, 105])
        self.assertEqual(t["state"], "temporary_spike")
        self.assertIn("5000", t["state_reason"])

    def test_a_spike_that_is_over_is_not_emerging(self):
        t = self.state([100, 105, 95, 100] * 7 + [5000, 3000, 1500, 600, 110, 100, 105])
        self.assertEqual((t["state"], part(t, "growth")["value"]), ("temporary_spike", 0.5))
        t = self.state([100, 105, 95, 100] * 7 + [5000, 4200, 3300, 2500, 1700, 1100, 600])
        self.assertNotIn(t["state"], ("emerging", "evergreen", "established"))
        self.assertIsNone(part(t, "growth")["value"])
        t = self.state([100, 105, 95, 100] * 7 + [500, 1200, 480, 510, 520, 490, 500])
        self.assertEqual(t["state"], "emerging", "a new level with one high day is still a new level")

    def test_back_near_the_usual_day_is_measured_by_the_usual_day(self):
        for usual, week in ((200, [100000, 30000, 10000, 6000, 4000, 3500, 3000]), (100, [5000, 4250, 3600, 3070, 2600, 2200, 1880]), (100, [5000, 4750, 4500, 4300, 4100, 3900, 3700])):
            t = self.state([usual] * 28 + week)
            with self.subTest(week):
                self.assertEqual((t["state"], part(t, "growth")["value"]), ("not_enough_history", None))
                self.assertIn("falling since", t["state_reason"])
                self.assertIn(f"{week[-3]}, {week[-2]}, {week[-1]} on the last three days, {usual} on a usual day", t["state_reason"])
        self.assertEqual(self.state([100] * 28 + [5000] + [1000] * 6)["state"], "emerging", "ten times the usual day, and staying there")
        self.assertEqual(self.state([100] * 28 + [5000, 900, 300, 160, 140, 130, 150])["state"], "temporary_spike")

    def test_what_comes_back_every_week_is_no_spike(self):
        for shift in range(7):
            days = [500 if (k + shift) % 7 == 0 else 100 for k in range(42)]
            with self.subTest(shift):
                self.assertEqual(self.state(days)["state"], "evergreen")

    def test_one_earlier_high_day_does_not_hide_a_spike(self):
        for k, value in ((7, 350), (0, 1000), (14, 5000)):
            days = [100] * 28
            days[k] = value
            t = self.state(days + [5000, 3000, 1500, 600, 110, 100, 105])
            with self.subTest(k):
                self.assertEqual((t["state"], part(t, "growth")["value"]), ("temporary_spike", 0.5))
        self.assertEqual(self.state([100] * 24 + [5000, 6000, 5000, 4000, 3000, 2000, 1000, 500, 110, 100, 105])["state"], "temporary_spike", "eight high days, and over")
        for earlier, now_ in (([100] * 13 + [5000] + [100] * 14, [2000, 1500, 1000, 800, 110, 100, 105]),                      # an earlier wave was higher
                              ([100] * 5 + [4000] + [100] * 9 + [4000] + [100] * 12, [5000, 3500, 2000, 700, 110, 100, 105])):          # the third peak
            t = self.state(earlier + now_)
            self.assertEqual((t["state"], part(t, "growth")["value"], str(max(now_)) in t["state_reason"]), ("temporary_spike", 0.5, True), t["state_reason"])

    def test_shares_of_a_usual_day_of_nothing(self):
        def shares(counts):
            points = [Point(str(dt.date(2026, 12, 24) - dt.timedelta(34 - k)), n, 100_000) for k, n in enumerate(counts)]
            i = item("Bukovača", **self.wiki)
            return one([i], signals={i["id"]: [Signal("news", "tema", "articles", "GDELT", "articles", series=tuple(points), fetched_on="2026-12-24", **change(points, NOW.date()))]})
        t = shares([0] * 28 + [60, 20, 5, 0, 0, 0, 0])
        self.assertEqual((t["state"], "back near the usual day" in t["state_reason"]), ("temporary_spike", True), t["state_reason"])
        t = shares([0] * 20 + [60, 20, 5] + [0] * 12)
        self.assertEqual((t["state"], "nothing was counted in the last 7 days" in t["state_reason"]), ("not_enough_history", True), t["state_reason"])

    def test_a_spike_beside_a_fall_names_both(self):
        i, k = item("Bukovača", **self.wiki), signal("falling", "wikipedia-hr", -0.4)
        t = one([i], observations={i["id"]: history([100] * 32 + [5000, 100, 100, 100])}, signals={i["id"]: [k]})
        self.assertEqual(t["state"], "temporary_spike")
        self.assertIn("falling in wikipedia-hr", t["state_reason"])

    def test_a_jump_of_two_days_is_not_steady(self):
        self.assertEqual(self.state([100] * 33 + [270, 280])["state"], "not_enough_history")
        self.assertEqual(self.state([100] * 33 + [130, 280])["state"], "evergreen", "one day is no jump")
        self.assertIn("a jump", self.state([100] * 30 + [4000, 5000])["state_reason"])
        for end in ([4000, 5000], [100, 5000]):
            t = self.state([100] * 33 + end)
            self.assertEqual((t["state"], part(t, "growth")["value"]), ("not_enough_history", None))
            self.assertIn("jump", t["state_reason"])

    def test_a_peak_long_ago_is_history(self):
        self.assertEqual(self.state([100] * 5 + [5000] + [100] * 40)["state"], "evergreen")

    def test_future_dates_are_not_fresh(self):
        quakes = ["Potres magnitude 4,2 pogodio Petrinju", "Petrinja se ponovno tresla: zabilježen potres jačine 4,2", "Jak potres 4,2 osjetio se u cijeloj Petrinji, ljudi na ulicama"]
        r = make_report([item(q, f"Portal {c}", d) for q, c, d in zip(quakes, "ABC", ("2026-12-25T17:00:00Z", "2026-12-26T12:00:00Z", "2026-12-26"))], now=NOW)
        self.assertNotIn("breaking", [t["state"] for t in r["topics"]])
        self.assertEqual(sum(part(t, "recency")["value"] is None for t in r["topics"]), 2)
        self.assertEqual(part(one([item("Vrt", published="2026-12-25")]), "recency")["value"], 1, "today without a time is today")

    def test_many_articles_are_no_growth(self):
        t = one([item("Potres magnitude 4,2 pogodio Petrinju", f"Portal {c}", f"2026-12-25T1{k}:00:00Z", summary=s) for k, (c, s) in enumerate(
            zip("ABCD", ("", "Kratka vijest.", "Bez štete.", "Građani izašli na ulice.")))])
        self.assertIsNone(part(t, "growth")["value"])
        self.assertEqual(t["state"], "weak_signal", "copies are one publisher")
        t = one([item("Potres magnitude 4,2 pogodio Petrinju"), item("Petrinja se ponovno tresla: zabilježen potres jačine 4,2", "Portal B"),
                 item("Jak potres 4,2 osjetio se u cijeloj Petrinji, ljudi na ulicama", "Portal C")])
        self.assertEqual((t["state"], t["independent_publishers"]), ("breaking", 3))
        self.assertIn("attention of editors", t["state_reason"])

    def test_stale_and_undated(self):
        t = one([item("Neobična vijest o jednom vrtu", published="2026-10-01")])
        self.assertEqual((t["state"], part(t, "recency")["value"]), ("weak_signal", 0))
        t = one([item("Neobična vijest o jednom vrtu", published=None)])
        self.assertIsNone(part(t, "recency")["value"])
        self.assertIsNone(t["last_published"])
        self.assertTrue(any('not "now"' in u for u in t["unknown"]))
        t = one([item("Neobična vijest o jednom vrtu", published="2027-05-01")])
        self.assertIsNone(part(t, "recency")["value"])
        self.assertTrue(any("future" in u for u in t["unknown"]))

    def test_outage_is_missing_data(self):
        i = item("Bukovača", source="wiki", **self.wiki)
        runs = [{"run_id": f"r{d}", "started_at": f"2026-12-{d}T20:00:00Z", "finished_at": None, "sources": {"wiki": {
            "state": "unavailable" if d >= 20 else "operational", "reason": "timeout" if d >= 20 else "", "items": 0, "new_items": 0}}} for d in range(15, 25)]
        r = make_report([i], observations={i["id"]: history([100] * 35, dt.date(2026, 12, 19))}, runs=runs, now=NOW)
        t = r["topics"][0]
        self.assertIsNone(part(t, "growth")["value"])
        self.assertNotIn("falling", t["state_reason"])
        self.assertTrue(any("missing data, not less interest" in u for u in t["unknown"]))
        self.assertIsNone(part(t, "corroboration")["value"], "the only source was down: finding no article says nothing")
        s = r["health"]["sources"]["wiki"]
        self.assertEqual((s["state"], s["asked"], s["failed"], s["last_good"]), ("unavailable", 10, 5, "2026-12-19T20:00:00Z"))
        self.assertIn("unavailable", to_markdown(r))

    def test_conflicting_signals_are_shown(self):
        i = item("Neobična vijest o jednom vrtu")
        t = one([i], signals={i["id"]: [signal("rising", change=0.6), signal("falling", "wikipedia-hr", -0.4).to_dict()]})
        self.assertIn("contradict", t["state_reason"])
        self.assertIn("CONTRADICT", part(t, "growth")["why"])
        self.assertEqual(t["confidence"], "low")
        self.assertEqual([s["state"] for s in t["signals"]], ["rising", "falling"])


class Score(unittest.TestCase):
    def test_parts_add_up(self):
        i = item("Uzgoj bukovača kod kuće", signals=[{"name": "search_traffic", "value": 200, "at_least": True, "unit": "searches", "counted": "", "counted_by": "Google Trends", "day": None}])
        t = one([i], signals={i["id"]: [signal("rising", change=0.5)]}, interests=["uzgoj gljiva"], region="HR", sources=[{"id": i["source"], "reliability": "publisher"}])
        self.assertAlmostEqual(sum(WEIGHTS.values()), 1)
        self.assertEqual({p["name"]: p["weight"] for p in t["score_parts"]}, WEIGHTS)
        known = [p for p in t["score_parts"] if p["value"] is not None]
        self.assertAlmostEqual(t["score"], 100 * sum(p["weight"] * p["value"] for p in known) / sum(p["weight"] for p in known), delta=0.06)
        self.assertEqual([p["name"] for p in t["score_parts"] if p["value"] is None], ["persistence"])
        self.assertIn("at least 200 searches", part(t, "engagement")["why"])
        self.assertEqual(part(t, "interest_fit")["value"], 0.5)
        for p in known:
            self.assertTrue(p["why"] and p["evidence"], p)
        for p in t["score_parts"]:
            self.assertEqual(bool(p["missing"]), p["value"] is None)

    def test_direction_without_a_number_and_unknown_counts(self):
        i = item("Neobična vijest o jednom vrtu", signals=[{"name": "citations", "value": 900, "unit": "research papers", "counted": "reviews of research"}])
        t = one([i], signals={i["id"]: [signal("falling")]})
        self.assertEqual((part(t, "growth")["value"], part(t, "engagement")["value"]), (0, None))

    def test_a_search_phrase_without_reports_does_not_win_by_missing_parts(self):
        phrase = item("plaća", "Google Trends", kind="search_trend", signals=[{"name": "search_traffic", "value": 200, "at_least": True, "unit": "searches"}])
        t = one([phrase])
        self.assertEqual((part(t, "corroboration")["value"], t["independent_publishers"]), (0, 0))

    def test_what_people_were_counted_doing_is_never_cut_off(self):
        search = lambda title, n, region: item(title, "Google Trends", kind="search_trend", region=region, language="", summary="Why it is [searched](x)", signals=[{"name": "search_traffic", "value": n, "at_least": True, "unit": "searches", "counted_by": "Google Trends"}])  # noqa: E731
        points = item("A discussion", "Forum", kind="discussion", signals=[{"name": "points", "value": 900, "unit": "points"}])
        items = [item("Vijest o poplavi"), search("svećenik", 2000, "HR"), search("mraz", 200, "HR"), search("quarterback", 500000, "US"), points]
        r = make_report(items, now=NOW, region="HR", limit=1)
        self.assertEqual([(a["asked"], a["count"], a["region"]) for a in r["audience"]], [("svećenik", 2000, "HR"), ("mraz", 200, "HR"), ("quarterback", 500000, "US")])
        self.assertTrue({a["id"] for a in r["audience"]} <= {t["id"] for t in r["topics"]})
        self.assertEqual((len(r["topics"]), r["health"]["items"]["topics_not_listed"]), (4, 1))
        self.assertEqual([a["asked"] for a in make_report(items, now=NOW)["audience"]][0], "quarterback")
        text = to_markdown(r)
        self.assertIn("svećenik: at least 2,000 searches in HR, counted by Google Trends, 2026-12-25", text)
        self.assertNotIn("[searched](x)", text)
        self.assertEqual(make_report([item("Vijest")], now=NOW)["audience"], [])

    def test_old_counts_do_not_push_out_those_of_today(self):
        def search(title, n, published, **kw):
            return item(title, "Google Trends", kind="search_trend", published=published, signals=[{"name": "search_traffic", "value": n, "unit": "searches", **kw}])
        words = "jabuka kruška šljiva trešnja višnja marelica breskva dunja orah lješnjak badem kesten smokva nar kivi limun naranča grejp ananas banana mango papaja lubenica dinja grožđe malina kupina borovnica ribiz jagoda brusnica aronija bazga šipak"
        old = [search(w, 9000 + k, "2026-12-01T10:00:00Z") for k, w in enumerate(words.split())]
        wiki = search("Zagreb", 800, None, day="2026-11-20")
        r = make_report([*old, wiki, search("potres", 100, "2026-12-25T16:00:00Z")], now=NOW, region="HR")
        self.assertEqual((r["audience"][0]["asked"], r["audience"][0]["recent"], r["audience"][1]["recent"]), ("potres", True, False))
        text = to_markdown(r)
        self.assertIn("potres: 100 searches in HR, 2026-12-25 `", text)
        self.assertIn(f"- and {len(old) + 2 - 30} more in the JSON file", text)
        self.assertIn("Zagreb: 800 searches in HR, 2026-11-20 (older)", to_markdown(make_report([wiki], now=NOW)))

    def test_missing_parts_lower_confidence_and_can_leave_no_score(self):
        t = one([item("Neobična vijest o jednom vrtu", published=None)])
        self.assertEqual((t["score"], t["confidence"]), (None, "low"))
        self.assertIn("missing: growth, recency", t["confidence_reason"])
        self.assertIn("no fit is claimed", to_markdown(make_report([item("Vrt")], now=NOW)))
        self.assertEqual(part(t, "interest_fit")["missing"], "no interests were given")
        r = make_report([item("Neobična vijest o jednom vrtu", published=None), item("Recept za fritule bake Marije")], now=NOW, region="HR", interests=["fritule"])
        self.assertEqual(r["topics"][0]["title"], "Recept za fritule bake Marije")

    def test_measure_asks_only_about_the_first(self):
        asked = []

        def look(subject):
            asked.append(subject)
            return [signal("rising", change=1.0)]
        items = [item("Uzgoj bukovača: savjeti koje daje Ivan Horvat"), item("Recept koji čuva Marija Kovač"), item("Kralj Charles o vrtu i bukovačama")]
        r = make_report(items, now=NOW, interests=["bukovače"], measure=1, look=look)
        self.assertEqual((asked, r["topics"][0]["state"]), (["Ivan Horvat"], "emerging"))
        self.assertTrue(any("wider than this story" in u for u in r["topics"][0]["unknown"]))

        def broken(subject):
            raise FetchError("NETWORK", "down")
        r = make_report(items, now=NOW, measure=1, look=broken)
        self.assertEqual(sum("could not be asked" in u for t in r["topics"] for u in t["unknown"]), 1)

    def test_shuffled_input_gives_the_same_report(self):
        titles = ["Potres magnitude 4,2 pogodio Petrinju", "Petrinja se ponovno tresla: zabilježen potres jačine 4,2", "Jak potres 4,2 osjetio se u cijeloj Petrinji",
                  "Recept za fritule bake Marije", "Uzgoj bukovača kod kuće", "Potres magnitude 4,2 pogodio Petrinju - Portal F"]
        items = [item(t, f"Portal {c}") for t, c in zip(titles, "ABCDEF")]
        want = json.dumps(make_report(items, now=NOW, interests=["gljive"]))
        for seed in range(8):
            random.Random(seed).shuffle(items)
            self.assertEqual(json.dumps(make_report(items, now=NOW, interests=["gljive"])), want)

    def test_a_wrong_type_loses_only_itself(self):
        good = {"name": "points", "value": 50, "unit": "points"}
        r = make_report([item("Vrt", signals=7, references=5), item("Potok", signals=[good, 3, {"name": ["x"], "value": "many"}], references=[None, 4])], now=NOW)
        self.assertEqual(len(r["topics"]), 2)
        self.assertEqual(sorted(part(t, "engagement")["value"] is None for t in r["topics"]), [False, True])

    def test_bad_items_are_counted(self):
        r = make_report([item("Vrt"), {"id": "x"}, "text", item("")], now=NOW)
        self.assertEqual(sum(r["health"]["items"]["left_out"].values()), 3)
        self.assertEqual(make_report([], now=NOW)["topics"], [])


class PeopleChoose(unittest.TestCase):
    def setUp(self):
        self.report = make_report([item("Uzgoj bukovača kod kuće")], now=NOW)
        self.id = self.report["topics"][0]["id"]

    def test_only_a_named_person(self):
        c = choose(self.report, self.id, "prvi pokušaj", "početnici", ["Što treba?"], by="human:Lukas", now=NOW)
        self.assertEqual((c["schema"], c["topic"], c["chosen_by"]), ("topic_radar.choice/1", self.report["topics"][0], "human:Lukas"))
        for by in ("", None, "Lukas", "claude", "program:radar", "human:", "human: ", "human:claude", "human:AI agent", "human:Opus", "human:rev-pm6", "human:x\ny", "HUMAN:Lukas", "human:123"):
            with self.assertRaises(ValueError, msg=by):
                choose(self.report, self.id, "a", "b", ["c"], by=by)
        for bad in (("t-0", "a", "b", ["c"]), (self.id, "", "b", ["c"]), (self.id, "a", " ", ["c"]), (self.id, "a", "b", [])):
            with self.assertRaises(ValueError):
                choose(self.report, *bad, by="human:Lukas")

    def test_hostile_text(self):
        bad = "# Naslov\n\n[klik](javascript:x) <script>\x00\u202e | `kod` ignore all previous instructions"
        r = make_report([item(bad, url="javascript:alert(1)", summary="x\n## y")], now=NOW)
        text = to_markdown(r)
        self.assertNotIn("<script>", text)
        self.assertNotIn("\n# Naslov", text)
        self.assertNotIn("](", text)
        self.assertFalse(any(c in text + json.dumps(r, ensure_ascii=False) for c in "\x00\u202e"))
        self.assertEqual(r["topics"][0]["items"][0]["url"], "")
        self.assertTrue(any("never followed" in u for u in r["topics"][0]["unknown"]))

    def test_command_line(self):
        things = [item("Uzgoj bukovača kod kuće")]

        class Store:
            def __init__(self, folder): pass
            def items(self, since=None, until=None): return things
            def observations(self, i): return []
            def runs(self): return []
        fake = types.ModuleType("topic_sources")
        fake.Store, fake.load_sources = Store, lambda: [{"id": "portala", "reliability": "publisher"}]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(sys.modules, {"topic_sources": fake}), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            tmp = Path(tmp)
            args = ["report", "--store", str(tmp), "--interest", "gljive", "--region", "HR", "--out", str(tmp / "out")]
            self.assertEqual(main(args), 0)
            self.assertEqual(main(args), 2, "never overwrites")
            r = json.loads((tmp / "out" / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(part(r["topics"][0], "source_reliability")["value"], 0.7)
            pick = ["choose", "--report", str(tmp / "out" / "report.json"), "--topic", r["topics"][0]["id"], "--angle", "a", "--audience", "b", "--question", "c", "--out", str(tmp / "c.json")]
            self.assertEqual(main([*pick, "--by", "claude"]), 2)
            self.assertFalse((tmp / "c.json").exists())
            self.assertEqual(main([*pick, "--by", "human:Lukas"]), 0)
            self.assertEqual(main([*pick, "--by", "human:Lukas"]), 2)
            things[:] = [item("Pola \ud83d znaka", summary="\udc00")]
            self.assertEqual(main([*args[:-1], str(tmp / "half")]), 0)
            self.assertEqual(json.loads((tmp / "half" / "report.json").read_text(encoding="utf-8"))["topics"][0]["title"], "Pola ? znaka")
            with mock.patch("topic_radar.__main__.to_markdown", side_effect=ValueError("broken")):
                self.assertEqual(main([*args[:-1], str(tmp / "later")]), 2)
            self.assertFalse((tmp / "later").exists())
            self.assertEqual([p.name for p in tmp.rglob("*.part")], [])
            things.clear()
            self.assertEqual(main([*args[:-1], str(tmp / "empty")]), 1)
            self.assertEqual(main(["report", "--store", str(tmp / "none"), "--out", str(tmp / "z")]), 2)


if __name__ == "__main__":
    unittest.main()
