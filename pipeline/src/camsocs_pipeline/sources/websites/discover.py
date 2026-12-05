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
    "about": (
        r"about",
        r"who[- ]?we[- ]?are",
        r"our[- ]?story",
        r"history",
        r"what[- ]?we[- ]?do",
        # Whole words only: "introduction-room-ballot" is no about page.
        r"overview(?![-\w])",
        r"introduction(?![-\w])",
        r"the[- ]club(?![-\w])",
        r"our[- ]society(?![-\w])",
    ),
    "join": (
        r"join(ing)?",
        r"become[- ]?a[- ]?member",
        r"sign[- ]?up",
        r"get[- ]?involved",
        r"freshers?",
        # "Ring with us", "Row with us": the invitation is the join page.
        r"(ring|row|sing|dance|play|sail|climb|fly|ride|run|swim|cox|train|act)[- ]with[- ]us",
        r"volunteer(ing)?([- ]with[- ]us)?",
        r"how[- ]can[- ]i[- ]help",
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
    "contact": (
        r"contact",
        r"get[- ]?in[- ]?touch",
        r"find[- ]?us",
        r"follow[- ]?us",
        r"connect(ing)?",
        r"book[- ]?us",
        r"hire[- ]?us",
        r"enquir(y|ies)",
    ),
    "events": (
        r"events?",
        r"ents",
        r"calendar",
        r"what'?s[- ]?on",
        r"programme",
        r"fixtures",
        r"training",
        r"sessions",
        r"tastings?",
        r"concerts?",
        r"recitals?",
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
        # "Members" or "For members" as the page's own name: never a
        # members-only area (`_PRIVATE` keeps those out), nor a list of
        # honorary, life or past members.
        r"(?<![-\w])(?<!life )(?<!past )(?<!honorary )(?<!former )(?<!previous )"
        r"((for|current)[- ])?members(?![- ]?(only|area|login|portal)|[-/]\w)",
        r"join([- ]?us)?",
        r"fees?",
        r"prices?",
        r"costs?",
        r"subscriptions?",
        r"subs",
        # "Member" alone, as the page's whole name or path segment
        # (german-society.org/member), never "Member Awards".
        r"(?<![-\w ])member(?![-\w ]|/\w)",
    ),
    "faq": (
        r"faqs?",
        r"frequently[- ]?asked([- ]?questions)?",
        r"questions",
        # Not a bare "information": "JavaScript license information".
        r"(useful|general|key|more|further|practical|important)[- ]?info(rmation)?",
        r"info(rmation)?[- ]for",
        r"community[- ]polic(y|ies)",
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
        r"ents",
        r"calendar",
        r"key[- ]?dates",
        r"important[- ]?dates",
        r"pre-?season",
        r"diary",
        r"schedule",
        r"timetable",
        r"shows",
        r"season",
    ),
    # Crew, team and squad lists are rosters, not mailing lists.
    "lists": (
        r"mailing[- ]?lists?",
        r"newsletters?",
        r"(?<!crew[- ])(?<!team[- ])(?<!squad[- ])lists",
        r"subscribe",
    ),
    # Most specific first: between equal scores the earlier word wins.
    "access": (
        r"accessib(le|ility)",
        r"access[- ]?(statement|page|guide|info)",
        r"disab(led|ility|ilities)",
        r"access",
        r"welfare",
        r"special[- ]?considerations",
    ),
    "kit": (
        r"kit",
        r"stash",
        r"equipment",
        r"gear",
        r"rental",
        r"shop",
        r"web[- ]?store",
        r"merch(andise)?",
    ),
    "regular": (
        r"practices?",
        r"rehearsals?",
        r"meetings?",
        r"classes",
        r"coaching",
        r"ensembles?",
        r"training",
        r"sessions",
        r"dinners",
        r"bar",
        r"opening[- ]hours",
        r"shabbat",
    ),
    "constitution": (r"constitution", r"bye[- ]?laws", r"(club[- ])?documents?", r"governance"),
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
    r"members-area|raven|auth|cart|checkout|basket|feed(?![a-z])|wp-json|xmlrpc|\?s=|/tag/"
    r"|/author/|/page/\d|/my-(subscriptions?|orders?|bookings?|wallet|addresses|profile)(?![a-z]))",
    re.I,
)
#: A WordPress category archive: a listing of posts, never followed unless
#: the category is the society's events (``/category/events/``).
_CATEGORY = re.compile(r"/category/([^/?#]+)", re.I)
#: Pages never worth a slot: the site's legal and technical pages, and
#: pages about one person (a rower's results by id, a CRSid profile).
_NEVER = re.compile(
    r"[?&]\w*(rower|user|member|person|profile|player|athlete)\w*=\d+|/u/[a-z]+\d+(?=[/?]|$)",
    re.I,
)
#: The site's legal and technical pages, read on the path with its CamelCase
#: words split (`_CAMEL`: "PrivacyPolicy", "TermsAndConditions").
_LEGAL = re.compile(
    r"(?<![a-z])(privacy|cookies?|licen[cs]es?|disclaimer|sitemap"
    r"|terms[- ]?(of[- ]?(use|service)|and[- ]?conditions|[-&]?[- ]?conditions))(?![a-z])"
    r"|/(terms|t-?and-?c|tandc|legal)(?=[/?.]|$)",
    re.I,
)
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")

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
#: Pages a site is read to, at least, when its kinds leave room: the home
#: page's other navigation links fill up to this many (`fill_from_nav`). A
#: small society site's navigation is its table of contents.
MIN_PAGES = 8
#: The kind a page read only because the navigation links it is given.
NAV_KIND = "page"
#: Paths about the past or other people (alumni, archives, news posts): a
#: weaker choice for any kind but "about".
_PAST = re.compile(
    r"(?<![a-z])(alumni|archives?|past|previous|old|news|blog|posts?)(?![a-z])", re.I
)
#: A page of one past year or a page's copy ("2014-2015-productions",
#: "copy-of-2023-24"): never read only because the navigation links it.
_DATED = re.compile(r"(?<!\d)(19|20)\d{2}(?!\d)|(?<![a-z])copy[- ]of(?![a-z])", re.I)
#: A slug of more than this many words is a post's title, not a section of
#: the site: weaker for any kind than a page named by the kind's word.
_LONG_SLUG = 5
#: A home page's own file name: a site whose stated website is
#: ``…/home`` or ``…/index.html`` is the whole site, not a sub-page.
_HOME_FILE = re.compile(r"/(home|index|default)(\.(html?|php|aspx?|shtml|phtml|cfm|jsp))?/?$", re.I)


def _norm(url: str) -> str:
    parts = urlsplit(url)
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme, parts.netloc.lower(), path, parts.query, ""))


def _page_key(url: str) -> str:
    """A page as one page whatever its scheme, ``www.`` or trailing slash."""
    parts = urlsplit(url.split("#", 1)[0])
    return f"{_bare(parts.netloc)}{parts.path.rstrip('/')}?{parts.query}"


def _home_key(url: str) -> str:
    """`_page_key`, with a home file (``/index.html``, ``/home``) read as its
    directory: the home page read again under another name is no new page."""
    parts = urlsplit(url.split("#", 1)[0])
    path = _HOME_FILE.sub("/", parts.path)
    return _page_key(urlunsplit((parts.scheme, parts.netloc, path, parts.query, "")))


def _bare(netloc: str) -> str:
    return netloc.lower().split(":")[0].removeprefix("www.")


def registrable_domain(host: str) -> str:
    """The domain an owner registers (``penguinclub.org.uk`` for
    ``foh.penguinclub.org.uk``, ``cam.ac.uk`` for any college host)."""
    labels = _bare(host).split(".")
    if len(labels) >= 3 and labels[-2] in ("co", "org", "ac", "gov", "ltd", "me", "net", "sch"):
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def site_base(url: str) -> str:
    """The path a site at `url` is read under: empty for a whole site (a host
    root or its home file), else the sub-page's path."""
    return _HOME_FILE.sub("", urlsplit(url).path.rstrip("/") + "/").rstrip("/")


#: A document file read as a document (`websites.documents`), never as a page.
DOCUMENT_FILE = re.compile(r"\.pdf$", re.I)


def private_path(url: str, *, document: bool = False) -> bool:
    """Whether `url` is a page never followed: a file, a login or members'
    area, a feed, a tag or author archive, a category archive other than
    events, the site's legal pages, a page about one person. `document`: a
    PDF (`DOCUMENT_FILE`) is no file to refuse, every other rule holds."""
    parts = urlsplit(url)
    path_query = f"{parts.path}?{parts.query}"
    if document and DOCUMENT_FILE.search(parts.path):
        is_file = False
    else:
        is_file = bool(_FILE.search(parts.path))
    if (
        is_file
        or _PRIVATE.search(path_query)
        or _NEVER.search(path_query)
        or _LEGAL.search(_CAMEL.sub("-", path_query))
    ):
        return True
    category = _CATEGORY.search(parts.path)
    if category is None:
        return False
    slug = category.group(1)
    listing = _COMPILED["events"].search(slug) or _COMPILED["termcard"].search(slug)
    return not listing or bool(_PAST.search(slug))


def in_scope(url: str, home: str, *, also: tuple[str, ...] = (), document: bool = False) -> bool:
    """Same host as `home` (``www.`` aside), or as one of `also` (the stated
    website when the site redirected elsewhere), and, for a sub-page site,
    under its path. `document`: `url` is a PDF read as a document
    (`websites.documents`): in scope by the very same rules, a page's
    file type aside."""
    target = urlsplit(url)
    if target.scheme not in ("http", "https") or private_path(url, document=document):
        return False
    if document and not DOCUMENT_FILE.search(target.path):
        return False
    for base_url in (home, *also):
        base = urlsplit(base_url)
        base_path = site_base(base_url)
        if _bare(target.netloc) != _bare(base.netloc):
            continue
        if not base_path or target.path == base_path or target.path.startswith(base_path + "/"):
            return True
    return False


_PATTERNS = {
    kind: [re.compile(r"(?<![a-z])(" + p + r")(?![a-z])", re.I) for p in patterns]
    for kind, patterns in KINDS.items()
}


def _pattern_rank(kind: str, path: str, text: str) -> int:
    """The position of the first of the kind's words that the link's path or
    anchor holds: the earlier, the more specific."""
    return next(
        (i for i, p in enumerate(_PATTERNS[kind]) if p.search(path) or p.search(text)),
        len(_PATTERNS[kind]),
    )


def _prominence(links: list[Link]) -> dict[str, tuple[int, int, int]]:
    """How prominently each page is linked: (navigation before content,
    minus the times it is linked, first position), best first."""
    seen: dict[str, list[int]] = {}
    for position, link in enumerate(links):
        target = _norm(link.url.split("#", 1)[0])
        region = 0 if link.region in ("nav", "header") else 1
        entry = seen.setdefault(target, [0, region, position])
        entry[0] -= 1
        entry[1] = min(entry[1], region)
    return {target: (region, count, position) for target, (count, region, position) in seen.items()}


def choose_pages(
    home: str,
    links: list[Link],
    *,
    nofollow: bool = False,
    kinds: tuple[str, ...] = ORDER,
    taken: frozenset[str] = frozenset(),
    also: tuple[str, ...] = (),
    further: bool = False,
) -> dict[str, str]:
    """``kind → url`` of the best page per kind (at most one each), among
    `kinds`, never one of the pages already `taken` (normalised URLs).
    `also`: other bases of the same site (`in_scope`). `further`: the links
    are those of pages read beyond the home page, where a match by anchor
    text alone counts only in the navigation (a rower named "Price" in a
    results table is no membership page)."""
    if nofollow:
        return {}
    home_norm = _norm(home)
    best: dict[str, dict[str, float]] = {kind: {} for kind in kinds}
    rank: dict[tuple[str, str], int] = {}
    #: 0 when some link to the page is named exactly by the kind's word ("About").
    exact: dict[tuple[str, str], int] = {}
    for link in links:
        if not in_scope(link.url, home, also=also):
            continue
        target = _norm(link.url.split("#", 1)[0])
        parts = urlsplit(target)
        path = parts.path
        # The root again ("/", "/#about") is the home page; "/?page_id=58" is
        # a WordPress page of its own.
        if target == home_norm or target in taken or (path in ("", "/") and not parts.query):
            continue
        depth = len([part for part in path.split("/") if part])
        anchor = link.text.strip(" !?.:'’")
        slug = re.sub(r"\.\w+$", "", path.rstrip("/").rsplit("/", 1)[-1])
        long_slug = len([w for w in re.split(r"[-_+\s]+", slug) if w]) > _LONG_SLUG
        for kind in kinds:
            pattern = _COMPILED[kind]
            score = 0.0
            by_path = bool(pattern.search(path.replace("_", "-")))
            by_text = bool(pattern.search(link.text))
            if by_path:
                score += 2
            if by_text:
                # An anchor that is the kind's own name ("FAQs", "Fees") says
                # so as surely as a path does.
                score += 2 if not by_path and pattern.fullmatch(anchor) else 1
            if not score:
                continue
            if further and not by_path and link.region not in ("nav", "header"):
                continue
            score -= 0.25 * max(depth - 1, 0)
            if link.region in ("nav", "header"):
                score += 0.25
            if long_slug:
                # A post titled "… why must we talk about it" is no about page.
                score -= 1
            if kind != "about" and _PAST.search(path):
                score -= 1
                if by_text and kind in ("events", "termcard"):
                    # "Fixtures and Results" under /blues-news/: a listing's
                    # anchor still says what the page is.
                    score = max(score, 0.25)
            named = 0 if pattern.fullmatch(anchor) else 1
            if score > best[kind].get(target, 0.0):
                best[kind][target] = score
                rank[kind, target] = _pattern_rank(kind, path.replace("_", "-"), link.text)
                exact[kind, target] = named
            elif score == best[kind].get(target):
                exact[kind, target] = min(exact[kind, target], named)
    # The strongest (kind, page) matches are taken first, each kind and each
    # page once: a "Mailing lists" page under /join/ is the lists page, and
    # two kinds that match one sort of page (events, term card) read two.
    # Between equal scores the page named by the kind's more specific word
    # wins ("disabilities" before "welfare"), then one a link names exactly
    # by the kind ("About"), then the more prominently linked one (from the
    # navigation, linked more often, earlier).
    prominence = _prominence(links)
    ranked = sorted(
        (
            (
                -score,
                kinds.index(kind),
                rank[kind, target],
                exact[kind, target],
                prominence.get(target, (1, 0, 0)),
                target,
                kind,
            )
            for kind, scores in best.items()
            for target, score in scores.items()
            if score > 0
        ),
    )
    chosen: dict[str, str] = {}
    used: set[str] = set()
    for *_, target, kind in ranked:
        if kind not in chosen and target not in used:
            chosen[kind] = target
            used.add(target)
    return {kind: chosen[kind] for kind in kinds if kind in chosen}


def choose_second_hop(
    home: str,
    links: list[Link],
    *,
    found: set[str],
    read: set[str],
    also: tuple[str, ...] = (),
) -> dict[str, str]:
    """``kind → url`` one link further: for the kinds not `found` yet, the
    best page among `links` (those of the pages read), never one already
    `read`; at most `MAX_SECOND_HOP`."""
    missing = tuple(kind for kind in ORDER if kind not in found)
    chosen = choose_pages(
        home,
        links,
        kinds=missing,
        taken=frozenset(_norm(u) for u in read),
        also=also,
        further=True,
    )
    return dict(list(chosen.items())[:MAX_SECOND_HOP])


def fill_from_nav(
    home: str,
    links: list[Link],
    *,
    read: set[str],
    also: tuple[str, ...] = (),
    nofollow: bool = False,
    want: int = MIN_PAGES,
) -> list[str]:
    """The home page's other navigation links, in their order, while fewer
    than `want` pages besides the home page are `read`: a section page named
    after the sport, a venue or a programme matches no kind but is often
    where a small site keeps its facts. Never a page about the past, a
    private one, a past year's or a copy ("2014-2015-productions"), the home
    page again under its file name (``/index.html``, ``/home``), or one
    deeper than two levels."""
    if nofollow:
        return []
    taken = {_home_key(url) for url in read} | {_home_key(home)}
    room = want - (len(taken) - 1)
    out: list[str] = []
    for link in links:
        if room <= 0:
            break
        if link.region not in ("nav", "header") or not in_scope(link.url, home, also=also):
            continue
        target = _norm(link.url.split("#", 1)[0])
        parts = urlsplit(target)
        path = parts.path
        depth = len([part for part in path.split("/") if part])
        if _home_key(target) in taken or depth > 2 or _PAST.search(path) or _DATED.search(path):
            continue
        if not depth and not parts.query:
            continue
        taken.add(_home_key(target))
        out.append(target)
        room -= 1
    return out


__all__ = [
    "DOCUMENT_FILE",
    "KINDS",
    "MAX_SECOND_HOP",
    "MIN_PAGES",
    "NAV_KIND",
    "ORDER",
    "choose_pages",
    "choose_second_hop",
    "fill_from_nav",
    "in_scope",
    "private_path",
    "registrable_domain",
    "site_base",
]
