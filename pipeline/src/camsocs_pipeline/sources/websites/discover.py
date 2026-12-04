"""Which few pages of a society's site to read besides the home page (§14).

The LLM reads at most `extract.org.TEXT_BUDGET` (20k) characters per
organisation, so the pages are chosen for what they usually hold: **about**,
**join** / membership, **committee**, **contact**, **events**, **sponsors** /
partners. One page per kind, scored by the link's path (stronger) and its
anchor text, shallower paths first.

Only links inside the site are followed — the same host, and under the
starting path when the "website" is a sub-page of a bigger site (a society
page on a department's site must not lead to the department's own "about").
Never followed: files, login / account / members-only areas (Raven), feeds,
anchors on the same page, and anything when the home page says ``nofollow``.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

from camsocs_pipeline.sources.websites.page import Link

KINDS: dict[str, tuple[str, ...]] = {
    "about": (r"about", r"who[- ]?we[- ]?are", r"our[- ]?story", r"history", r"what[- ]?we[- ]?do"),
    "join": (
        r"join",
        r"become[- ]?a[- ]?member",
        r"sign[- ]?up",
        r"get[- ]?involved",
        r"freshers?",
    ),
    "committee": (
        r"committee",
        r"exec(utive)?",
        r"officers?",
        r"our[- ]?team",
        r"the[- ]?team",
        r"meet[- ]?the",
        r"who'?s[- ]?who",
        r"people",
    ),
    "contact": (r"contact", r"get[- ]?in[- ]?touch"),
    "events": (
        r"events?",
        r"calendar",
        r"what'?s[- ]?on",
        r"programme",
        r"fixtures",
        r"training",
        r"sessions",
    ),
    "sponsors": (
        r"sponsors?(hip)?",
        r"partners?(hips)?",
        r"work[- ]?with[- ]?us",
        r"corporate",
        r"supporters",
    ),
    # Pages that hold the facts a society page is read for beyond the
    # basics (ENG-285 coverage: research found them on these pages 2026-12-03).
    "membership": (
        r"memberships?",
        r"join([- ]?us)?",
        r"fees?",
        r"prices?",
        r"subscriptions?",
        r"subs",
    ),
    "faq": (
        r"faqs?",
        r"frequently[- ]?asked([- ]?questions)?",
        r"questions",
        r"useful[- ]?info(rmation)?",
        r"info(rmation)?",
    ),
    "novices": (
        r"novices?",
        r"novicing",
        r"beginners?",
        r"learn[- ]?to[- ]?\w+",
        r"try[- ]\w+",
        r"taster",
        r"trials?",
        r"selection",
        r"auditions?",
        r"why[- ]\w+",
    ),
    "termcard": (
        r"term[- ]?cards?",
        r"what'?s[- ]?on",
        r"programme",
        r"fixtures",
        r"events?",
        r"calendar",
        r"key[- ]?dates",
        r"diary",
        r"schedule",
        r"timetable",
        r"shows",
        r"season",
    ),
    "lists": (r"mailing[- ]?lists?", r"newsletters?", r"lists", r"subscribe"),
    "access": (
        r"accessib(le|ility)",
        r"access[- ]?(statement|page|guide|info)",
        r"access",
        r"disab(led|ility|ilities)",
        r"welfare",
        r"special[- ]?considerations",
    ),
    "kit": (r"kit", r"stash", r"equipment", r"gear", r"rental"),
    "regular": (
        r"practices?",
        r"rehearsals?",
        r"meetings?",
        r"classes",
        r"coaching",
        r"ensembles?",
        r"training",
        r"sessions",
    ),
    "constitution": (r"constitution", r"bye[- ]?laws"),
    "feedback": (
        r"feedback",
        r"suggestions?",
        r"have[- ]?your[- ]?say",
        r"anonymous",
        r"complaints?",
    ),
}
_COMPILED = {
    kind: re.compile(r"(?<![a-z])(" + "|".join(patterns) + r")(?![a-z])", re.I)
    for kind, patterns in KINDS.items()
}
_FILE = re.compile(
    r"\.(pdf|jpe?g|png|gif|webp|svg|zip|docx?|xlsx?|pptx?|mp[34]|ics|xml|rss|css|js)$", re.I
)
_PRIVATE = re.compile(
    r"(login|log-in|signin|sign-in|wp-admin|wp-login|account|my-account|members-only|"
    r"members-area|raven|auth|cart|checkout|basket|feed(?![a-z])|wp-json|xmlrpc|\?s=|/tag/|/category/"
    r"|/author/|/page/\d)",
    re.I,
)

#: Kinds in the order their pages are worth reading.
ORDER = (
    "about",
    "join",
    "committee",
    "contact",
    "events",
    "sponsors",
    "membership",
    "faq",
    "novices",
    "termcard",
    "lists",
    "access",
    "kit",
    "regular",
    "constitution",
    "feedback",
)
#: Pages read one link further: kinds the home page did not lead to, looked
#: for among the links of the pages it did (a "Mailing lists" page under
#: "Join", an FAQ under "About"). At most this many.
MAX_SECOND_HOP = 4
#: Paths about the past or other people (alumni, archives, news posts): a
#: weaker choice for any kind but "about".
_PAST = re.compile(
    r"(?<![a-z])(alumni|archives?|past|previous|old|news|blog|posts?)(?![a-z])", re.I
)
#: A home page's own file name: a site whose stated website is
#: ``…/home`` or ``…/index.html`` is the whole site, not a sub-page.
_HOME_FILE = re.compile(r"/(home|index|default)(\.(html?|php|aspx?|shtml))?/?$", re.I)


def _norm(url: str) -> str:
    parts = urlsplit(url)
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme, parts.netloc.lower(), path, parts.query, ""))


def in_scope(url: str, home: str) -> bool:
    """Same host (``www.`` aside) and, for a sub-page site, under its path."""
    target, base = urlsplit(url), urlsplit(home)
    host = target.netloc.lower().removeprefix("www.")
    if host != base.netloc.lower().removeprefix("www."):
        return False
    base_path = _HOME_FILE.sub("", base.path.rstrip("/") + "/").rstrip("/")
    if base_path and not (target.path == base_path or target.path.startswith(base_path + "/")):
        return False
    return not _FILE.search(target.path) and not _PRIVATE.search(f"{target.path}?{target.query}")


def choose_pages(
    home: str,
    links: list[Link],
    *,
    nofollow: bool = False,
    kinds: tuple[str, ...] = ORDER,
    taken: frozenset[str] = frozenset(),
) -> dict[str, str]:
    """``kind → url`` of the best page per kind (at most one each), among
    `kinds`, never one of the pages already `taken` (normalised URLs)."""
    if nofollow:
        return {}
    home_norm = _norm(home)
    best: dict[str, dict[str, float]] = {kind: {} for kind in kinds}
    for link in links:
        if not in_scope(link.url, home):
            continue
        target = _norm(link.url.split("#", 1)[0])
        if target == home_norm or target in taken:
            continue
        path = urlsplit(target).path
        depth = len([part for part in path.split("/") if part])
        for kind in kinds:
            pattern = _COMPILED[kind]
            score = 0.0
            if pattern.search(path.replace("_", "-")):
                score += 2
            if pattern.search(link.text):
                score += 1
            if not score:
                continue
            score -= 0.25 * max(depth - 1, 0)
            if link.region in ("nav", "header"):
                score += 0.25
            if kind != "about" and _PAST.search(path):
                score -= 1
            best[kind][target] = max(score, best[kind].get(target, score))
    # The strongest (kind, page) matches are taken first, each kind and each
    # page once: a "Mailing lists" page under /join/ is the lists page, and
    # two kinds that match one sort of page (events, term card) read two.
    ranked = sorted(
        (
            (-score, kinds.index(kind), target, kind)
            for kind, scores in best.items()
            for target, score in scores.items()
            if score > 0
        ),
    )
    chosen: dict[str, str] = {}
    used: set[str] = set()
    for _, _, target, kind in ranked:
        if kind not in chosen and target not in used:
            chosen[kind] = target
            used.add(target)
    return {kind: chosen[kind] for kind in kinds if kind in chosen}


def choose_second_hop(
    home: str, links: list[Link], *, found: set[str], read: set[str]
) -> dict[str, str]:
    """``kind → url`` one link further: for the kinds not `found` yet, the
    best page among `links` (those of the pages read), never one already
    `read`; at most `MAX_SECOND_HOP`."""
    missing = tuple(kind for kind in ORDER if kind not in found)
    chosen = choose_pages(home, links, kinds=missing, taken=frozenset(_norm(u) for u in read))
    return dict(list(chosen.items())[:MAX_SECOND_HOP])


__all__ = ["KINDS", "MAX_SECOND_HOP", "ORDER", "choose_pages", "choose_second_hop", "in_scope"]
