"""Word lists and rules, Croatian and English. A rule sees folded words (lower case, no diacritics); what it reports are the exact ones."""
from __future__ import annotations

import bisect
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Iterator

from source_reading.statements import stems as _stems

_LETTER = r"[^\W_][\u0300-\u036f]*"
_TOKEN = re.compile(rf"\d+(?:[.,]\d+)+|(?:{_LETTER})+(?:['\u2019-](?:{_LETTER})+)*|[.!?\u2026]+")
_CLOSING = "\"'\u201d\u201c\u2019\u00bb\u00ab)] \t\r\n"
_NOTE = re.compile(r"\[[^\[\]]*\]|\([^()]{1,60}\)")                 # "[music]", "(laughs)": not spoken words; round ones only up to NOTE_WORDS
NOTE_WORDS = 3
_LAUGH_NOTE = re.compile(r"laugh|chuckl|giggl|smij|smeh|hihot", re.I)

_STOP = frozenset("""
sam si je smo ste su bih bi bismo biste ne nije nisu nisam nismo da li se me te mi vi ti ja on ona ono oni one mu joj im ih ga nas vas nam vam moj moja moje
mogu moze mozemo mozete treba trebamo ima imam imamo ide idem idemo danas sada sad onda opet jos vec malo puno jako dosta dobro stvar stvari stvarno neki neka
neke neko nesto nista sve svi svaki ovdje tu tamo evo eto dakle znaci samo bas prvo zatim kasnije poslije kraj kraju video videu videa cu cemo cete ce hocu zelim
kaze kazem reci rekao rekla radi raditi biti bude budem dok jer zato toga tome tom taj tog ovog ovom ovu onaj kad kada gdje koliko tko cega cemu zasto kako cijeli jedan jedna jedno
the you your yours our his her him she its i'm i'll i've it's that's there here today now really very just going gonna get got make made making thing things something anything
nothing everything one good okay yeah right well want need know think see look say said says like lot back first next later still even much many any all out off way time come
don't doesn't didn't isn't can't won't wasn't let let's we'll we're you'll you're they're let us take put use used show showing tell because
""".split())
_FUNCTION = {
    "hr": frozenset("je sam smo su se da ne na u i za od to sto koji koja kako ovo ali jer kad onda bi li cu cemo evo nije pa od iz ovaj jako".split()),
    "en": frozenset("the a is are was of and to in it that this we you i for with not but so because when what have be do on my".split())}
_OPENERS = {                                     # words that lean on something said before
    "hr": frozenset("ovo to ono oni ona on one ali pa i a zato jer onda tako taj ta te njega nju njih toga".split()),
    "en": frozenset("this that it they he she these those so and but because then which it's that's its or".split())}
ANSWER_OPENERS = frozenset("da ne jer zato naravno jesam jesmo nisam nismo yes no yeah nope because absolutely".split())
CONFIRMS = frozenset("jesam jesmo nisam nismo do did didn't have haven't".split())
_QUESTION_START = re.compile(r"(?:zasto|koliko|tko|cemu|why|how (?:much|many|long|do|does|can|is)|what (?:is|are|do|does|if|happens)|who|do you|did you|have you|can (?:you|we|i)|is it|\w+ li)\b")
TRANSITION = re.compile(r"(?:(?:ok|okay|dobro|e|pa|so|and|alright|all right|right|i|a) )?(?:sljedec\w*|idemo (?:na|dalje|sad\w*)|prelazimo|prijedimo|krenimo|vratimo se|druga (?:stvar|tema)|sto se tice"
                        r"|next|let's (?:move|go|talk|get)|moving on|now let's|now (?:for|we|i)|the (?:second|third|next|other|last) (?:thing|part|step)|another thing|step \w+|as for)\b")

# --- negation: one list for the rules and for comparing takes. Only real negations: "nizak" and "nekoliko" are none.
_NEGATION = re.compile(r"ne|nije|nis(?:am|i|mo|te|u)|nec(?:u|es|e|emo|ete)|nema(?:m|s|mo|te|ju)?|nemoj(?:te|mo)?|ni|niti|nista|nic(?:ega|eg|emu|im)|nikad|nikada|nikako|nigdje|nitko|niko|nikog\w*|nikom\w*"
                       r"|nikakv\w*|nijed(?:an|n\w+)|bez|no|not|never|nor|none|nobody|nothing|nowhere|neither|without|cannot|\w+n't"
                       r"|(?:do|does|did|is|are|was|were|wo|ca|could|should|would|have|has|had|ai|must)nt")
_NEAR_ONLY = frozenset(("bez", "without"))      # they deny the next words, not the whole clause
# Words with a negation that do not deny what follows: "don't forget the most important step", "no doubt the key is air".
_AFFIRMS = re.compile(
    r"\b(?:(?:nikad\w* |never )?(?:ne|nemoj\w*|nec\w+|never|don't|do not|dont)(?: ever)? (?:zaborav\w*|presko\w*|propust\w*|zanemar\w*|podcijen\w*|forget|skip|miss|ignore|overlook|underestimate)"
    r"|(?:no|without(?: a| any)?|nema|bez|nije|not a) (?:doubt|question|wonder|secret|sumnj\w*|dvojb\w*|cudo|slucajno|tajna)|(?:no|bez) (?:matter|obzira)|(?:not|nije|ne|isn't) (?:only|just|samo)|nije li"
    r"|(?:can't|cannot|can not) (?:\w+ )?(?:stress|emphasi[sz]e|overstate|say)|ne mogu (?:\w+ )?(?:naglasi\w*|istaknu\w*)|(?:never|haven't|nikad\w* nis\w+|nis\w+ nikad\w*) (?:seen|heard|had|vidi\w*|cu[olj]\w*|ima\w*)"
    r"|(?:didn't|did not|didnt) (?:know|realize|realise|notice|understand)|nis(?:am|mo) (?:zna\w+|shvati\w*|shvaca\w*|primijeti\w*)"
    r"|(?:nobody|no one|never|don't|didn't|haven't|won't)(?: ever| really)? (?:tells?|told|talks?|mention\w*)|(?:nitko|nis\w+|nec\w+)(?: (?:vam|ti|mi|nam|nije|ne|nece|jos|to))* (?:kaz\w*|rek\w*|rec\w*|govor\w*|spom\w*|zna))\b"
    r"|^no (?=(?:the|it|it's|that|that's|this|i|we|you|they|he|she)\b)")
_AFTER = re.compile(r"(?: (?:jos|uvijek|nazalost|uopce|vise|mi|nam|vam|to|zapravo))* (?:nema\w*|(?:nis\w+|nije) (?:\w+ )?(?:dobi\w*|vidje\w*|ima\w*|postig\w*|docek\w*|stig\w*|bilo)|nije(?= \.|$))(?!\w)")     # "rezultata jos nema"
_ADVERBS = frozenset(("napokon", "konacno", "finally", "in the end", "na kraju krajeva", "i zato"))      # a negation does not touch them
_JOINS = {"hr": frozenset("ali nego vec jer a pa i iako no".split()), "en": frozenset("but because and although though".split()), None: frozenset("ali nego jer but because".split())}
_BREAK = re.compile(r"[,;:()\u2013\u2014]|\s-+\s")
LOOK_BACK = 40                  # words; a clause is shorter


def negates(word: str) -> bool:
    """`word` folded."""
    return _NEGATION.fullmatch(word) is not None


def _denies(clause: list[str]) -> bool:
    words = _AFFIRMS.sub(" ", " ".join(clause)).split()
    return any(negates(w) and (w not in _NEAR_ONLY or n >= len(words) - 2) for n, w in enumerate(words))


def fold(text: str) -> str:
    text = "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c))
    return text.replace("\u0111", "d").replace("\u2019", "'")


@lru_cache(maxsize=50_000)
def stem(word: str) -> str | None:
    """The part of a folded word that is compared; None for short and very common words, and for numbers."""
    return None if word in _STOP else next(iter(_stems(word)), None)


@dataclass
class Text:
    """One line: its words, folded and joined by single spaces, each with its place in the exact text. Sentence ends stay as '.'."""
    raw: str
    words: list[tuple[str, int, int]] = field(default_factory=list)      # folded word, start, end in raw
    key: str = ""
    stems: dict[str, tuple[int, int]] = field(default_factory=dict)      # stem -> place of its first word
    laughter: tuple[int, int] | None = None
    speech: str = ""                                                     # raw with spaces in place of the sound notes
    lang: str | None = None                                              # from its own common words; else the recording's, set by `analyse`

    def __post_init__(self) -> None:
        notes = [m.span() for m in _NOTE.finditer(self.raw) if m.group()[0] == "[" or 1 <= len(m.group()[1:-1].split()) <= NOTE_WORDS]
        self.laughter = next((n for n in notes if _LAUGH_NOTE.search(self.raw[slice(*n)])), None)
        self.speech = speech = "".join(" " * (b - a) if inside else self.raw[a:b] for a, b, inside in _spans(notes, len(self.raw)))
        at, parts, self._at, self._breaks, before = 0, [], [], set(), 0
        for m in _TOKEN.finditer(speech):
            word = "." if m.group()[0] in ".!?\u2026" else fold(m.group())
            self._at.append((at, m.start(), m.end()))
            if _BREAK.search(speech, before, m.start()):
                self._breaks.add(at)
            before = m.end()
            parts.append(word)
            at += len(word) + 1
            if word != ".":
                self.words.append((word, m.start(), m.end()))
                if s := stem(word):
                    self.stems.setdefault(s, (m.start(), m.end()))
        self.key, self._parts = " ".join(parts), parts
        self.lang = language([w for w, _, _ in self.words])

    def quote(self, start: int, end: int) -> str:
        return self.raw[start:end]

    def find(self, pattern: re.Pattern, negatable: bool = False) -> str | None:
        """The exact words of the first place that fits."""
        for m in pattern.finditer(self.key):
            if m.end() > m.start() and not (negatable and self._denied(m)):
                inside = [(a, b) for at, a, b in self._at if m.start() <= at < m.end()]
                if inside and not (m.group().startswith("sto ") and NUMBER.fullmatch(m.group()) and _asks_what(self.raw[slice(*inside[0])])):
                    return self.raw[inside[0][0]:inside[-1][1]]
        return None

    def _denied(self, m: re.Match) -> bool:
        """Does a negation in the same clause deny the words found? A comma, a colon, a dash, "but" and the like end a clause."""
        if m.group() in _ADVERBS:
            return False
        if _AFTER.match(self.key, m.end()):
            return True
        here = bisect.bisect_left(self._at, (m.start(),))
        clauses: list[list[str]] = [[]]
        for n in range(max(0, here - LOOK_BACK), here + 1):
            word, at = self._parts[n], self._at[n][0]
            if word == ".":
                clauses = [[]]
                continue
            if at in self._breaks or word in _JOINS[self.lang]:
                clauses.append([])
            if n < here and not (word == "no" and self.lang == "hr"):      # Croatian "no" is "but"
                clauses[-1].append(word)
        if _denies(clauses[-1]):
            return True
        # "It is not, in my opinion, the most important thing": the clause between the commas is only put in. "No, as I said, ..." is an answer.
        if len(clauses) > 2 and clauses[-3] and clauses[-3] not in (["ne"], ["no"]) and negates(clauses[-3][-1]) and 0 < len(clauses[-2]) <= 5:
            return True
        while len(clauses) > 1 and (clauses[-1] or [m.group().split()[0]])[0] in ("da", "that"):      # "Nije istina, da je ..."
            clauses.pop()
            if _denies(clauses[-1]):
                return True
        return False

    def sentence(self, mark: str, last: bool = False) -> str | None:
        """The exact words of the first (or last) sentence that ends with this mark. "2.5", "npr. 5 kg" and "Hm... dobro" do not end one."""
        start, found = 0, None
        for n, (_, a, b) in enumerate(self._at):
            if self._parts[n] != ".":
                continue
            sign, rest = self.raw[a:b], self.speech[b:].lstrip(_CLOSING)[:1] if b - a else ""
            if not set(sign) & {"!", "?"} and (rest.islower() or rest.isdigit()):
                continue
            if mark in sign:
                found = self.raw[start:b].strip()
                if not last:
                    break
            start = b
        return found

    @property
    def end(self) -> str:
        """'finished', 'broken' (a dash or dots) or 'open' (no sentence end)."""
        t = self.raw.rstrip(_CLOSING)
        return "broken" if t.endswith(("...", "\u2026", "-", "\u2013", "\u2014")) else "finished" if t.endswith((".", "!", "?")) else "open"

    def question(self, punctuated: bool) -> str | None:
        """The words that make it a question: a question mark, or in text without punctuation a first word that asks."""
        if asked := self.sentence("?", last=True):
            return asked
        return self.raw.strip() if not punctuated and _QUESTION_START.match(self.key) else None


def _spans(notes: list[tuple[int, int]], length: int) -> Iterator[tuple[int, int, bool]]:
    at = 0
    for a, b in notes:
        yield at, a, False
        yield a, b, True
        at = b
    yield at, length, False


def language(words: list[str]) -> str | None:
    n = {k: sum(w in v for w in words) for k, v in _FUNCTION.items()}
    return None if n["hr"] == n["en"] else max(n, key=n.get)


def opener(text: Text, lang: str | None) -> tuple[int, int] | None:
    """The first word, when it usually points back. "To" and "on" do in Croatian and do not in English."""
    own = language([w for w, _, _ in text.words]) or lang
    if text.words and own and text.words[0][0] in _OPENERS[own]:
        return text.words[0][1:]
    return None


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern
    adds: dict[str, float]          # signal -> weight
    kind: str | None = None         # a MomentKind value it speaks for
    kind_weight: float = 0.0
    negatable: bool = False         # "not important" is not important


def _r(name, pattern, adds, kind=None, kind_weight=0.0, negatable=False) -> Rule:
    return Rule(name, re.compile(rf"\b(?:{pattern})(?!\w)"), adds, kind, kind_weight, negatable)


_VERB_HR = r"pokaza|objasni|otkri|vidje|sazna|isproba|proba|testira|usporedi|napravi|vrati|rec|rijesi|izmjeri|provjeri"
PROMISE = re.compile(rf"\b(?:(?:{_VERB_HR})\w* (?:cu|cemo|cete)|(?:cu|cemo|cete) (?:\w+ ){{0,3}}(?:{_VERB_HR})\w*"
                     r"|(?:i'll|we'll|you'll|(?:i|we|you) will|(?:i'm|we're|i am|we are) (?:going to|gonna)|let me) (?:(?!not |never )\w+ ){0,2}?(?:show|explain|tell|reveal|see|find out|try|test|compare|build|get to|come back|answer))\b")
_PROMISE_STEM = re.compile(rf"(?:{_VERB_HR})\w*|show|explain|tell|reveal|see|find|try|test|compare|build|answer|come|back|end|kraj\w*|later|minut\w*|minute")


def promised(text: Text) -> dict[str, tuple[int, int]]:
    """The things a line that announces something names: its content words without the announcing verb."""
    return {s: at for s, at in text.stems.items() if not _PROMISE_STEM.fullmatch(fold(text.quote(*at)))}


NUMBER_WORDS = frozenset("""jedan jedna jedno dva dvije tri cetiri pet sest sedam osam devet deset dvadeset trideset sto tisucu pola
one two three four five six seven eight nine ten twenty thirty hundred thousand half""".split())
_NUMBER = (r"\d[\d.,]*|(?:dva|dvije|tri|cetiri|pet|sest|sedam|osam|devet|deset|dvadeset|trideset|sto|tisucu|two|three|four|five|six|seven|eight|nine|ten|twenty|thirty|hundred|thousand) (?:\w+ )?"
           r"(?:sat[ia]?|dana?|tjed\w*|mjesec[ai]?|godin[aeu]|eur\w*|posto|met(?:ar|r)\w*|kil\w*|lit(?:ar|r)\w*|gram\w*|stup\w*|minut\w*|puta|hours?|days?|weeks?|months?|years?|percent|dollars?|pounds?|feet|degrees?|times)")
def _asks_what(raw: str) -> bool:
    """"što" is folded to "sto", which is also a hundred."""
    return unicodedata.normalize("NFC", raw).casefold().startswith("\u0161")


RULES = (
    _r("stressed_as_important", r"naj(?:vaznij|bitnij)\w*|kljucn\w+ (?:je|stvar\w*|razlog\w*|korak\w*|trenut\w*|dio)|(?:vazno|bitno) (?:je|da)|zapamtite?|upamtite?|poant\w*|sustin\w*"
       r"|glavn\w+ (?:stvar|razlog|problem|poruk|pravil)\w*|most important\w*|(?:really|very|so) important|important (?:thing|part|point|to)|crucial|remember (?:this|that)|bottom line|the point is"
       r"|the whole point|the key (?:is|thing|point|here)|the (?:main|real) (?:thing|reason|problem|point)", {"importance": 0.5, "hook": 0.1}, "central_statement", 0.5, True),
    _r("draws_a_conclusion", r"zakljuc\w+|pouk\w+|nauci(?:o|la|li) (?:sam|smo)|i zato|na kraju krajeva|the lesson|(?:i|we)(?:'ve)? learned|that(?:'s| is) why|so the (?:answer|point|lesson)|in the end|the takeaway",
       {"importance": 0.35, "payoff": 0.25}, "central_statement", 0.4, True),
    _r("states_a_result", r"(?:nije|nis(?:am|mo|u)) (?:\w+ )?(?:uspje(?:l\w*|h)|uspio)|ispalo (?:je|da)|ispostavi(?:lo|t ce se)|(?:pokazalo se|se pokazalo) da|rezultat\w*|uspje(?:l\w*|h|li)|uspio|napokon|konacno|evo ga|to je to|odgovor je|turn(?:s|ed) out|the (?:results?|answer|winner)|finally"
       r"|(?:it|that|this)(?: actually| really)? work(?:s|ed)|(?:here|there) it is|(?:i|we) did it|that(?:'s| is) it|(?:didn't|did not) work", {"payoff": 0.5, "importance": 0.3}, "reveal", 0.5, True),
    _r("surprise_word", r"iznenad\w*|neocekivan\w*|cudn\w*|nevjerojatn\w*|(?:necete|neces) vjerovati|nisam (?:to )?(?:ocekiv\w*|vjerov\w*)|surpris\w*|unexpected\w*|weird\w*|incredibl\w*|unbelievabl\w*"
       r"|won't believe|(?:didn't|did not) expect|(?:nobody|no one) (?:tells|told|expect\w*|knows|talks)|nitko (?:ne|nije|vam)", {"hook": 0.3, "importance": 0.15}, "reveal", 0.2, True),
    _r("mistake_or_failure", r"gresk\w*|pogresk\w*|pogrijesi\w*|pogresn\w*|propa(?:lo|la|o|st|dn\w*)|unisti\w*|katastrof\w*|mistakes?|wrong|fail(?:s|ed|ure)?|ruined|disaster\w*|broke", {"hook": 0.3, "importance": 0.2}, None, 0.0, True),
    _r("absolute_word", r"nikad\w*|nitko|tajn\w+|najgor\w*|najbolj\w*|najskuplj\w*|najvec\w*|never|nobody|no one|secrets?|worst|best|biggest", {"hook": 0.2, "importance": 0.05}),
    _r("speaks_to_the_viewer", r"zamislite?|jeste li|znate li|znas li|jesi li|zelite li|imagine|did you (?:know|ever)|have you ever|do you (?:know|want|think|ever)|what if|sto ako|sto bi bilo", {"hook": 0.3}),
    Rule("announces_something", PROMISE, {"hook": 0.3, "importance": 0.1}),
    _r("names_a_number", _NUMBER, {"importance": 0.15, "hook": 0.1}),
    _r("shows_something", r"evo (?:ovako|ovdje|vam|gledajte|vidite)|pogledajte?|gledajte?|vidite|ovako (?:se|izgleda|to)|look at|watch (?:this|what|how)|(?:as )?you can see|here you can|this is (?:how|what)|like this",
       {"importance": 0.2}, "demonstration", 0.55, True),
    _r("states_an_opinion", r"mislim da|smatram|po meni|po mom misljenju|najdraz\w*|iskreno|i think|in my opinion|i believe|i(?:'d)? prefer|my favou?rite|honestly", {"importance": 0.15}, "opinion", 0.55),
    _r("gives_a_reason", r"zato sto|jer|buduci da|razlog\w* (?:je|zasto|zbog)|to znaci|because|the reason|(?:that|which) means|works by", {"importance": 0.2}, "explanation", 0.4),
    _r("emotion_word", r"vol(?:im|io|jela)|mrzi\w*|strah\w*|boji\w* se|sret(?:an|na|ni)|tuz(?:an|na|no)|ljut\w*|ponos\w*|uzbud\w*|love|hate|afraid|scared|happy|angry|proud|excited|frustrat\w*", {"emotion": 0.2, "importance": 0.05}),
    _r("exclaims", r"wow|vau|ajme|(?<![^.] )joj|jao|uf+|opa|boze|oh my|omg|holy|whoa|yay", {"emotion": 0.3, "hook": 0.1}, "humor_or_reaction", 0.35),
    _r("laughter", r"(?:ha-?){2,}h?|ha ha(?: ha)*|(?:he-?){2,}|(?:hi-?){2,}|lol", {"emotion": 0.6}, "humor_or_reaction", 0.7),
)
POINTS_BACK = re.compile(r"\b(?:kao sto (?:sam|smo) (?:rek\w*|spomen\w*|vidje\w*)|sjecate se|sjetite se|vec sam (?:rek\w*|spomen\w*)|as i (?:said|mentioned)|like i said|remember (?:when|the)|earlier|from before)\b")
STEP = re.compile(r"\b(?:prvo|zatim|nakon toga|(?:prvi|drugi|treci|sljedeci|zadnji) korak|korak \w+|first (?:we|you|i)|then (?:we|you|i)|after that|step \w+|the (?:first|second|next|last) step)\b")
NAMED = re.compile(r"\b(?:(?:zove|zovu) se|naziva se|tzv|is called|it's called|called)(?: (?:the|a))? \w+(?: \w+)?")
POINTED = re.compile(r"\b(?:ovaj|ova|ovu|ovim|ovom|this|these) (\w{4,})\b")
NUMBER = re.compile(rf"\b(?:{_NUMBER})(?!\w)")
TURNS = frozenset("""samo jedva skoro gotovo premalo previse manje vise osim tek malo puno mozda
only hardly barely almost nearly less more few little too unless until except maybe half""".split())       # added to a line, they change what it says
