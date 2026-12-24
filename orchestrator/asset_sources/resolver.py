"""From the editor's asset needs to usable media: the creator's own library, then local drawing, then outside search.

Nothing is approved here. A file that needs a decision about rights lands in the quarantine of the assets package
(`<workdir>/library`) and stays there until a named person attests it; the resolver only passes an attestation that a
person wrote on to `AssetLibrary.attest`, and only while the facts are still exactly those that person saw
(fingerprint). Outside files are downloaded only with `allow_external=True`.

Every need ends as `satisfied`, `quarantined` or `unmet`, always with reasons and with the candidates a person can
look at. A bad need, provider or file affects that need only; a broken work folder or a wrong path raises
`AssetSourceError`, because continuing would hide it.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import math
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from assets import (AcquisitionContext, AcquisitionPolicy, AssetCandidate, AssetError, AssetLibrary, AssetRecord,
                    AssetRequest, Category, LocalFolderProvider, MediaType, QuarantineLedger, RightsBasis, State,
                    UseContext, Watermark, acquire, sanitize_candidate, scrub)
from assets.acquisition import classify
from assets.rights import rights_fingerprint

from . import commons, graphics
from .manifest import build_manifest
from .probe import probe
from .problems import AssetSourceError

KINDS = ("b_roll", "title_card", "label", "diagram", "music", "sfx")
DRAWN = ("title_card", "label", "diagram")
SATISFIED, QUARANTINED, UNMET = "satisfied", "quarantined", "unmet"
MAX_CANDIDATES, MAX_DOWNLOAD_ATTEMPTS, STILL_SECONDS = 8, 3, 10
MAX_LOCAL_BYTES = 4_000_000_000
_CATEGORIES = {"b_roll": (Category.BROLL, Category.IMAGE), "music": (Category.MUSIC,), "sfx": (Category.SFX,),
               "title_card": (Category.GRAPHIC,), "label": (Category.GRAPHIC,), "diagram": (Category.GRAPHIC,)}
_MEDIA = {"b_roll": (MediaType.VIDEO, MediaType.IMAGE), "music": (MediaType.AUDIO,), "sfx": (MediaType.AUDIO,),
          "title_card": (MediaType.IMAGE,), "label": (MediaType.IMAGE,), "diagram": (MediaType.IMAGE,)}
_NOT_A_PERSON = frozenset("""ai agent anonymous anthropic assistant auto automat automated automatic automation bot chatgpt
    claude codex coordinator copilot creator cursor deepseek fable gemini gpt grok haiku human llama llm machine mistral model
    nobody openai opus orchestrator owner person pipeline planner resolver reviewer robot script session somebody someone
    sonnet subagent supervisor system tool unknown user verifier worker""".split())
_ATTESTATION_KEYS = {"asset_id", "fingerprint", "verifier", "method", "note", "watermark_checked"}


def _sound(value: Any) -> bool:
    """False for text with lone surrogates, which JSON can carry but no file can store."""
    try:
        str(value).encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def name_problem(name: str) -> str:
    """Why `name` does not look like a person's first and last name, or "". It can never prove that it is one."""
    split = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)
    tool = next((w for text in (name, split) for w in re.findall(r"[^\W\d_]+", text) if w.casefold() in _NOT_A_PERSON), "")
    if tool:
        return f"the verifier must be a named person; the word {tool!r} is reserved for tools and roles (if it is part of " \
               "your real name, write the name without it)"
    if len(re.findall(r"[^\W\d_]{2,}", name)) < 2:
        return "the verifier must be a person's first and last name"
    return ""


# ---- data ------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Need:
    need_id: str
    kind: str
    description: str
    keywords: tuple
    duration_frames: int
    title: str                # exact on-screen text, when the caller gives one
    data: Any                 # diagram data, see graphics.diagram

    @property
    def key(self) -> str:
        """Identity across runs: the same id with other content is another need."""
        return hashlib.sha256(json.dumps([self.need_id, self.kind, self.description, self.keywords, self.title],
                                         ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


@dataclass(frozen=True)
class NeedOutcome:
    need_id: str
    kind: str
    status: str
    reasons: tuple = ()                          # {"code", "message"}
    asset_id: Optional[str] = None               # the satisfying or the quarantined asset
    candidates: tuple = ()                       # for a person: what was found and why it was or was not used
    attestation_template: Optional[dict] = None  # quarantined only: what a person fills in after checking

    def to_dict(self) -> dict:
        d = dataclasses.asdict(self)
        return {**d, "reasons": list(d["reasons"]), "candidates": list(d["candidates"])}


@dataclass(frozen=True)
class NeedsResult:
    manifest: dict
    outcomes: tuple
    problems: tuple = ()                         # findings that belong to no single need

    def to_dict(self) -> dict:
        return {"manifest": self.manifest, "outcomes": [o.to_dict() for o in self.outcomes], "problems": list(self.problems)}


def _reason(code: str, message: str = "") -> dict:
    return {"code": code, "message": " ".join(str(message).split())[:400]}


def _parse_need(raw: Any, index: int) -> Need:
    get = raw.get if isinstance(raw, Mapping) else lambda k, default=None: getattr(raw, k, default)
    need_id, kind, text, words = get("need_id"), get("kind"), get("description") or "", get("keywords") or ()
    frames, title = get("duration_frames"), get("title") or ""
    if not isinstance(need_id, str) or not 0 < len(need_id) <= 100:
        raise AssetSourceError("NEED_INVALID", f"needs[{index}] has no usable need_id")
    problem = ("kind must be one of " + ", ".join(KINDS) if kind not in KINDS else
               "description and title must be text" if not isinstance(text, str) or not isinstance(title, str) else
               "the text contains characters that cannot be stored" if not all(map(_sound, (need_id, text, title))) else
               "keywords must be a list of text" if not isinstance(words, (list, tuple))
               or not all(isinstance(k, str) and _sound(k) for k in words) else
               "duration_frames must be a positive integer" if type(frames) is not int or frames < 1 else "")
    if problem:
        raise AssetSourceError("NEED_INVALID", problem)
    return Need(need_id, kind, text.strip(), tuple(k.strip() for k in words if k.strip()), frames, title.strip(), get("data"))


# ---- matching --------------------------------------------------------------------------------------------------
def _words(text: str) -> set[str]:
    """Words without case and accents ("Šljive" == "sljive")."""
    return {w for w in re.findall(r"\w+", _fold(text)) if len(w) > 2}


def match(need: Need, title: str, tags: Iterable[str]) -> float:
    """0 = no relation, below 0.5 = weak (shown to a person, never used), 0.5 to 1 = fits. A drawn kind carries exact
    words, so only a picture with exactly that title fits."""
    if need.kind in DRAWN:
        wanted = need.title or need.description
        return 1.0 if wanted and " ".join(title.casefold().split()) == " ".join(wanted.casefold().split()) else 0.0
    have = _words(" ".join([title, *tags]))
    keys = [w for w in map(_words, need.keywords) if w]
    if keys:
        return sum(k <= have for k in keys) / len(keys)
    want = _words(need.description)
    return len(want & have) / len(want) if want else 0.0


def private_words(terms: Any) -> list[tuple[str, bool]]:
    """(folded word, may it also match inside a longer word) for every word of every private term. From three letters
    on a word matches anywhere ("Kovač" in "Kovačeva", "ana" in "AnaKovac", but also in "banana": rather one keyword too
    few). From four letters on a final vowel is dropped first, because Croatian endings replace it. One or two letters
    match only a whole word."""
    if isinstance(terms, (str, bytes)) or not isinstance(terms, (list, tuple, set, frozenset)) \
            or not all(isinstance(t, str) for t in terms):
        raise AssetSourceError("PRIVATE_TERMS_INVALID", "private_terms must be a list of text")
    out = []
    for term in terms:
        words = _parts(term)
        if not words:
            raise AssetSourceError("PRIVATE_TERMS_INVALID", "a private term has no letters or digits")
        for w in {*words, "".join(words)}:
            stem = w[:-1] if len(w) > 3 and w[-1] in "aeiou" else w
            out.append((stem, len(stem) > 2))
    return out


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold().replace("đ", "d"))
    return "".join(c for c in text if not unicodedata.combining(c))


def _parts(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", _fold(text))


def _is_private(text: str, private: Sequence[tuple[str, bool]]) -> bool:
    whole = {*_parts(text), *_parts(text.replace("-", "")),
             *_parts(re.sub(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])|(?<=[a-zčćžšđ])(?=[A-ZČĆŽŠĐ])", " ", text))}
    return any(p in whole or (inside and any(p in w for w in whole)) for p, inside in private)


def search_words(need: Need, private: Sequence[tuple[str, bool]]) -> list[str]:
    """What may leave this computer: up to three keywords, in exactly the form in which they are sent and in which they
    were compared with the private words. Never the description."""
    sent = [commons.search_terms(AssetRequest(keywords=[k])) for k in need.keywords]
    return [t for t in sent if t and not _is_private(t, private)][:3]


# ---- small file helpers ----------------------------------------------------------------------------------------
def _read_json(path: Path | str, code: str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise AssetSourceError(code, f"{Path(path).name}: {type(e).__name__}") from None


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class _Offline:
    def fetch(self, request):
        raise RuntimeError("no transport was supplied")


# ---- the run ---------------------------------------------------------------------------------------------------
class _Run:
    def __init__(self, workdir, library, providers, allow_external, transport, size, rate, private_terms, runner, today):
        self.workdir = Path(workdir).resolve()
        self.size, self.rate, self.runner = size, rate, runner
        self.today, self.private, self.allow_external = today, private_words(private_terms), allow_external
        self.problems: list[dict] = []
        self.used: set[str] = set()
        self.entries: list[dict] = []
        self.searches: dict[tuple, list] = {}
        self.local, self.remote = [], []
        try:
            self.own = AssetLibrary(self.workdir / "library")
            self.libraries = [self.own]
            if isinstance(library, AssetLibrary):
                self.libraries.insert(0, library)
            elif library is not None:
                folder = Path(library)
                if not folder.is_dir():
                    raise AssetSourceError("LIBRARY_NOT_FOUND", f"the asset library folder {folder.name!r} does not exist")
                if (folder / "index.json").exists():
                    self.libraries.insert(0, AssetLibrary(folder))
                else:
                    self.local.append(LocalFolderProvider(folder.resolve()))
            self.ledger = QuarantineLedger(self.own.root)
        except AssetError as e:
            raise AssetSourceError("LIBRARY_DAMAGED", scrub(e)) from None
        for p in providers:
            (self.local if isinstance(p, LocalFolderProvider) else self.remote).append(p)
        self.transport = transport or next((t for t in (getattr(p, "transport", None) for p in self.remote) if t), None)
        self.links_path = self.workdir / "need_links.json"
        self.links = _read_json(self.links_path, "WORKDIR_STATE_DAMAGED") if self.links_path.exists() else {}
        if not isinstance(self.links, dict) or not all(isinstance(v, list) for v in self.links.values()):
            raise AssetSourceError("WORKDIR_STATE_DAMAGED", self.links_path.name)

    # -- attestations written by a person --
    def attest(self, given: Any) -> None:
        if isinstance(given, (str, Path)):
            given = _read_json(given, "ATTESTATIONS_UNREADABLE")
        if not isinstance(given, (list, tuple)):
            raise AssetSourceError("ATTESTATIONS_UNREADABLE", "attestations must be a list")
        for i, a in enumerate(given):
            why = self._attest_one(a)
            if why:
                name = a.get("asset_id") if isinstance(a, Mapping) else None
                self.problems.append(_reason("ATTESTATION_NOT_ACCEPTED", f"entry {i} ({name}): {why}"))

    def _attest_one(self, a: Any) -> str:
        if not isinstance(a, Mapping) or set(a) != _ATTESTATION_KEYS:
            return "it needs exactly " + ", ".join(sorted(_ATTESTATION_KEYS))
        if not all(isinstance(a[k], str) and a[k].strip() for k in _ATTESTATION_KEYS - {"watermark_checked"}):
            return "asset_id, fingerprint, verifier, method and note must be filled in"
        if not all(map(_sound, a.values())):
            return "it contains characters that cannot be stored"
        why = name_problem(a["verifier"])
        if why:
            return why
        if a["watermark_checked"] is not True:
            return "watermark_checked must be true: look at the file first"
        try:
            rec = self.own.get(a["asset_id"])
        except KeyError:
            return "there is no such asset in the work folder"
        if any(x.verifier == a["verifier"].strip()[:200] and x.note == a["note"].strip()[:2000] for x in rec.attestations):
            return ""                                                   # the same file is given again on every run
        method = self._template(rec)["method"]
        if a["method"] != method:                                       # checked before anything is changed on disk
            return f"the method for this asset is {method!r}"
        if a["fingerprint"] != rights_fingerprint(rec):
            return "the rights facts changed since this was written; check the asset again"
        try:
            if rec.watermark_status is not Watermark.CLEAR:
                self.own.update_rights(rec.asset_id, watermark_status=Watermark.CLEAR)
            rec = self.own.attest(rec.asset_id, a["verifier"], a["method"], a["note"])
        except (AssetError, ValueError) as e:
            return scrub(e)
        return "" if rec.state is State.APPROVED else f"recorded, but the asset is still held: {rec.state_reason}"

    # -- one need --
    def resolve(self, need: Need) -> NeedOutcome:
        reasons: list[dict] = []
        seen: list[dict] = []
        pending = self._from_libraries(need, reasons, seen)
        if isinstance(pending, NeedOutcome):
            return pending
        local = self._from_folders(need, reasons, seen)
        if isinstance(local, NeedOutcome):
            return local
        pending = pending or local
        if need.kind in DRAWN:
            done = self._draw(need, reasons)
            if done:
                return NeedOutcome(need.need_id, need.kind, SATISFIED, tuple(reasons), done, tuple(seen))
        if pending is None and need.kind not in ("title_card", "label"):
            found = self._from_outside(need, reasons, seen)
            if isinstance(found, NeedOutcome):
                return found
            pending = found
        if pending:
            lib, rec = pending
            reasons.append(_reason("NEEDS_ATTESTATION", f"held in quarantine: {rec.state_reason}"))
            return NeedOutcome(need.need_id, need.kind, QUARANTINED, tuple(reasons), rec.asset_id, tuple(seen),
                               self._template(rec) if lib is self.own else None)
        if not reasons:
            reasons.append(_reason("NOTHING_FOUND", "no source has a suitable asset"))
        return NeedOutcome(need.need_id, need.kind, UNMET, tuple(reasons), None, tuple(seen))

    @staticmethod
    def _template(rec: AssetRecord) -> dict:
        method = "user_declaration" if rec.rights_basis is RightsBasis.USER_OWNED else "human_review"
        return {"asset_id": rec.asset_id, "fingerprint": rights_fingerprint(rec), "verifier": "", "method": method,
                "note": "", "watermark_checked": False}

    def _record_summary(self, lib: AssetLibrary, rec: AssetRecord, score: float) -> dict:
        return {"provider": rec.source or "library", "title": rec.title, "asset_id": rec.asset_id, "status": rec.state.value,
                "path": str(lib.root / rec.file_path if rec.managed_copy else Path(rec.file_path or "")),
                "sha256": rec.checksum_sha256, "license_name": rec.license_name, "license_url": rec.license_url,
                "creator": rec.creator, "source_url": rec.source_url, "attribution": rec.attribution_text,
                "match": round(score, 2), "reasons": [r for r in rec.state_reason.split("; ") if r]}

    def _from_libraries(self, need: Need, reasons: list, seen: list):
        linked = self.links.get(need.key, [])
        found = []
        for lib in self.libraries:
            for rec in lib.all():
                score = 1.0 if lib is self.own and rec.asset_id in linked else \
                    match(need, rec.title, rec.tags) if rec.category in _CATEGORIES[need.kind] else 0.0
                if score > 0 and rec.media_type in _MEDIA[need.kind]:
                    found.append((lib, rec, score))
        found.sort(key=lambda f: (-f[2], f[1].asset_id))
        pending = None
        for lib, rec, score in found:
            if len(seen) < MAX_CANDIDATES:
                seen.append(self._record_summary(lib, rec, score))
            if score < 0.5 or rec.state is State.REJECTED:
                continue
            if rec.state is State.QUARANTINED:
                pending = pending or (lib, rec)
                continue
            done = self._use(need, lib, rec, reasons)
            if done:
                return NeedOutcome(need.need_id, need.kind, SATISFIED, tuple(reasons), done, tuple(seen))
        return pending

    def _use(self, need: Need, lib: AssetLibrary, rec: AssetRecord, reasons: list) -> Optional[str]:
        """Add an approved record to the manifest, or say why it cannot be used for this need."""
        if rec.asset_id in self.used:
            reasons.append(_reason("ALREADY_USED", f"{rec.asset_id} already serves another need"))
            return None
        if not lib.cleared_for(rec.asset_id, UseContext()):
            reasons.append(_reason("NOT_CLEARED", f"{rec.asset_id}: rights or file check failed"))
            return None
        path = lib.root / rec.file_path if rec.managed_copy else Path(rec.file_path)
        owned = rec.rights_basis is RightsBasis.USER_OWNED
        origin = {Category.MUSIC: "music", Category.SFX: "sfx", Category.GRAPHIC: "graphic"}.get(
            rec.category, "other_recording" if owned else "stock_footage")
        credit = next((o.removeprefix("attribution: ") for o in lib.obligations(rec.asset_id, UseContext())
                       if o.startswith("attribution: ")), "")
        try:
            self._enter(need, rec.asset_id, path, rec.checksum_sha256, origin, "creator_owned" if owned else "attested",
                        rec.media_type, title=rec.title, creator=rec.creator, license_name=rec.license_name,
                        license_url=rec.license_url, source_url=rec.source_url, attribution=credit, provenance=None)
        except AssetSourceError as e:
            reasons.append(_reason(e.code, f"{rec.asset_id}: {e.message}"))
            return None
        return rec.asset_id

    def _enter(self, need: Need, asset_id: str, path: Path, sha256: str, origin: str, rights: str, media: MediaType, **facts):
        m = probe(path, self.runner)
        still, timeline = media is MediaType.IMAGE, Fraction(*self.rate)
        if still:
            rate, frames = timeline, max(2 * need.duration_frames, math.ceil(STILL_SECONDS * timeline))
        elif media is MediaType.VIDEO:
            if m.has_video and m.rate is None:
                raise AssetSourceError("VARIABLE_FRAME_RATE", "the frame rate is not constant or not known")
            rate, frames = m.rate, m.frames
        else:
            rate, frames = timeline, math.floor((m.duration_s or 0) * timeline)
        if (media is MediaType.AUDIO and not m.has_audio) or (media is not MediaType.AUDIO and not m.has_video):
            raise AssetSourceError("MEDIA_MISMATCH", f"the file has no {media.value} content")
        if not frames:
            raise AssetSourceError("DURATION_UNKNOWN", "the length could not be read")
        if Fraction(frames) / rate < Fraction(need.duration_frames) / timeline:
            raise AssetSourceError("TOO_SHORT", f"{float(frames / rate):.2f} s, needed {float(need.duration_frames / timeline):.2f} s")
        warnings = []
        if m.has_video and origin != "graphic" and (m.width or 0) < self.size[0] and (m.height or 0) < self.size[1]:
            warnings.append("LOW_RESOLUTION")                 # it has to be enlarged to reach the frame
        if m.has_video and m.width and m.height and abs(m.width * self.size[1] / (m.height * self.size[0]) - 1) > 0.02:
            warnings.append("DOES_NOT_FILL_FRAME")            # another shape than the frame: bars stay unless it is zoomed
        self.used.add(asset_id)
        self.entries.append({
            "source_id": asset_id if len(asset_id) <= 32 else "ast-" + hashlib.sha256(asset_id.encode()).hexdigest()[:20],
            "asset_id": asset_id, "need_id": need.need_id, "kind": need.kind, "keywords": list(need.keywords),
            "path": str(path), "content_hash": sha256, "origin": origin, "rights": rights, "is_still": still,
            "has_video": m.has_video and media is not MediaType.AUDIO, "has_audio": m.has_audio and not still,
            "frame_rate": {"num": rate.numerator, "den": rate.denominator}, "duration_frames": int(frames),
            "width": m.width, "height": m.height, "warnings": warnings, **facts})

    # -- drawing --
    def _draw(self, need: Need, reasons: list) -> Optional[str]:
        text = need.title or need.description
        try:
            if need.kind == "diagram":
                spec = need.data if need.data is not None else graphics.parse_diagram(need.description)
                if spec is None:
                    raise AssetSourceError("DIAGRAM_NEEDS_DATA", "the description holds no steps, comparison or numbers; "
                                                                 "nothing is invented")
                draw: Callable = lambda out: graphics.diagram(spec, out, size=self.size, runner=self.runner)
            else:
                spec = text
                make = graphics.title_card if need.kind == "title_card" else graphics.label
                draw = lambda out: make(text, out, size=self.size, runner=self.runner)
            ident = hashlib.sha256(json.dumps([need.need_id, need.kind, spec, self.size, graphics.GENERATOR_VERSION],
                                              sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:20]
            asset_id = f"gen-{ident}"
            if asset_id in self.used:
                raise AssetSourceError("NEED_INVALID", "the same need is listed twice")
            graphic = self._draw_checked(asset_id, draw)
            self._enter(need, asset_id, Path(graphic["path"]), graphic["sha256"], "graphic", "generated_local",
                        MediaType.IMAGE, title=text, creator="", license_name="", license_url="", source_url="",
                        attribution="", provenance=graphic["provenance"])
        except AssetSourceError as e:
            reasons.append(_reason(e.code, e.message))
            return None
        reasons.append(_reason("GENERATED_LOCALLY", "drawn on this computer from the "
                               + ("given data" if need.kind == "diagram" else "title" if need.title else "description")))
        return asset_id

    def _draw_checked(self, asset_id: str, draw: Callable) -> dict:
        """Draw, then keep the file under a name that contains its content hash. A picture of an earlier run is used only
        if it is byte for byte what was just drawn: a file or record lying in the work folder proves nothing."""
        folder = self.workdir / "generated"
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder, prefix=".new-") as tmp:
            graphic = draw(Path(tmp) / "picture.png")
            data = Path(graphic.path).read_bytes()
        png = folder / f"{asset_id}-{graphic.sha256[:12]}.png"
        try:
            with open(png, "xb") as f:
                f.write(data)
        except FileExistsError:
            if png.read_bytes() != data:
                raise AssetSourceError("GENERATED_FILE_CHANGED", f"{png.name} is not what was drawn; move it away") from None
        graphic = dataclasses.replace(graphic, path=str(png))
        try:
            graphics.write_provenance(graphic)
        except AssetSourceError as e:
            raise AssetSourceError("GENERATED_FILE_CHANGED", e.message) from None
        return graphic.to_dict()

    # -- candidates --
    def _search(self, provider: Any, request: AssetRequest, limit: int) -> list[AssetCandidate]:
        """Provider code and data are untrusted: a failure is a recorded problem, never an exception."""
        name = str(getattr(provider, "name", "provider"))
        key = (id(provider), tuple(request.keywords), request.description, tuple(request.media_types), tuple(request.categories))
        if key in self.searches:
            return self.searches[key]
        out: list[AssetCandidate] = []
        try:
            for c in list(provider.search(request, limit)):
                try:
                    out.append(sanitize_candidate(c))
                except (AssetError, AttributeError, TypeError):
                    self.problems.append(_reason("CANDIDATE_MALFORMED", name))
        except Exception as e:
            self.problems.append(_reason("PROVIDER_FAILED", f"{name}: {scrub(f'{type(e).__name__}: {e}')}"))
        self.searches[key] = out
        return out

    def _candidate_summary(self, c: AssetCandidate, score: Optional[float], details: Mapping) -> tuple[dict, str]:
        cl = classify(c, UseContext(), self.today)
        d = {"provider": c.provider, "external_id": c.external_id, "title": c.title, "asset_id": None,
             "status": {"acquire": "can_be_acquired", "quarantine": "held", "reject": "rejected"}[cl.outcome],
             "source_url": c.source_url, "creator": c.creator, "license_name": c.claimed_license_name,
             "license_url": c.claimed_license_url, "attribution": c.claimed_attribution_text, "media_type": c.media_type.value,
             "match": None if score is None else round(score, 2), "reasons": cl.reasons, "notes": c.notes}
        d.update({k: details[k] for k in ("width", "height", "size", "duration_s", "licence_short_name") if k in details})
        return d, cl.outcome

    def _acquire(self, need: Need, c: AssetCandidate, policy: AcquisitionPolicy, transport, reasons: list, details: Mapping):
        """Into quarantine through the assets package. Returns (library, record), a NeedOutcome, or None."""
        item = acquire(c, self.own, transport, AcquisitionContext(policy, today=self.today), self.ledger)
        if item.outcome not in ("acquired", "duplicate"):
            reasons.append(_reason("ACQUISITION_" + item.outcome.upper(), f"{c.title}: {', '.join(item.reasons)} {item.detail}"))
            return None
        rec = self.own.get(item.asset_id)
        if item.outcome == "acquired" and details.get("sha1"):
            with open(self.own.root / rec.file_path, "rb") as f:
                same = hashlib.file_digest(f, "sha1").hexdigest() == details["sha1"]
            if not same:
                rec = self.own.reject(rec.asset_id, "the file differs from the sha1 its source page states")
        if rec.state is State.REJECTED:
            reasons.append(_reason("ASSET_REJECTED", f"{rec.asset_id}: {rec.state_reason}"))
            return None
        if rec.asset_id not in self.links.setdefault(need.key, []):
            self.links[need.key].append(rec.asset_id)
            write_json(self.links_path, self.links)
        if rec.state is State.APPROVED:
            done = self._use(need, self.own, rec, reasons)
            return NeedOutcome(need.need_id, need.kind, SATISFIED, tuple(reasons), done) if done else None
        return self.own, rec

    def _from_folders(self, need: Need, reasons: list, seen: list):
        request = AssetRequest(description="" if need.keywords else need.description, keywords=list(need.keywords),
                               media_types=list(_MEDIA[need.kind]), categories=list(_CATEGORIES[need.kind]))
        found = [(match(need, c.title, c.tags), c) for p in self.local for c in self._search(p, request, 200)]
        for score, c in sorted((f for f in found if f[0] > 0), key=lambda f: (-f[0], f[1].external_id)):
            summary, outcome = self._candidate_summary(c, score, {})
            if len(seen) < MAX_CANDIDATES:
                seen.append(summary)
            if score < 0.5 or outcome != "acquire":
                continue
            got = self._acquire(need, c, AcquisitionPolicy(max_bytes=MAX_LOCAL_BYTES), _Offline(), reasons, {})
            if got:
                return dataclasses.replace(got, candidates=tuple(seen)) if isinstance(got, NeedOutcome) else got
        return None

    def _from_outside(self, need: Need, reasons: list, seen: list):
        if not self.remote:
            reasons.append(_reason("NO_EXTERNAL_PROVIDER", "nothing suitable was found locally and no outside source is set up"))
            return None
        words = search_words(need, self.private)
        if not words:
            reasons.append(_reason("NO_SEARCH_WORDS", "there is no keyword that may be sent to an outside source"))
            return None
        found: list[tuple[AssetCandidate, Mapping]] = []
        for p in self.remote:
            for query in (words, words[:1]):                          # all words first, then only the leading one
                request = AssetRequest(keywords=query, media_types=list(_MEDIA[need.kind]), categories=list(_CATEGORIES[need.kind]))
                hits = self._search(p, request, 10)
                if hits:
                    break
            details = getattr(p, "details", None)
            found += [(c, (details or {}).get(c.external_id, {})) for c in hits]
        attempts, wanted_s = 0, need.duration_frames / Fraction(*self.rate)
        usable = []
        for c, d in found:
            summary, outcome = self._candidate_summary(c, None, d)
            length = d.get("duration_s")
            if outcome == "acquire" and c.media_type is not MediaType.IMAGE and length and length < wanted_s:
                outcome, summary["status"], summary["reasons"] = "short", "too_short", ["TOO_SHORT"]
            seen.append(summary)
            if outcome == "acquire":
                usable.append((c, d))
        usable.sort(key=lambda x: 0 < (x[1].get("width") or 0) < self.size[0] / 2)        # small pictures last
        seen.sort(key=lambda s: s["status"] not in ("can_be_acquired", "approved", "quarantined"))
        del seen[MAX_CANDIDATES:]
        if not usable:
            reasons.append(_reason("NO_USABLE_CANDIDATE", f"{len(found)} candidate(s) found, none with a clear free licence"))
            return None
        if not self.allow_external:
            reasons.append(_reason("EXTERNAL_NOT_ALLOWED", f"{len(usable)} candidate(s) could be fetched for review, but "
                                                           "downloading was not allowed"))
            return None
        if self.transport is None:
            reasons.append(_reason("NO_TRANSPORT", "downloading was allowed but no transport was supplied"))
            return None
        hosts = {p.name: frozenset(getattr(p, "file_hosts", ())) for p in self.remote if isinstance(getattr(p, "name", None), str)}
        for c, d in usable[:MAX_DOWNLOAD_ATTEMPTS]:
            got = self._acquire(need, c, AcquisitionPolicy(provider_hosts=hosts), self.transport, reasons, d)
            if got:
                for s in seen:
                    if (s["provider"], s.get("external_id")) == (c.provider, c.external_id) and not isinstance(got, NeedOutcome):
                        s.update(asset_id=got[1].asset_id, status=QUARANTINED, sha256=got[1].checksum_sha256,
                                 path=str(self.own.root / got[1].file_path))
                return dataclasses.replace(got, candidates=tuple(seen)) if isinstance(got, NeedOutcome) else got
        return None


def _rate(value: Any) -> tuple[int, int]:
    try:
        f = Fraction(value) if isinstance(value, (int, str)) else Fraction(*value)
    except (TypeError, ValueError, ZeroDivisionError):
        f = Fraction(0)
    if not 1 <= f <= 240:
        raise AssetSourceError("FRAME_RATE_INVALID", repr(value))
    return f.numerator, f.denominator


def resolve_needs(needs: Iterable[Any], *, workdir: Path | str, library: AssetLibrary | Path | str | None = None,
                  providers: Sequence[Any] = (), attestations: Any = None, allow_external: bool = False,
                  transport: Any = None, size: tuple[int, int] = (1920, 1080), frame_rate: Any = (25, 1),
                  private_terms: Sequence[str] = (), runner: Any = None, today: str = "") -> NeedsResult:
    """See the module description. `needs`: dicts or `editor.AssetNeed` objects; `title` (exact on-screen words) and
    `data` (diagram data) are optional extras. `library`: an AssetLibrary, its folder, or a folder of files with
    `.rights.json` sidecars. `attestations`: a JSON file or list of filled-in templates. `size` and `frame_rate` are
    those of the timeline. `private_terms`: a list of names or titles that must not be sent out. Running again with the same
    `workdir` continues: nothing is downloaded twice, and a picture is redrawn only to check the file of the earlier run."""
    if isinstance(needs, (str, bytes, Mapping)) or not isinstance(needs, Iterable):
        raise AssetSourceError("NEEDS_INVALID", "needs must be a list")
    if tuple(size) not in graphics.SIZES:
        raise AssetSourceError("SIZE_NOT_SUPPORTED", f"{size!r}; possible are {graphics.SIZES}")
    rate = _rate(frame_rate)
    run = _Run(workdir, library, providers, allow_external is True, transport, tuple(size), rate, private_terms, runner,
               today or dt.date.today().isoformat())
    if attestations is not None:
        run.attest(attestations)
    outcomes, ids = [], set()
    for i, raw in enumerate(needs):
        name = raw.get("need_id") if isinstance(raw, Mapping) else getattr(raw, "need_id", None)
        kind = raw.get("kind") if isinstance(raw, Mapping) else getattr(raw, "kind", None)
        name = name if isinstance(name, str) and name and _sound(name) else f"needs[{i}]"
        kind = kind if isinstance(kind, str) and _sound(kind) else "?"
        try:
            if name in ids:
                raise AssetSourceError("NEED_INVALID", "the same need_id is listed twice")
            ids.add(name)
            outcomes.append(run.resolve(_parse_need(raw, i)))
        except AssetSourceError as e:
            outcomes.append(NeedOutcome(name, kind, UNMET, (_reason(e.code, e.message),)))
        except (AssetError, OSError) as e:
            outcomes.append(NeedOutcome(name, kind, UNMET, (_reason("ASSET_ERROR", scrub(f"{type(e).__name__}: {e}")),)))
        except (ValueError, TypeError, OverflowError, RecursionError) as e:      # data nobody foresaw, in this need only
            outcomes.append(NeedOutcome(name, kind, UNMET, (_reason("NEED_INVALID", f"unusable data ({type(e).__name__})"),)))
    if run.ledger.entries():
        run.ledger.save()
    return NeedsResult(build_manifest(run.entries, tuple(size), rate), tuple(outcomes), tuple(run.problems))
