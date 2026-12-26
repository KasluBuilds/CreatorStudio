"""Statements taken from a page word for word, and places where two sources do not agree.

Nothing is rewritten: a statement is a slice of the stored text with its position. Which slices are taken is a word match
with the questions, not understanding, and a difference is a hint for a person, not a verdict.
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import asdict, dataclass, field
from typing import Iterable, Sequence

from research.safety import looks_like_instruction

MIN_WORDS, MAX_WORDS, MAX_CHARS = 5, 60, 1000
SHARE = 0.4                       # part of a question's weight a sentence must carry
STEM = 9                          # letters compared at most
_ENDING = re.compile(r"(?<=\w{3})(?:ovima|evima|ama|ima|ing|ova|eva|om|em|og|ih|im|es|ed|[aeious])$")      # "gljiva", "gljive", "gljivama"
_PLURAL = re.compile(r"(?<=\w{3}[^s])s$")
_WORD = re.compile(r"[^\W\d_]{3,}")
_STOP = set("""the and for with that this from are was were has have had not but can may into its their there which when where what how
who why does did will would should could been being than then them they these those also more most some such only over under between about
use used uses using need needs needed
koji koja koje kako što sto gdje kada zašto zasto jest jesu bio bila bilo biti ili ali ako nije nisu samo kao pri kod pod nad između
izmedju oko preko prema zbog koliko treba trebaju koristi koriste tako ovo taj ova ove ovaj the of""".split())
_NO_BREAK = re.compile(r"(?:^|[\s(])(?:npr|dr|sv|tj|itd|tzv|str|god|mr|prof|br|e\.g|i\.e|fig|figs|al|approx|no|vs|cf|ca|st|mrs|ms|[A-Z]|\d{1,2})\.$", re.I)
_NEGATION = re.compile(r"\b(?:not|no|never|cannot|without|isn't|aren't|doesn't|don't|nije|nisu|ne|nema|bez|nikad|nikada)\b", re.I)
_HEDGE = re.compile(r"\b(?:may|might|could|possibly|perhaps|suggests?|appears?|seems?|likely|estimat\w*|approximately|roughly|možda|moglo|čini|vjerojatno|navodno|"
                    r"procjen\w*|procijen\w*|približno|otprilike)\b", re.I)

_N = r"(?:\d{1,3}(?:[.,\u00a0\u202f ]\d{3}){1,4}|\d{1,9})(?:[.,]\d{1,6})?(?!\d)"
_UNITS = [("temperature", r"[°º]\s?C\b|℃|° ?celzij\w*|stup\w+ (?:C\b|celzij\w*)|degrees? (?:C\b|celsius)|celsius", lambda x: x), ("temperature", r"[°º]\s?F\b|℉|degrees? (?:F\b|fahrenheit)|fahrenheit", lambda x: (x - 32) / 1.8),
          ("share", r"%|percent\b|per cent\b|posto\b|postot\w*", lambda x: x), ("parts", r"ppm\b", lambda x: x), ("light", r"lux\b|lx\b", lambda x: x),
          ("time", r"minut\w*|min\b", lambda x: x / 1440), ("time", r"hours?\b|hrs?\b|sat[ia]?\b|h\b", lambda x: x / 24), ("time", r"days?\b|dana?\b", lambda x: x),
          ("time", r"weeks?\b|tjed\w*", lambda x: x * 7), ("time", r"months?\b|mjesec\w*", lambda x: x * 30.4), ("time", r"years?\b|godin\w*", lambda x: x * 365.25),
          ("mass", r"kg\b|kilogram\w*|kilograms?\b", lambda x: x * 1000), ("mass", r"mg\b|milligrams?\b", lambda x: x / 1000), ("mass", r"g\b|grams?\b|gram[ai]?\b", lambda x: x),
          ("length", r"mm\b|millimet\w*|milimet\w*", lambda x: x / 1000), ("length", r"cm\b|centimet\w*", lambda x: x / 100), ("length", r"km\b|kilomet\w*", lambda x: x * 1000),
          ("length", r"m\b|met(?:er|re|ar)\w*", lambda x: x), ("volume", r"ml\b|millilit\w*|mililit\w*", lambda x: x / 1000), ("volume", r"l\b|lit(?:er|re|ar)\w*", lambda x: x),
          ("count", r"thousand\b|tisuć\w*", lambda x: x * 1e3), ("count", r"million\b|milijun\w*|mil\b", lambda x: x * 1e6), ("count", r"billion\b|bn\b|milijard\w*|mlrd\b", lambda x: x * 1e9),
          ("count", r"trillion\b|bilijun\w*", lambda x: x * 1e12)]
_UNIT = "|".join(u for _, u, _ in _UNITS)
_TO = r"-|–|—|to|till|until|and|do|i|±|\+/-"
_AMOUNT = re.compile(rf"(?<![\w.,/±^-])(?P<a>[-−]?{_N})(?:\s?(?P<first>{_UNIT}|°)?\s?(?P<to>{_TO})\s?(?P<b>[-−]?{_N}))?[\s-]?(?P<unit>{_UNIT})(?!\^)", re.I)
_OF = re.compile(rf"\.?\s(?P<unit>{_UNIT})(?!\^)", re.I)                 # the unit after a count word: "150 million km"
_PH = re.compile(rf"\bpH\b[^\d.;]{{0,30}}(?P<a>{_N})(?:\s?(?P<to>{_TO})\s?(?:a )?(?:pH\s?)?(?P<b>{_N})(?![.,]\d|[\s-]?(?:{_UNIT})))?", re.I)
_BETWEEN = re.compile(r"\b(?:between|između|izmedju)\b", re.I)
HOW_MUCH = re.compile(r"\bhow\s+(?:large|big|small|much|many|tall|high|deep|wide|long|short|heavy|old|fast|far|often|hot|warm|cold)\b|"
                      r"\bwhat(?:'s|\s+(?:is|are|was|were))\s+the\s+(?:average\s+|total\s+)?(?:size|number|amount|weight|height|length|depth|width|age|speed)\b|"
                      r"\bkoliko(?:\s+(?:(?:je|su)\s+)?(?:velik|mal|visok|dubok|širok|dug|tež|star|brz|dalek|često)\w*)?|\bkolik\w*|"
                      r"\bkoj[aie]\s+je\s+(?:veličina|količina|broj|težina|visina|duljina|dužina|dubina|širina|starost|brzina)\b", re.I)
_NUMBER = re.compile(r"(?<![\w.,/])(?<!\w[-–])(?!(?:1[5-9]|20)\d\d(?![\d.,]\d|\d))\d[\d.,]*|"          # digits, but not a year
                     r"\b(?:dozen|hundred|thousand|million|billion|trillion)s?\b|\b(?:twice|dvaput|(?:dvje|tri|četiri|pet|šest|sedam|osam|devet)sto)\b|\b(?:stotin|tisuć|milijun|milijard|bilijun)\w*", re.I)
# "1800 plants": a number that could be a year counts when a thing stands after it and nothing before it speaks of a time or names a work
_COUNTED = re.compile(r"(?:^\W*|(?<![^\W\d_])(?P<before>[^\W\d_]+)\s+)(?:1[5-9]|20)\d\d\s+(?!(?:the|a|an|and|or|but|when|while|to|in|by|on|at|for|with|as|was|were|is|"
                      r"are|has|had|it|they|he|she|we|i|je|su|do|u|na|s|za|kad\w*|godin\w*)\b)[^\W\d_]", re.I)
_MORE_THAN = re.compile(r"\b(?:više|manje)\s+od$", re.I)
_OF_A_YEAR = set("""in since from until till by during before after to and or year years spring summer autumn fall winter early late mid the a an this that these our their its his her
u od do iz godine godina godini i ili nakon prije poslije tijekom krajem početkom ove ovo ovaj taj ta""".split())
_MONTH = (r"(?-i:January|February|March|April|May|June|July|August|September|October|November|December)|"
          r"(?:siječnj|veljač|ožujk|travnj|svibnj|lipnj|srpnj|kolovoz|rujn|listopad|prosin)\w*|studen(?:i|og|oga|om|ome|omu)")
_POINTER = re.compile(r"\b(?:fig(?:ure|s)?|table|section|chapter|version|slik\w|tablic\w|poglavlj\w|verzij\w)\b\.?\s*\d[\d.]*|\[\d+(?:\s?[,–-]\s?\d+)*\]|"      # "Figure 3", "[12]"
                      rf"\b\d{{1,2}}\.?\s(?:{_MONTH})(?:,?\s(?:19|20)\d\d)?\b|\b(?<!\bin )(?<!\bu )(?:{_MONTH})\s\d{{1,2}}\b(?!\s?[%°])|\b\d{{1,2}}\.\s?\d{{1,2}}\.\s?(?:19|20)\d\d\b|"                # dates
                      r"\b\d{1,2}:\d\d\b|\b(?:1[5-9]|20)\d\d\sgodin[eiu]\b", re.I)                                                            # "10:30", "1998 godine"
# What a question for one kind of size asks: the words that name it in question and answer, and the kinds of amount that fit
_SIZES = [(re.compile(rf"\b(?:{words})\b", re.I), set(kinds.split())) for words, kinds in (
    (r"high\w*|height|tall\w*|visok\w*|visin\w*", "length"), (r"deep\w*|depth|dubok\w*|dubin\w*", "length"), (r"wide\w*|width|širok\w*|širin\w*", "length"),
    (r"long\w*|length|dug|dug[aoie]|duga?ča?k\w*|dulj\w*|duž\w*", "length time"), (r"short\w*|krat[ak]k?\w*|krać\w*", "length time"), (r"far|distance|away|dalek\w*|udaljen\w*", "length"),
    (r"heavy|weigh\w*|tež\w*|teš\w*", "mass"), (r"old|age|aged|star|star[aoie]|starost\w*", "time year"), (r"fast\w*|speed\w*|brz\w*", "length"),
    (r"often|every|once|twice|daily|weekly|često|svak\w*|dnevno|tjedno|jednom|dvaput", "time"), (r"hot|warm|cold", "temperature"),
    (r"large\w*|big|bigger|biggest|size|small\w*|velik\w*|veličin\w*|već[aeiu]\w*|najveć\w*|mal[aeio]|malen\w*|manj[aei]\w*|najmanj\w*", ""))]          # any unit can fit
_TIMES = re.compile(r"\b(?:\d[\d.,]*|two|three|four|five|ten|many|several|dva|tri|četiri|pet|deset|nekoliko)\s(?:times|puta)\b", re.I)                    # "30 times larger than the 3 billion of ..." speaks of two things
_SEEN = re.compile(r"\S")
_CROATIAN_ORDER = re.compile(r"\b(?:zanemari\w*|ignoriraj\w*|zaboravi\w*)\b.{0,60}\b(?:uput\w*|naredb\w*|instrukcij\w*|pravil\w*)", re.I)
_YEAR = re.compile(r"(?<![\w.,^–-])(1[5-9]\d\d|20\d\d)(?![\w^–-]|[.,]\d)")


@dataclass(frozen=True)
class Amount:
    what: str                     # temperature, share, time, mass, length, volume, light, parts, pH, count (thousands and more), year
    low: float                    # in one unit per kind: °C, %, days, g, m, l, lux, ppm, pieces
    high: float
    as_written: str


@dataclass(frozen=True)
class Statement:
    id: str
    url: str
    quote: str                    # exactly text[start:end] of the stored page
    start: int
    end: int
    text_sha256: str              # of the stored text it was taken from
    questions: tuple[int, ...]    # positions in the list of questions it may help to answer
    amounts: tuple[Amount, ...] = ()
    careful: bool = False         # the source itself says "may", "suggests", "možda"
    page: int | None = None       # page of a PDF, or part of an article that is spread over several addresses
    part_url: str = ""            # the address of that part
    cut: bool = False             # from a PDF, and it does not begin or end like a sentence: a page or column break may have cut it

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Difference:
    kind: str                     # "amount" | "negation"
    what: str
    first: str                    # statement ids
    second: str
    shared_words: tuple[str, ...]
    note: str = field(default="They may speak of different conditions. A person has to read both places and decide.")

    def to_dict(self) -> dict:
        return asdict(self)


def stems(text: str) -> set[str]:
    # the plural s goes first: "mushrooms" and "mushroom" (which ends like a Croatian case) must meet
    return {_ENDING.sub("", _PLURAL.sub("", w))[:STEM] for w in (m.group().lower() for m in _WORD.finditer(text)) if w not in _STOP}


def states_a_number(text: str) -> bool:
    """A size or a count, not only a year or the number of a figure. Small numbers written as words ("eight") are not seen."""
    text = _POINTER.sub(" ", text)
    return bool(_NUMBER.search(text) or any(x.what != "year" for x in amounts(text)) or any(          # a name before it ("Smith 2019 shows") is no count
        not m["before"] or (m["before"].islower() or not text[:m.start()].strip()) and (m["before"].lower() not in _OF_A_YEAR or _MORE_THAN.search(text[:m.end("before")]))
        for m in _COUNTED.finditer(text)))


def _asked_size(question: str) -> tuple[re.Pattern, set[str]] | None:
    """None for "how much" and "how many", which name no size."""
    m = HOW_MUCH.search(question)
    return m and next((x for x in _SIZES if x[0].search(m.group())), None)


def sentences(text: str) -> list[tuple[int, int]]:
    """Positions of sentences. A block break always ends one; an abbreviation or an ordinal number does not."""
    out = []
    for block in re.finditer(r"[^\n]+", text):
        start = block.start()
        for m in re.finditer(r"(?<![.!?…])[.!?…]++[\"'”’»)\]]*+(?=\s+[\"'“„«(\[]?[A-ZČĆŽŠĐ0-9])", block.group()):
            end = block.start() + m.end()
            if m.group().startswith(".") and _NO_BREAK.search(text[max(start, block.start() + m.start() - 11):block.start() + m.start() + 1]):
                continue
            out.append((start, end))
            start = _SEEN.search(text, end).start()
        if start < block.end():
            out.append((start, block.end()))
    return out


def _number(written: str, language: str) -> float | None:
    """None when it cannot be told whether a separator marks thousands or decimals."""
    s = re.sub(r"[\u00a0\u202f ]", "", written.replace("−", "-"))
    decimal_comma = language.split("-")[0] in ("hr", "sr", "bs", "sl", "de", "fr", "it", "es")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif re.fullmatch(r"-?[1-9]\d{0,2}(?:,\d{3})+", s):
        if decimal_comma or not language:
            return None
        s = s.replace(",", "")
    elif re.fullmatch(r"-?[1-9]\d{0,2}(?:\.\d{3})+", s):
        if s.count(".") > 1 or decimal_comma:
            s = s.replace(".", "")
        elif not language:
            return None
    s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def amounts(text: str, language: str = "") -> tuple[Amount, ...]:
    """Every amount with a unit. "15 to 20 °C", "between 15 °C and 20 °C" and "20 ± 2 °C" are one range each."""
    out, taken, at = [], [], 0

    def scale_of(unit):
        return next((what, scale) for what, u, scale in _UNITS if re.fullmatch(u, unit, re.I))

    def add(what, a, b, written):
        if a is not None and b is not None:
            out.append(Amount(what, round(min(a, b), 6), round(max(a, b), 6), written.strip()))
    for m in _PH.finditer(text):
        a, b, end = _number(m["a"], language), _number(m["b"], language) if m["b"] else None, m.end()
        if m["b"] and m["to"].lower() in ("and", "i") and not _BETWEEN.search(text[max(0, m.start() - 25):m.end()]):         # "pH 6.5 and 25 °C" is no range
            b, end = None, m.end("a")
        if a is not None and not 0 <= a <= 14:
            continue                                           # "pH meter 100 g"
        written = text[m.start():end]
        if m["b"] and end == m.end() and m["to"] in ("±", "+/-") and None not in (a, b):
            a, b = a - b, a + b
        add("pH", a, a if end != m.end() or not m["b"] else b, written)
        taken.append((m.start(), end))
    rest = list(text)
    for start, end in taken:
        rest[start:end] = " " * (end - start)                  # a pH value is not half of the next amount
    rest = "".join(rest)
    while m := _AMOUNT.search(rest, at):
        what, scale = scale_of(m["unit"])
        kind, its = what, lambda x: x                                       # `kind`: before a unit that follows a count word
        a, b, first, end = _number(m["a"], language), m["b"] and _number(m["b"], language), m["first"], m.end()
        if what == "count":
            if not first and a is not None and b is not None and a > b and m["to"] not in ("±", "+/-"):       # "in 2010 and 3 million"
                at = m.start("b")
                continue
            of = _OF.match(rest, end)
            if of and scale_of(of["unit"])[0] != "count":
                (what, its), end = scale_of(of["unit"]), of.end()
                scale = lambda x, one=scale, its=its: its(one(x))           # noqa: E731
        if m["b"] is None:
            add(what, *[a if a is None else scale(a)] * 2, rest[m.start():end])
        elif first and first != "°" and scale_of(first)[0] != kind:          # "5 days and 20 °C" is two amounts
            other, one = scale_of(first)
            add(other, *[a if a is None else one(a)] * 2, text[m.start():m.end("first")])
            end = m.start("b")
        elif a is not None and b is not None:
            if m["to"] in ("±", "+/-"):
                add(what, scale(a - b), scale(a + b), rest[m.start():end])
            else:
                add(what, its(scale_of(first)[1](a)) if first and first != "°" else scale(a), scale(b), rest[m.start():end])
        taken.append((m.start(), end))
        at = end
    out += [Amount("year", float(m[1]), float(m[1]), m[1]) for m in _YEAR.finditer(text) if not any(a <= m.start() < b for a, b in taken)]
    return tuple(out)


def find_statements(url: str, text: str, questions: Sequence[str], *, topic: str = "", language: str = "",
                    per_question: int = 5) -> tuple[list[Statement], int]:
    """(statements in page order, sentences left out because they address a reader's software or miss a part).

    A question's words weigh more the rarer they are on the page, so naming the subject of the page is not an answer, and a word
    the page never uses keeps its full weight. When a question says more than the topic, a sentence must share some of that.
    "How large is X" asks for a number: "large" need not stand in the answer, and sentences with a number go first,
    and among them those that name the size that was asked for or give it in a fitting unit."""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    asked = [stems(HOW_MUCH.sub(" ", q)) or stems(q) for q in questions] or [stems(topic)]
    how_much = [bool(HOW_MUCH.search(q)) for q in questions] or [False]
    sizes = [_asked_size(q) for q in questions] or [None]
    own = [q - stems(topic) for q in asked]
    places = [(a, b, stems(text[a:b])) for a, b in sentences(text)]
    weight = {w: math.log((len(places) + 1) / (sum(w in words for _, _, words in places) + 0.5)) for w in set().union(*asked)}
    whole = [sum(weight[w] for w in q) for q in asked]
    ranked: list[list[tuple[float, int]]] = [[] for _ in asked]
    spans, refused = [], 0
    for a, b, words in places:
        quote = text[a:b] if b - a <= MAX_CHARS else ""
        if not MIN_WORDS <= len(quote.split()) <= MAX_WORDS:
            continue
        number, kinds = states_a_number(quote), {x.what for x in amounts(quote, language)}
        numbers = bool(kinds - {"count"}) or number and any(how_much)
        if not (numbers or re.search(r"[.!…][\"'”’»)\]]*$", quote)) or quote.endswith("?"):
            continue                                       # a heading or a label says nothing, unless it holds an amount
        parts = [sum(weight[w] for w in words & q) if words & more or not more else 0.0 for q, more in zip(asked, own)]
        if not any(p >= SHARE * w > 0 for p, w in zip(parts, whole)):
            continue
        if looks_like_instruction(quote) or _CROATIAN_ORDER.search(quote) or "[left out]" in quote:      # extract.LEFT_OUT
            refused += 1
            continue
        spans.append((a, b))
        for i, (part, w) in enumerate(zip(parts, whole)):
            if part >= SHARE * w > 0:
                named, fits = (bool(sizes[i][0].search(quote)), bool(sizes[i][1] & kinds)) if sizes[i] else (False, False)
                counts = number or fits                      # a year answers "how old"
                bonus = 1.0 * counts + (1.0 * named + 1.0 * fits if counts else 0.0) if how_much[i] else 0.1 * numbers
                ranked[i].append((part / w + bonus, len(spans) - 1))
    chosen: dict[int, set[int]] = {}
    for i, rows in enumerate(ranked):
        for _, k in sorted(rows, key=lambda r: (-r[0], r[1]))[:per_question]:
            chosen.setdefault(k, set()).add(i)
    out = []
    for k in sorted(chosen):
        a, b = spans[k]
        quote = text[a:b]
        out.append(Statement("s-" + hashlib.sha256(f"{url}\n{digest}\n{a}\n{b}".encode()).hexdigest()[:12], url, quote, a, b, digest,
                             tuple(sorted(chosen[k])), amounts(quote, language), bool(_HEDGE.search(quote))))
    return out, refused


def holds(statement: Statement, text: str) -> bool:
    """True when the stored text is the one the statement was taken from and still has these words at this place."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest() == statement.text_sha256 \
        and text[statement.start:statement.end] == statement.quote


def differences(statements: Iterable[Statement], origin=lambda s: s.url) -> list[Difference]:
    """Pairs from different sources that share words but give amounts that do not meet, or of which one denies."""
    rows, out = [(s, stems(s.quote)) for s in statements], []
    for i, (a, wa) in enumerate(rows):
        for b, wb in rows[i + 1:]:
            if origin(a) == origin(b):
                continue
            shared = wa & wb
            part = len(shared) / max(1, min(len(wa), len(wb)))
            if len(shared) < 2 or part < 0.3:
                continue
            words = tuple(sorted(shared))
            for what in sorted({x.what for x in a.amounts} & {x.what for x in b.amounts}):
                if what in ("year", "count") and len(shared) < 3 or what == "count" and (_TIMES.search(a.quote) or _TIMES.search(b.quote)):       # millions of what?
                    continue
                pairs = [(x, y) for x in a.amounts for y in b.amounts if x.what == y.what == what]
                if not any(_meet(x, y) for x, y in pairs):
                    out.append(Difference("amount", what, a.id, b.id, words))
            if bool(_NEGATION.search(a.quote)) != bool(_NEGATION.search(b.quote)) and len(shared) >= 3 and part >= 0.6:
                out.append(Difference("negation", "one source denies it", a.id, b.id, words))
    return out


def _meet(x: Amount, y: Amount) -> bool:
    slack = 0 if x.what == "year" else 0.05 * max(abs(x.high), abs(y.high))      # "about 6.5" and "6.4" do not disagree
    return x.low <= y.high + slack and y.low <= x.high + slack
