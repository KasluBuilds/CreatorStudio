"""Which language a text is written in: Croatian, English or German, by its small words. "" when that is not clear."""
import re
from collections import Counter

# Words the three languages do not share. Serbian and Bosnian share most of the Croatian ones and are not told apart.
_WORDS = {"hr": "je su se nije nisu koji koja koje što kao ili jer ali ako kada može samo zbog prema između već treba također bude biti od za na".split(),
          "en": "the of and to is are was that with for this from which by as have has not be it can".split(),
          "de": "der die das und ist sind nicht mit von den dem ein eine auf für wird werden auch sich bei oder zum zur".split()}
_WORD = re.compile(r"[^\W\d_]+")


def detect(text: str) -> str:
    words = [w.lower() for w in _WORD.findall(text[:60_000])]
    count = Counter(words)
    score = sorted(((sum(count[w] for w in known), sum(w in count for w in known), code) for code, known in _WORDS.items()), reverse=True)
    (best, kinds, code), (second, _, _) = score[:2]
    return code if best >= max(6, 0.06 * len(words), 3 * second) and kinds >= 4 else ""
