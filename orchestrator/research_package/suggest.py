"""Suggestions from simple rules. A suggestion holds no fact of its own: it points at the quotes or questions it comes from.

`unsupported` finds a number or a name in a suggestion that neither a quote nor the person's own words contain.
"""
from __future__ import annotations

import re
from typing import Iterable, Mapping, Sequence

from source_reading.statements import amounts

TEXT = {
    "en": {
        "conflict": "Make the place where the sources differ the tension of the video, and show both sides before you judge.",
        "open": "Nothing that was read answers this, so the search itself can be the story: {q}",
        "careful": "Keep the reservation of the source: it does not state this as certain.",
        "chapters": "Raise the first question at the start, take the others one by one, and answer the first one at the end: {q}",
        "temperature": "Close shot of a thermometer at the place where it matters: {q}",
        "time": "Time lapse or dated shots that show how long it takes: {q}",
        "graphic": "A simple graphic of the quoted amount, with its source and date: {q}",
        "both": "Both statements side by side on one graphic, each with its source and date.",
        "own": "Your own close shots of what the question is about: {q}",
        "quote": "The quoted words as text on screen, with the name and date of the source.",
        "health": "Touches health: rely on a medical or official source, promise no effect and give no dose.",
        "food": "Touches what people pick or eat: never let a video replace identification by an expert, and say so on screen.",
        "chemicals": "Touches chemicals or poisons: check the label and the official rules, and show the protection that is needed.",
        "safety": "Touches heat, pressure, electricity or tools: show the safe way and leave out steps that are dangerous to copy.",
        "law": "Touches law or permits: check the rule that is valid today where you live, at the official source.",
        "money": "Touches money: promise no earnings, and name costs only with a source and a date.",
        "people": "Touches private people: leave out names and faces, and ask for consent before you show anyone.",
        "own_q": "What have you seen, measured or got wrong yourself here?",
        "judge_q": "Which side do you believe after your own experience, and why?",
        "cover": "Cover what the quotes say about this, name the source, and say what has not been checked.",
        "cover_both": "Cover both statements and the conditions each source speaks of.",
        "cover_none": "Cover this only from your own experience, or leave it open: there is no source for it here.",
    },
    "hr": {
        "conflict": "Neka mjesto gdje se izvori razlikuju bude napetost videa; pokaži obje strane prije nego što prosudiš.",
        "open": "Nijedan pročitani izvor na ovo ne odgovara, pa sama potraga može biti priča: {q}",
        "careful": "Zadrži ogradu izvora: on ovo ne tvrdi kao sigurno.",
        "chapters": "Postavi prvo pitanje na početku, ostala obradi redom, a na prvo odgovori na kraju: {q}",
        "temperature": "Krupni kadar termometra na mjestu gdje je to važno: {q}",
        "time": "Ubrzana snimka ili kadrovi s datumom koji pokazuju koliko traje: {q}",
        "graphic": "Jednostavan grafički prikaz navedene vrijednosti, s izvorom i datumom: {q}",
        "both": "Obje tvrdnje jedna uz drugu na jednom prikazu, svaka s izvorom i datumom.",
        "own": "Vlastiti krupni kadrovi onoga o čemu pitanje govori: {q}",
        "quote": "Citirane riječi kao tekst na ekranu, s imenom i datumom izvora.",
        "health": "Dotiče zdravlje: osloni se na medicinski ili službeni izvor, ne obećavaj učinak i ne navodi dozu.",
        "food": "Dotiče ono što ljudi beru ili jedu: video nikad ne zamjenjuje određivanje vrste kod stručnjaka, i to napiši na ekranu.",
        "chemicals": "Dotiče kemikalije ili otrove: provjeri oznaku i službena pravila te pokaži potrebnu zaštitu.",
        "safety": "Dotiče toplinu, tlak, struju ili alat: pokaži siguran način i izostavi korake koje je opasno ponavljati.",
        "law": "Dotiče zakon ili dozvole: provjeri pravilo koje danas vrijedi kod tebe, na službenom izvoru.",
        "money": "Dotiče novac: ne obećavaj zaradu, a troškove navodi samo s izvorom i datumom.",
        "people": "Dotiče privatne osobe: izostavi imena i lica te traži pristanak prije nego što nekoga pokažeš.",
        "own_q": "Što si ovdje sam vidio, izmjerio ili pogriješio?",
        "judge_q": "Kojoj strani vjeruješ nakon vlastitog iskustva, i zašto?",
        "cover": "Obradi što citati o tome kažu, navedi izvor i reci što nije provjereno.",
        "cover_both": "Obradi obje tvrdnje i uvjete o kojima svaki izvor govori.",
        "cover_none": "Obradi ovo samo iz vlastitog iskustva ili ostavi otvoreno: ovdje za to nema izvora.",
    },
}
RISKS = {
    "health": r"health\w*|medic\w+|disease\w*|cancer|allerg\w+|dose|dosage|symptom\w*|infect\w+|therap\w+|spores?|"
              r"doses|dosing|intake|daily|a day|supplement\w*|tincture\w*|psilocyb\w*|psilocib\w*|"
              r"zdravl\w+|lije[kč]\w*|bolest\w*|rak|alergi\w+|doz[aeu]|simptom\w*|spor[ea]|unos\w*|dnevn\w*|uzima\w*|tinktur\w*",
    "food": r"forag\w+|wild (?:mushrooms?|fungi|plants?|species|berries|food)|edible\w*|poisonous|toxic\w*|look-?alikes?|"
            r"eat|eats|eaten|eating|ate|drink\w*|drank|teas?|raw|swallow\w*|"
            r"otrovn\w+|jestiv\w*|samonik\w+|branj\w+|brati|beru|sakuplja\w*|"
            r"jesti|jede\w*|piti|pije\w*|čaj\w*|sirov\w*",
    "chemicals": r"chemical\w*|pesticid\w*|fungicid\w*|bleach|peroxide|formal\w+|lime|chlorin\w*|acid|poison\w*|hydroxide\w*|lye|caustic\w*|"
                 r"ammonia|ethanol|methanol|alcohol\w*|solvent\w*|liquid nitrogen|petrol|gasoline|sul(?:ph|f)ur\w*|arsenic\w*|mercury (?:vapou?r|poison\w*|spill\w*)|cyanide\w*|"
                 r"kemikalij\w*|pesticid\w*|fungicid\w*|izbjeljiva\w+|peroksid\w*|vapn\w*|klor\w*|kiselin\w*|otrov\w*|"
                 r"hidroksid\w*|lužin\w*|kaustičn\w*|sod[aeu]|amonijak\w*|etanol\w*|metanol\w*|alkohol\w*|otapal\w*|"
                 r"tekuć\w* dušik\w*|benzin\w*|sumpor\w*|arsen(?:a|u|om|sk\w*)?|cijanid\w*",
    "safety": r"autoclav\w*|pressure|boil\w*|steam\w*|steril\w+|electric\w*|voltage|flam\w+|explos\w+|knife|saw|gas|burners?|"
              r"autoklav\w*|tlak\w*|kipu\w+|par[aeu]|struj\w+|napon\w*|zapaljiv\w*|eksploz\w+|nož\w*|pil[aeu]|plin\w*|plamen\w*",
    "law": r"law|laws|legal\w*|illegal\w*|permit\w*|licen[cs]e\w*|regulat\w+|banned|zakon\w*|dozvol\w+|propis\w*|zabran\w+|kazn\w+",
    "money": r"profit\w*|earn\w*|income|invest\w+|price\w*|costs?|loan\w*|zarad\w+|prihod\w*|ulag\w+|cijen\w+|trošk\w+|kredit\w*",
    "people": r"victim\w*|suspect\w*|child|children|minors?|patients?|neighbou?r\w*|"
              r"žrtv\w+|osumnjičen\w*|dijete|djeca|djec[ei]|maloljet\w+|pacijent\w*|susjed\w*",
}
_RISKS = {k: re.compile(rf"(?<!\w)(?:{v})(?!\w)", re.I) for k, v in RISKS.items()}
HOT, COLD = 60, -30                     # °C
_BY_AMOUNT = {"temperature": "temperature", "time": "time", "mass": "graphic", "volume": "graphic", "share": "graphic",
              "parts": "graphic", "pH": "graphic", "length": "graphic", "light": "graphic"}
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_NAME = re.compile(r"(?<![\w’'-])[^\W\d_][\w’'-]*")
_VOCABULARY = {w.casefold() for texts in TEXT.values() for t in texts.values() for w in _NAME.findall(t.replace("{q}", ""))}


def line(rule: str, language: str, based_on: Iterable[str], q: str = "", **more) -> dict:
    return {"type": "suggestion", "rule": rule, "text": TEXT[language][rule].format(q=q), "based_on": list(based_on), **more}


def of_question(claims: Sequence[Mapping], n: int) -> list[Mapping]:
    return [c for c in claims if f"q{n + 1}" in c["key_for"]]


def _kinds(claims: Iterable[Mapping]) -> dict[str, list[str]]:
    """Kind of amount -> the claims that state one."""
    out: dict[str, list[str]] = {}
    for c in claims:
        for a in amounts(c["text"], c["language"]):
            if a.what != "year" and c["id"] not in out.setdefault(a.what, []):
                out[a.what].append(c["id"])
    return out


def directions(questions: Sequence[str], claims: Sequence[Mapping], conflicts: Sequence[Mapping], language: str) -> list[dict]:
    out = [line("conflict", language, d["claims"]) for d in conflicts]
    if len(questions) > 1:
        out.append(line("chapters", language, [f"q{i + 1}" for i in range(len(questions))], questions[0]))
    for i, q in enumerate(questions):
        mine = of_question(claims, i)
        if not mine:
            out.append(line("open", language, [f"q{i + 1}"], q))
    careful = [c["id"] for c in claims if c["careful"] and c["key_for"]]
    return out + ([line("careful", language, careful)] if careful else [])


def visuals(questions: Sequence[str], claims: Sequence[Mapping], conflicts: Sequence[Mapping], language: str) -> list[dict]:
    """Each with `question`: the id of the question it belongs to."""
    out = []
    for i, q in enumerate(questions):
        mine, qid = of_question(claims, i), f"q{i + 1}"
        out.append(line("own", language, [qid], q, question=qid))
        rules: dict[str, list[str]] = {}
        for what, ids in _kinds(mine).items():
            rules.setdefault(_BY_AMOUNT.get(what, "graphic"), []).extend(ids)
        out += [line(rule, language, dict.fromkeys(ids), q, question=qid) for rule, ids in rules.items()]
        if mine:
            out.append(line("quote", language, [mine[0]["id"]], question=qid))
        ids = {c["id"] for c in mine}
        out += [line("both", language, d["claims"], question=qid) for d in conflicts if ids & set(d["claims"])]
    return out


def risks(questions: Sequence[str], claims: Sequence[Mapping], choice: Mapping, language: str) -> list[dict]:
    """From lists of words. A hit is a reason to look, no hit is no clearance."""
    places = [("topic", choice["topic"]["title"]), ("angle", choice["angle"]), ("audience", choice["audience"]), *((f"q{i + 1}", q) for i, q in enumerate(questions)), *((c["id"], c["text"]) for c in claims)]
    out = []
    for kind, pattern in _RISKS.items():
        hits = [(where, [w.casefold() for w in pattern.findall(text)] + (_hot(text) if kind == "safety" else [])) for where, text in places]
        hits = [(where, words) for where, words in hits if words]
        if hits:
            out.append(line(kind, language, [w for w, _ in hits], words=sorted({w for _, words in hits for w in words})))
    return out


def _hot(text: str) -> list[str]:
    return [a.as_written for a in amounts(text) if a.what == "temperature" and (a.high >= HOT or a.low <= COLD)]


def contents(allowed: Iterable[str]) -> tuple[set[str], set[str]]:
    """The numbers and words of all these texts. Made once, however many lines are compared with them."""
    allowed = " \n ".join(allowed)
    return set(_NUMBER.findall(allowed)), {w.casefold() for w in _NAME.findall(allowed)}


def unsupported(text: str, allowed: Iterable[str] | tuple[set[str], set[str]]) -> list[str]:
    """Numbers and names in `text` that `allowed` (quotes, and what the person wrote; or their `contents`) does not contain."""
    numbers, words = allowed if isinstance(allowed, tuple) else contents(allowed)
    out = [n for n in _NUMBER.findall(text) if n not in numbers]
    for m in _NAME.finditer(text):
        w = m.group()
        starts = not text[:m.start()].strip() or re.search(r"[.!?:]\s*$", text[:m.start()])
        if any(c.isupper() for c in w) and w.casefold() not in words and not (starts and w.casefold() in _VOCABULARY and w[1:] == w[1:].lower()):
            out.append(w)
    return out
