"""Which items tell the same story. Words, names, numbers, places and dates are compared; nothing here understands a text.

Three steps, each strict, because a wrong join invents agreement between publishers: the same address, then copies of one text, then
different reports of one event. In the last step EVERY pair of a topic must fit, so A and C are never joined only because both fit B."""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import combinations
from typing import Iterable, Mapping, Sequence
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from source_reading.statements import _NEGATION, stems

CLOSE = dt.timedelta(days=3)            # PROPOSED, like every number here: two reports of one event are published this close together
FOLLOW_UP = dt.timedelta(days=1)
AGAIN = dt.timedelta(hours=16)          # one publisher uses one title again after so long: a daily column
COPY_TITLE, COPY_TEXT = 0.8, 0.85       # share of words two texts have in common to count as one text
MIN_SHARED, MIN_TITLE_SHARE = 3, 0.5    # rare words two reports share, and the part of the shorter title found in the other report
MIN_BACKGROUND = 5                      # the same when every shared word comes back week after week
PATTERN = 0.55                          # so much of the longer title in the same order in the other, and each with a word of its own: one headline, two events
MIN_REWORDED = 4                        # rare words when no number is shared
OPEN_GROUPS = 10                        # groups of one title that a further item is compared with
RARE_COUNT, RARE_SHARE, RARE_MOST = 8, 0.02, 25      # a word in more items than this says what the subject is, not which event
SHARED_HOSTS = {"news.google.com", "news.ycombinator.com", "reddit.com", "old.reddit.com", "youtube.com", "trends.google.com", "medium.com"}
_TRACKING = re.compile(r"(?:utm_.*|at_.*|mc_[ce]id|fbclid|gclid|dclid|igshid|yclid|msclkid|cmpid|cmp|ocid|ref|ref_src|ref_url|source|src|smid|"
                       r"partner|spm|ns_.*|xtor|_ga|feature|rss|traffic_source)", re.I)
_TOKEN = re.compile(r"[^\W\d_]+\d+\w*|\d+(?:[.,:]\d+)*|[^\W\d_]+(?:['’][^\W\d_]+)?")
_YEAR = re.compile(r"(?:19|20)\d\d")
_PLACE = re.compile(r"(?<!\w)(?:u|kod|pri|pored|blizu|kraj|iz|in|at|near)\s+(?:(?:the|središtu|centru|gradu|općini)\s+)?([A-ZČĆŽŠĐ][^\W\d_]{2,})")
_MONTHS = ("siječnj veljač ožujk travnj svibnj lipnj srpnj kolovoz rujn listopad studen prosin januar februar mart april maj jun jul august septemb oktob novemb "
           "decemb january february march may june july october december").split()
_ORDINAL = re.compile(r"(?<![\w.,])(\d{1,3})(?:\.|st|nd|rd|th)\s+([^\W\d_]{3,})")                     # "15. kolo", "12. prosinca", "3rd round"
_NUMBERED = re.compile(r"(?<!\w)([A-Z][a-z]{2,}|[a-z]+[A-Z][A-Za-z]*|kolo|epizoda|sezona|round|episode|season|part|day|week|version)"
                       r"\s+(\d{1,3}(?:[.,]\d+)*)(?![\w%]|\.\d)")
_MAGNITUDE = re.compile(r"(?<!\w)(?:magnitud\w*|jačin\w*|jakosti)\s+(?:of\s+|od\s+)?(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)[- ]magnitude", re.I)
_LETTER = re.compile(r"(?<!\w)(?<!\w['’])([^\W\d_]{2,})\s+([A-Z]|\d{1,2})(?!\w|['’]\w|[.,:]\d)")              # "hepatitis B", "Formula E", "Model 3"
_SMALL = set("a i o u s k e sa za na po do od iz uz je se su ne li da ni te bi mi ti vi in at on of to by is as it an or be he we my no so up if".split())
_NOT = re.compile(r"(?<!\w)(?:ne[ćc]\w{1,3}|protiv|against)(?!\w)", re.I)          # besides those of source_reading: "neće", "Court rules against Apple"
_INITIALS = re.compile(r"(?<!\w)([A-Z])\.\s?([A-Z])\.")                       # "U.S."
_AGE = re.compile(r"(?<![\w.,])(\d{1,3})(?:-year-old|[- ]godišnj\w*)", re.I)
# Words of any news text. They never help to join two stories.
_COMMON_TEXT = """objavio objavila objavljeno rekao rekla kaže kazao izjavio najavio nakon prije danas jučer sutra tijekom godine godina godinu dana dan
tjedan mjesec novi nova novo nove
prvi prva prvo drugi veliki velika velike više manje najviše najbolji jedan dva tri ljudi čovjek video foto uživo vijesti vijest hrvatska hrvatski
hrvatskoj svijet još već opet ponovno zbog prema
moglo može mogu evo ovo ima imaju jako dobro puno milijuna tisuća eura euro posto pogledajte doznajte otkrio otkrila stigao stigla poznato
announces announced says said new news year years day days week weeks month after before today yesterday first last world people best top
biggest live update updates report reports reported
million billion percent just now watch video photos review reveals revealed launches launch how why what ever one two three make makes making
get gets show shows time way back"""


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D")) if not unicodedata.combining(c))


def folded_stems(text: str) -> set[str]:
    """`stems` of source_reading, without diacritics: portals leave them out."""
    return {_fold(s) for s in stems(text)}


@lru_cache(maxsize=100_000)
def _stem(word: str) -> str:
    return next(iter(folded_stems(word)), "")


_COMMON = folded_stems(_COMMON_TEXT)
_MONTH_STEMS = {_fold(m) for m in _MONTHS}


def clean_address(url: str) -> str:
    """What makes two addresses the same page: no scheme, no www, no fragment, no tracking parameters, no last slash. "" when it is no web address."""
    try:
        p = urlsplit(url.strip())
        host = (p.hostname or "").lower().rstrip(".")
        port = f":{p.port}" if p.port not in (None, 80, 443) else ""
    except ValueError:
        return ""
    if p.scheme.lower() not in ("http", "https") or not host:
        return ""
    query = urlencode(sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not _TRACKING.fullmatch(k)))
    path = unquote(re.sub(r"/(?:amp|index\.html?)/?$", "", p.path)).rstrip("/")
    return re.sub(r"^(?:www|m|amp)\.", "", host) + port + path + (f"?{query}" if query else "")


def when(text: object) -> dt.datetime | None:
    """A time with zone. A bare date is that day at noon UTC. None for anything else."""
    if not isinstance(text, str):
        return None
    try:
        if len(text) == 10:
            return dt.datetime.combine(dt.date.fromisoformat(text), dt.time(12), dt.timezone.utc)
        t = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


@dataclass
class Doc:
    """What is compared of one item."""
    item: Mapping
    address: str
    at: dt.datetime | None
    title: set[str]
    words: set[str]                                       # title and summary
    names: set[str]
    numbers: set[str]
    next_to: set[tuple[str, str]]                         # names that follow each other: "Luka Modrić" is one name
    places: set[str]
    numbered: dict[str, set[str]] = field(default_factory=dict)          # "kol" -> {"15"}
    summary: set[str] = field(default_factory=set)
    said: set[str] = field(default_factory=set)           # `short` of title and summary
    order: tuple[str, ...] = ()                           # the words of the title as they follow each other
    figures: set[str] = field(default_factory=set)        # everything with a digit in the title, years too: "4.2", "s26", "2026"
    letters: dict[str, set[str]] = field(default_factory=dict)            # "hepatitis" -> {"B"}: single signs that name another thing
    short: set[str] = field(default_factory=set)          # words of one or two letters in the title that name something: "eu", "uk", "ii"; `title` has none of them
    plain: str = ""                                       # the whole title in small letters, without signs

    @property
    def id(self) -> str:
        return self.item["id"]


def without_publisher(title: str, publisher: str) -> str:
    """"Title - Index.hr" is how an aggregator writes it."""
    m = re.fullmatch(r"(.{10,}?)\s+[-–—|]\s+([^-–—|]{2,40})", title)
    return m[1] if m and publisher and (_fold(m[2]).lower() in _fold(publisher).lower() or _fold(publisher).lower() in _fold(m[2]).lower()) else title


def short_words(text: str, only_capitals: bool = False) -> set[str]:
    """Words of one or two letters that name something. In capitals also "I" and "A", unless everything is in capitals or it is the first word."""
    text = _INITIALS.sub(r"\1\2", text).strip()
    return {_fold(t).lower() for m in _TOKEN.finditer(text) if (t := m.group()).isalpha() and len(t) < 3 and (t.isupper() or not only_capitals)
            and (_fold(t).lower() not in _SMALL or t.isupper() and not text.isupper() and m.start())}


def read(item: Mapping) -> Doc:
    title = without_publisher(item["title"], item.get("publisher") or "")
    summary = item.get("summary") or ""
    names, numbers, next_to, found = set(), set(), set(), {}
    for part, text in (("title", title), ("summary", summary)):
        tokens = list(_TOKEN.finditer(text))
        long = [m.group() for m in tokens if m.group().isalpha() and len(m.group()) > 3]
        headline = len(long) > 1 and sum(w[0].isupper() for w in long) > 0.6 * len(long)              # "Every Word Is Large": nothing is known about names
        words, previous, at = [], None, None
        for m in tokens:
            t = m.group()
            first = at is None or bool(re.search(r"[.!?:\"„“»«]", text[at:m.start()]))
            at = m.end()
            if any(c.isdigit() for c in t):
                t = _fold(t).lower().replace(",", ".")
                if not _YEAR.fullmatch(t) and (len(t) > 1):
                    numbers.add(t)
                    words.append(t)
                previous = None
                continue
            stem = _stem(t)
            if not stem:
                previous = None
                continue
            words.append(stem)
            is_name = t[0].isupper() and not headline and not first and stem not in _MONTH_STEMS
            if is_name:
                names.add(stem)
                if previous:
                    next_to.add((previous, stem))
            previous = stem if is_name or (first and t[0].isupper()) else None
        found[part] = set(words)
        if part == "title":
            order = tuple(words)
    places = {s for text in (title, summary) for m in _PLACE.finditer(text) for s in folded_stems(m[1])} - _MONTH_STEMS
    in_title = {s for m in _PLACE.finditer(title) for s in folded_stems(m[1])} - _MONTH_STEMS
    numbered = defaultdict(set)
    for text in (title, summary):
        for m in _ORDINAL.finditer(text):
            for s in folded_stems(m[2]):
                numbered[s].add(m[1])
        for m in _NUMBERED.finditer(text):
            for s in folded_stems(m[1]) or {m[1].lower()}:
                numbered[s].add(m[2].replace(",", "."))
        for m in _MAGNITUDE.finditer(text):
            numbered["magnitude"].add((m[1] or m[2]).replace(",", "."))
        for m in _AGE.finditer(text):
            numbered["age"].add(m[1])
    letters = defaultdict(set)
    for m in _LETTER.finditer(title):
        letters[_stem(m[1]) or _fold(m[1]).lower()].add(m[2])
    lower = [_fold(m.group()).lower().replace(",", ".") for m in _TOKEN.finditer(title)]
    return Doc(item, clean_address(item.get("url") or ""), when(item.get("published")), found["title"], found["title"] | found["summary"], names,
               numbers, next_to, in_title or places, dict(numbered), found["summary"], short_words(title) | short_words(summary, only_capitals=True), order,
               {t for t in lower if any(c.isdigit() for c in t)}, dict(letters), short_words(title), " ".join(lower))


def _share(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def apart(a: Doc, b: Doc) -> str:
    """Why two items cannot be the same event, whatever words they share. "" when nothing speaks against it."""
    if a.at and b.at and abs(a.at - b.at) > CLOSE:
        return "published too far apart"
    if a.places and b.places and not a.places & b.words and not b.places & a.words:
        return "other places"
    if a.figures - b.figures and b.figures - a.figures:
        return "other numbers in the title"
    for word in sorted(a.numbered.keys() & b.numbered.keys()):
        if not a.numbered[word] & b.numbered[word]:
            return f"another number of the same thing ({word})"
    for word in sorted(a.letters.keys() & b.letters.keys()):
        if not a.letters[word] & b.letters[word]:
            return f"another letter or number after the same word ({word})"
    return ""


def order_shared(a: Sequence[str], b: Sequence[str]) -> float:
    """The part of the longer title that stands in the other one in the same order. "Price of gold at a record", "Price of silver at a record": 0.75."""
    row = [0] * (len(b) + 1)
    for x in a:
        before = 0
        for k, y in enumerate(b, 1):
            before, row[k] = row[k], before + 1 if x == y else max(row[k], row[k - 1])
    return row[-1] / max(len(a), len(b)) if a and b else 0.0


def is_pattern(a: Doc, b: Doc) -> bool:
    """One headline with another word in it: lung and breast cancer, gold and silver, Zadar and Pula."""
    mine, other = a.title | a.short | a.figures, b.title | b.short | b.figures
    return bool(mine - other) and bool(other - mine) and order_shared(a.order, b.order) >= PATTERN


def _denies(d: Doc) -> bool:
    return bool(_NEGATION.search(d.item["title"]) or _NOT.search(d.item["title"]))


def why_copy(a: Doc, b: Doc) -> str:
    """Why two items are one text, "" when they are not. In doubt they are not: another number or another word is another story."""
    if apart(a, b) or a.numbers ^ b.numbers and (a.title ^ b.title) & (a.numbers | b.numbers):
        return ""
    alike = _share(a.summary, b.summary)
    if a.at and b.at and abs(a.at - b.at) > AGAIN and alike < COPY_TEXT and set(publishers([a])) & set(publishers([b])):
        return ""                                          # the horoscope of today and of yesterday
    if a.plain == b.plain and len(a.title) >= 4 and ((a.at and b.at) or (len(a.title) >= 6 and (not a.summary or not b.summary or alike > 0.5))):
        return "the same title"
    if is_pattern(a, b) or _denies(a) != _denies(b):
        return ""                                          # "izglasao" and "nije izglasao" are not one text
    one_in_other = a.title <= b.title or b.title <= a.title
    if min(len(a.title), len(b.title)) >= 5 and _share(a.title, b.title) >= COPY_TITLE and one_in_other and (not a.summary or not b.summary or alike > 0.5):
        return "nearly the same title" + (" and summary" if a.summary and b.summary else "")
    if min(len(a.summary), len(b.summary)) >= 12 and alike >= COPY_TEXT and a.title & b.title - _COMMON:
        both = a.summary & b.summary                       # a standing text ("follow us, install the app") says nothing of what the titles say
        told = [len((t := d.title - _COMMON) & both) for d in (a, b)]
        if all(n >= 2 and n >= len(d.title - _COMMON) / 2 for n, d in zip(told, (a, b))):
            return "nearly the same summary, and it says what both titles say"
    return ""


def same_event(a: Doc, b: Doc, rare_a: set[str], rare_b: set[str], background: set[str]) -> tuple[str, ...]:
    """The rare words two reports share when they are enough, else (). `rare_a`, `rare_b`: their words that few others of these days have; `background`: words
    that come back week after week, which alone ("NASA, Moon, Artemis") say what is spoken of and not what happened."""
    if not a.at or not b.at or apart(a, b):                # without both dates nobody can say that they are close in time
        return ()
    shared = rare_a & rare_b
    names, numbers = shared & (a.names | b.names), shared & (a.numbers | b.numbers)
    one_name = {pair for pair in a.next_to | b.next_to if shared.issuperset(pair)}
    count = len(shared) - min(len(one_name), max(0, len(names) - 1))
    if count < (MIN_SHARED if shared - background else MIN_BACKGROUND) or not (names or numbers) or not shared - names or not shared & a.title & b.title:
        return ()
    if is_pattern(a, b):                                   # then one report must tell what the other title says instead
        if not any((own := (x.title | x.short) - y.title - y.short - _COMMON) and own <= y.words | y.said for x, y in ((a, b), (b, a))):
            return ()
    elif count < MIN_REWORDED and not any(n[0].isdigit() for n in numbers):          # "S27" is a name, "4.2" is a fact
        return ()
    shorter = [len(shared & t) / len(t) for t in (a.title & rare_a, b.title & rare_b) if t]
    if not shorter or max(shorter) < MIN_TITLE_SHARE or min(shorter) < MIN_TITLE_SHARE / 2:
        return ()
    if abs(a.at - b.at) > FOLLOW_UP and set(publishers([a])) & set(publishers([b])) and min(shorter) < MIN_TITLE_SHARE:
        return ()                                          # one publisher, days later: more likely the next piece about the subject than the same news
    return tuple(sorted(shared))


def _groups(ids: Iterable[str], pairs: Iterable[tuple[str, str]], fits) -> list[list[str]]:
    """Join along `pairs`, strongest first, and only when every member of one group fits every member of the other."""
    group = {i: [i] for i in ids}
    for a, b in pairs:
        x, y = group[a], group[b]
        if x is not y and all(fits(i, j) for i in x for j in y):
            x.extend(y)
            for i in y:
                group[i] = x
    return list({id(g): g for g in group.values()}.values())


@dataclass
class Story:
    docs: list[Doc]                                       # the earliest first
    copy_of: dict[str, str]
    shared: tuple[str, ...]                               # rare words that joined different reports
    why: dict[str, str] = field(default_factory=dict)     # of every copy: why it is called one


def _earliest(d: Doc) -> tuple:
    kind = {"article": 0, "paper": 0}.get(d.item.get("kind"), 1)            # a discussion or a search phrase is not the original of a report
    return (kind, d.at is None, d.at or dt.datetime.max.replace(tzinfo=dt.timezone.utc), d.id)


def _same_titles(heads: Sequence[str], docs: Mapping[str, Doc]) -> tuple[dict[str, list[str]], dict[str, str]]:
    """Identical titles first, in one pass: each is compared with the earliest of its group and not with every other. (lead -> group, why)"""
    groups, why, open_ = {}, {}, defaultdict(list)
    for i in sorted(heads, key=lambda i: _earliest(docs[i])):
        for lead in open_[docs[i].plain][-OPEN_GROUPS:]:
            if reason := why_copy(docs[lead], docs[i]):
                groups[lead].append(i)
                why[i] = reason
                break
        else:
            groups[i] = [i]
            open_[docs[i].plain].append(i)
    return groups, why


def stories(items: Sequence[Mapping]) -> list[Story]:
    docs = {i["id"]: read(i) for i in sorted(items, key=lambda i: i["id"])}
    ids = sorted(docs)
    # 1. The same address. A discussion or a search phrase that names an article's address belongs to that article.
    unit = {i: i for i in ids}

    def root(i):
        while unit[i] != i:
            i = unit[i]
        return i
    at_address = defaultdict(list)
    for i in ids:
        if "/" in docs[i].address or "?" in docs[i].address:             # a front page is no story
            at_address[docs[i].address].append(i)
    for same in at_address.values():
        for i in same[1:]:
            unit[root(i)] = root(same[0])
    units = defaultdict(list)
    for i in ids:
        units[root(i)].append(i)
    head = {u: min(members, key=lambda i: _earliest(docs[i])) for u, members in units.items()}

    # 2. Copies of one text. Identical titles are one text from here on, so that a thousand of them cost no more than one.
    same_title, why = _same_titles(sorted(head.values()), docs)
    heads = sorted(same_title)
    shares, rare, background = _near(heads, docs)
    near = sorted(p for p, n in shares.items() if n >= 2)
    copies = {p: reason for p in near if (reason := why_copy(docs[p[0]], docs[p[1]]))}
    texts_of = _groups(heads, sorted(copies), lambda a, b: (min(a, b), max(a, b)) in copies)
    lead, members = {}, {}
    for g in texts_of:
        first = min(g, key=lambda x: _earliest(docs[x]))
        lead.update(dict.fromkeys(g, first))
        members[first] = [i for x in g for i in same_title[x]]
        why.update({x: copies[min(x, first), max(x, first)] for x in g if x != first})

    # 3. Reports of one event: groups of copies are compared by their strongest pair, and one pair that speaks against it is enough to keep them apart.
    found: dict[tuple[str, str], tuple[str, ...]] = {}
    for a, b in near:
        x, y = sorted((lead[a], lead[b]))
        if x != y:
            shared = same_event(docs[a], docs[b], rare[a], rare[b], background)
            if len(shared) > len(found.get((x, y), ())):
                found[x, y] = shared
    ends = {x: sorted(g, key=lambda i: _earliest(docs[i])) for x, g in members.items()}
    ends = {x: g if len(g) <= 2 * OPEN_GROUPS else g[:OPEN_GROUPS] + g[-OPEN_GROUPS:] for x, g in ends.items()}
    found = {(x, y): s for (x, y), s in found.items() if not any(apart(docs[a], docs[b]) for a in ends[x] for b in ends[y])}
    events = _groups(sorted(members), sorted(found, key=lambda p: (-len(found[p]), p)), lambda a, b: (min(a, b), max(a, b)) in found)

    of_head = {h: u for u, h in head.items()}
    named = _named_by(docs, at_address, root)
    out, story_of = {}, {}
    for g in events:
        copy_of, all_ids = {}, []
        for text in g:
            for h in members[text]:
                for i in units[of_head[h]]:
                    all_ids.append(i)
                    if i != text:
                        copy_of[i] = text
                    if i != h:
                        why[i] = "the same address"
        shared = tuple(sorted({w for p in combinations(sorted(g), 2) for w in found.get(p, ())}))
        story = Story([docs[i] for i in all_ids], copy_of, shared, {i: why[i] for i in copy_of})
        story_of.update(dict.fromkeys(all_ids, story))
        out[id(story)] = story
    # A search phrase names the articles it is about. It joins their topic when they are all one topic; the articles are not joined through it.
    for i, others in named.items():
        targets = {id(story_of[o]): story_of[o] for o in others if story_of[o] is not story_of[i]}
        mine = story_of[i]
        if len(targets) == 1 and len(mine.docs) == 1:
            target = next(iter(targets.values()))
            target.docs.append(mine.docs[0])
            story_of[i] = target
            del out[id(mine)]
    for story in out.values():
        story.docs.sort(key=_earliest)
    return sorted(out.values(), key=lambda s: s.docs[0].id)


def _near(heads: Sequence[str], docs: Mapping[str, Doc]) -> tuple[dict[tuple[str, str], int], dict[str, set[str]], set[str]]:
    """(how many rare words two items of near days share, the rare words of each, words that come back week after week). A word in many items of the
    same days is the subject and not the event; it makes no pairs, so the number of pairs grows with the number of words and not with its square."""
    holds: dict[str, list[str]] = defaultdict(list)
    day = {i: docs[i].at.date().toordinal() if docs[i].at else 0 for i in heads}
    for i in sorted(heads, key=lambda i: (day[i], i)):
        for w in docs[i].words - _COMMON:
            holds[w].append(i)
    all_days, span = sorted(day.values()), CLOSE.days

    def around(days: list[int], d: int) -> int:
        return bisect_right(days, d + span) - bisect_left(days, d - span)
    limit = {d: min(max(RARE_COUNT, int(RARE_SHARE * around(all_days, d))), RARE_MOST) for d in set(all_days)}
    rare: dict[str, set[str]] = {i: set() for i in heads}
    background, shares = set(), defaultdict(int)
    for w, having in holds.items():
        days = [day[i] for i in having]
        if len({d // (2 * span + 1) for d in days if d}) > 2:
            background.add(w)
        few = [i for i in having if around(days, day[i]) <= limit[day[i]]]
        for n, i in enumerate(few):
            rare[i].add(w)
            for j in few[n + 1:]:
                if day[j] - day[i] > span:
                    break
                shares[min(i, j), max(i, j)] += 1
    return shares, rare, background


def _named_by(docs: Mapping[str, Doc], at_address: Mapping[str, list], root) -> dict[str, list[str]]:
    out = {}
    for i, d in docs.items():
        if d.item.get("kind") in ("search_trend", "discussion"):
            others = sorted({at_address[a][0] for a in map(clean_address, d.item.get("references") or []) if at_address.get(a)} - {i})
            others = [o for o in others if root(o) != root(i) and docs[o].item.get("kind") in ("article", "paper")]
            if others:
                out[i] = others
    return out


def publishers(docs: Iterable[Doc]) -> list[str]:
    """Names of different publishers, one per name or host. Two sites of one owner count as two: ownership is not known here."""
    seen: list[tuple[set[str], str]] = []
    for d in docs:
        host = d.address.split("/")[0].split("?")[0]
        name = (d.item.get("publisher") or "").strip()
        parts = host.split(".")
        site = ".".join(parts[-3:] if len(parts) > 2 and len(parts[-1]) == 2 and parts[-2] in ("com", "co", "net", "org", "gov") else parts[-2:])
        keys = {re.sub(r"[^a-z0-9]", "", re.sub(r"\.(?:hr|com|net|org|info|eu|tv|co\.uk|ba|rs|de)$", "", re.sub(r"^www\.", "", _fold(name).lower())))}
        if site and host not in SHARED_HOSTS and not re.search(r"(?:wordpress|blogspot|substack|medium|github|google)\.\w+$", host):
            keys |= {site, re.sub(r"[^a-z0-9]", "", site.rsplit(".", 1)[0])}
        keys.discard("")
        if not keys:
            continue
        same = [s for s in seen if s[0] & keys]
        merged = (keys.union(*(s[0] for s in same)), same[0][1] if same else name or site)
        seen = [s for s in seen if s not in same] + [merged]
    return sorted(n for _, n in seen)
