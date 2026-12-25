"""Which language a text is written in: Croatian, English or German, by its small words. "" when that is not clear."""
import re
from collections import Counter

_WORDS = {"hr": "je su se nije nisu koji koja koje što kao ili jer ali ako kada može samo zbog prema između već treba također bude biti od za na".split(),
          "en": "the of and to is are was that with for this from which by as have has not be it can".split(),
          "de": "der die das und ist sind nicht mit von den dem ein eine auf für wird werden auch sich bei oder zum zur".split()}
# Slovenian, Czech and Serbian use many of the small words above. One of these has to be there too; Bosnian and Montenegrin share most of them.
_CROATIAN = set("""prije poslije uvijek gdje tko također tijekom uvjet uvjeti uvjeta uvjetima tjedan tjedna tjedana stupanj stupnja stupnjeva vrijeme mjesto mjesta mjestu
dvije bijela bijele bijeli riječ riječi tijelo mlijeko cvijet primjer primjerice uopće opće općina tisuća tisuće vrijednost vrijednosti smjesa smjese mješavina svijet svijetu
svijeta lijepo lijek vrijedi cijeli cijela cijelo djeca dijelovi dijela članak sveučilište""".split())
_FAMILY = {"hr", "sr", "bs", "sh", "cnr", "me"}          # what looks like hr can be any of these
_WORD = re.compile(r"[^\W\d_]+")


def detect(text: str) -> str:
    words = [w.lower() for w in _WORD.findall(text[:60_000])]
    count = Counter(words)
    score = sorted(((sum(count[w] for w in known), sum(w in count for w in known), code) for code, known in _WORDS.items()), reverse=True)
    (best, kinds, code), (second, _, _) = score[:2]
    clear = best >= max(6, 0.06 * len(words), 3 * second) and kinds >= 4
    return code if clear and (code != "hr" or _CROATIAN & count.keys()) else ""


def agree(stated: str, detected: str) -> bool:
    """False only when both are known and cannot be the same language."""
    stated = stated.split("-")[0]
    return not stated or not detected or stated == detected or (detected == "hr" and stated in _FAMILY)
