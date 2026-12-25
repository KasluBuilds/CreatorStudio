"""What kind of source a page is, and why this is said. It maps onto the address rules of `research`; hints weaker than an
address (an index, the page's own words) are used only where those rules know nothing, and the reason says so."""
from __future__ import annotations

from typing import Iterable

from research.models import SourceType as T
from research.sources import classify_page, hostname

PRIMARY, ACADEMIC, JOURNALISM, REFERENCE, COMMENTARY, SOCIAL, UNKNOWN = "primary", "academic", "journalism", "reference", "commentary", "social", "unknown"
_BY_TYPE = {T.OFFICIAL_DOCUMENTATION: PRIMARY, T.GOVERNMENT_INSTITUTIONAL: PRIMARY, T.PRIMARY_RESEARCH: ACADEMIC, T.PREPRINT: ACADEMIC,
            T.ACADEMIC_INSTITUTION: ACADEMIC, T.ORIGINAL_REPORTING: JOURNALISM, T.SECONDARY_REPORTING: JOURNALISM, T.REFERENCE_WORK: REFERENCE,
            T.OPINION_COMMENTARY: COMMENTARY, T.EXPERT_COMMENTARY: COMMENTARY, T.BLOG: COMMENTARY, T.PERSONAL_PAGE: COMMENTARY,
            T.SOCIAL_COMMUNITY: SOCIAL, T.VIDEO_PLATFORM: SOCIAL}
_COMMUNITY_HOSTS = {"news.ycombinator.com", "stackexchange.com", "stackoverflow.com", "lemmy.world"}       # not in the rules of `research`


def source_kind(url: str, final_url: str = "", *, declared: str | None = None, channels: Iterable[str] = (), page_type: str = "",
                journal: str = "") -> tuple[str, str]:
    """(kind, reason). `declared` and `channels` come from a `research_providers` report, the rest from the page itself."""
    host = hostname(final_url or url)
    if any(host == h or host.endswith("." + h) for h in _COMMUNITY_HOSTS) or "community" in channels:
        return SOCIAL, "a discussion site"
    c = classify_page(url, final_url or None)
    if c.source_type in _BY_TYPE:
        note = "; not peer reviewed" if c.source_type is T.PREPRINT else ""
        return _BY_TYPE[c.source_type], f"address rules: {c.source_type.value.replace('_', ' ')}{note}"
    listed = next((t for t in T if t.value == declared), None)
    if listed in _BY_TYPE:
        return _BY_TYPE[listed], f"the index that found it lists it as {listed.value.replace('_', ' ')}; not checked"
    if page_type.startswith("Opinion") or page_type.endswith("BlogPosting"):
        return COMMENTARY, f"the page calls itself {page_type}; not checked"
    if page_type in ("DiscussionForumPosting", "SocialMediaPosting", "QAPage"):
        return SOCIAL, f"the page calls itself {page_type}; not checked"
    if journal or page_type in ("ScholarlyArticle", "MedicalScholarlyArticle", "Thesis"):
        return ACADEMIC, f"the page names a journal ({journal}); not checked" if journal else f"the page calls itself {page_type}; not checked"
    if page_type.endswith("NewsArticle"):
        return JOURNALISM, f"the page calls itself {page_type}; not checked"
    if "news" in channels:
        return JOURNALISM, "found in an index of news sites; not checked"
    known = {T.PUBLISHER_PAGE: "the site belongs to a publisher or an institution, but what kind of page this is was not established",
             T.RESOLVER: "the address only points to another page"}
    return UNKNOWN, known.get(c.source_type, "neither the address nor the page says what it is")
