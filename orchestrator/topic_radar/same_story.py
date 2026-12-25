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
from itertools import combinations
from typing import Iterable, Mapping, Sequence
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from source_reading.statements import stems

CLOSE = dt.timedelta(days=3)            # PROPOSED, like every number here: two reports of one event are published this close together
FOLLOW_UP = dt.timedelta(days=1)
AGAIN = dt.timedelta(hours=16)          # one publisher uses one title again after so long: a daily column
COPY_TITLE, COPY_TEXT = 0.8, 0.85       # share of words two texts have in common to count as one text
MIN_SHARED, MIN_TITLE_SHARE = 3, 0.5    # rare words two reports share, and the part of the shorter title found in the other report
MIN_BACKGROUND = 5                      # the same when every shared word comes back week after week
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
# Words of any news text. They never help to join two stories.
_COMMON_TEXT = """objavio objavila objavljeno rekao rekla kaže kazao izjavio najavio nakon prije danas jučer sutra tijekom godine godina godinu dana dan
tjedan mjesec novi nova novo nove
prvi prva prvo drugi veliki velika velike više manje najviše najbolji jedan dva tri ljudi čovjek video foto uživo vijesti vijest hrvatska hrvatski
hrvatskoj svijet još već opet ponovno zbog prema
moglo može mogu evo ovo ima imaju jako dobro puno milijuna tisuća eura euro posto pogledajte doznajte otkrio otkrila stigao stigla poznato
announces announced says said new news year years day days week weeks month after before today yesterday first last world people best top
biggest live update updates report reports reported
million billion percent just now watch video photos review reveals revealed launches launch how why what one two three make makes making
get gets show shows time way back"""


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D")) if not unicodedata.combining(c))


def folded_stems(text: str) -> set[str]:
    """`stems` of source_reading, without diacritics: portals leave them out."""
    return {_fold(s) for s in stems(text)}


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

    @property
    def id(self) -> str:
        return self.item["id"]


def without_publisher(title: str, publisher: str) -> str:
    """"Title - Index.hr" is how an aggregator writes it."""
    m = re.fullmatch(r"(.{10,}?)\s+[-–—|]\s+([^-–—|]{2,40})", title)
    return m[1] if m and publisher and (_fold(m[2]).lower() in _fold(publisher).lower() or _fold(publisher).lower() in _fold(m[2]).lower()) else title


def read(item: Mapping) -> Doc:
    title = without_publisher(item["title"], item.get("publisher") or "")
    summary = item.get("summary") or ""
    names, numbers, next_to, found = set(), set(), set(), {}
    for part, text in (("title", title), ("summary", summary)):
        tokens = list(_TOKEN.finditer(text))
        long = [m.group() for m in tokens if m.group().isalpha() and len(m.group()) > 3]
        headline = len(long) > 1 and sum(w[0].isupper() for w in long) > 0.6 * len(long)              # "Every Word Is Large": nothing is known about names
        words, previous = set(), None
        for m in tokens:
            t = m.group()
            if any(c.isdigit() for c in t):
                t = _fold(t).lower().replace(",", ".")
                if not _YEAR.fullmatch(t) and (len(t) > 1):
                    numbers.add(t)
                    words.add(t)
                previous = None
                continue
            stem = next(iter(folded_stems(t)), None)
            if stem is None:
                previous = None
                continue
            words.add(stem)
            first = not re.search(r"\w[^.!?:\"„“»«]*$", text[:m.start()])
            is_name = t[0].isupper() and not headline and not first and stem not in _MONTH_STEMS
            if is_name:
                names.add(stem)
                if previous:
                    next_to.add((previous, stem))
            previous = stem if is_name or (first and t[0].isupper()) else None
        found[part] = words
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
    return Doc(item, clean_address(item.get("url") or ""), when(item.get("published")), found["title"], found["title"] | found["summary"], names,
               numbers, next_to, in_title or places, dict(numbered), found["summary"])


def _share(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def apart(a: Doc, b: Doc) -> str:
    """Why two items cannot be the same event, whatever words they share. "" when nothing speaks against it."""
    if a.at and b.at and abs(a.at - b.at) > CLOSE:
        return "published too far apart"
    if a.places and b.places and not a.places & b.words and not b.places & a.words:
        return "other places"
    for word in a.numbered.keys() & b.numbered.keys():
        if not a.numbered[word] & b.numbered[word]:
            return f"another number of the same thing ({word})"
    return ""


def is_copy(a: Doc, b: Doc) -> bool:
    """One text at two addresses. Texts with other numbers or names are not one text: "15. kolo" and "16. kolo" are two."""
    if apart(a, b) or a.numbers ^ b.numbers and (a.title ^ b.title) & (a.numbers | b.numbers):
        return False
    if a.at and b.at and abs(a.at - b.at) > AGAIN and _share(a.summary, b.summary) < COPY_TEXT and set(publishers([a])) & set(publishers([b])):
        return False                                       # the horoscope of today and of yesterday
    if a.title == b.title and len(a.title) >= 4:
        return (a.at is not None and b.at is not None) or (len(a.title) >= 6 and (not a.summary or not b.summary or _share(a.summary, b.summary) > 0.5))
    if min(len(a.title), len(b.title)) >= 5 and _share(a.title, b.title) >= COPY_TITLE and not (a.title ^ b.title) & (a.names | b.names):
        return True
    return min(len(a.summary), len(b.summary)) >= 12 and _share(a.summary, b.summary) >= COPY_TEXT and bool(a.title & b.title)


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


def _earliest(d: Doc) -> tuple:
    kind = {"article": 0, "paper": 0}.get(d.item.get("kind"), 1)            # a discussion or a search phrase is not the original of a report
    return (kind, d.at is None, d.at or dt.datetime.max.replace(tzinfo=dt.timezone.utc), d.id)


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
    heads = sorted(head.values())

    # A word in many items of the same days is the subject and not the event. A word that comes back week after week is a background word.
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
    background, shares, near = set(), defaultdict(int), set()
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

    # 2. Copies of one text: every copy must be a copy of every other one.
    texts = defaultdict(list)
    for i in heads:
        texts[frozenset(docs[i].title)].append(i)
    for same in texts.values():
        near.update(combinations(same, 2))
    near = sorted(near | {p for p, n in shares.items() if n >= 2})
    copies = {p for p in near if is_copy(docs[p[0]], docs[p[1]])}
    texts_of = _groups(heads, sorted(copies), lambda a, b: (min(a, b), max(a, b)) in copies)
    lead = {i: min(g, key=lambda x: _earliest(docs[x])) for g in texts_of for i in g}

    # 3. Reports of one event: groups of copies are compared by their strongest pair, and one pair that speaks against it is enough to keep them apart.
    found: dict[tuple[str, str], tuple[str, ...]] = {}
    for a, b in near:
        x, y = sorted((lead[a], lead[b]))
        if x != y:
            shared = same_event(docs[a], docs[b], rare[a], rare[b], background)
            if len(shared) > len(found.get((x, y), ())):
                found[x, y] = shared
    members = {lead[g[0]]: g for g in texts_of}
    found = {(x, y): s for (x, y), s in found.items() if not any(apart(docs[a], docs[b]) for a in members[x] for b in members[y])}
    events = _groups(sorted(members), sorted(found, key=lambda p: (-len(found[p]), p)), lambda a, b: (min(a, b), max(a, b)) in found)

    of_head = {h: u for u, h in head.items()}
    named = _named_by(docs, at_address, root)
    out, story_of = [], {}
    for g in events:
        copy_of, all_ids = {}, []
        for text in g:
            for h in members[text]:
                for i in units[of_head[h]]:
                    all_ids.append(i)
                    if i != text:
                        copy_of[i] = text
        shared = tuple(sorted({w for p in combinations(sorted(g), 2) for w in found.get(p, ())}))
        story = Story([docs[i] for i in all_ids], copy_of, shared)
        story_of.update(dict.fromkeys(all_ids, story))
        out.append(story)
    # A search phrase names the articles it is about. It joins their topic when they are all one topic; the articles are not joined through it.
    for i, others in named.items():
        targets = {id(story_of[o]): story_of[o] for o in others if story_of[o] is not story_of[i]}
        mine = story_of[i]
        if len(targets) == 1 and len(mine.docs) == 1:
            target = next(iter(targets.values()))
            target.docs.append(mine.docs[0])
            story_of[i] = target
            out = [s for s in out if s is not mine]
    for s in out:
        s.docs.sort(key=_earliest)
    return sorted(out, key=lambda s: s.docs[0].id)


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
