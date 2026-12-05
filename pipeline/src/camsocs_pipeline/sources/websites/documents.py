"""A society's own documents: the PDFs its pages link (source-research §14
"Documents", Joshua's decision 2026-12-05).

Constitutions, handbooks, freshers' and novices' guides, kit and fee sheets
often hold what the pages only link to: who may be a member, what membership
costs, what a novice needs. A site's pages are read first (`enrich`); then:

1. **Which documents** (`choose_documents`): a PDF that a page read links,
   in the site's own scope by the very rules of its pages
   (`discover.in_scope(document=True)`: the same host, under a sub-page
   site's path; never a login area, a legal page, a social network or a host
   whose content never reaches a model). Its kind (`DOCUMENT_KINDS`) is read
   from the link's anchor, then its file name; only a bare anchor ("here",
   "Download", "PDF": `_BARE_ANCHOR`, never an empty or image-only one) lets
   the sentence around it speak, and failing that the linking page's kind
   (a constitution page's "Download" link, `INHERITED_KINDS`). A term card
   or events card is left to the term card readers (`termcards`), and no
   file named (or, for a bare anchor, described) as minutes, accounts, a
   policy, a code of conduct, a risk, welfare or safety note, a sponsor's or
   partner's file, merchandise, slides or one role's handbook is read
   (`_NOT_A_GUIDE`). At most one document per kind and `MAX_DOCUMENTS` per
   site, kinds in `DOCUMENT_KINDS` order, a document named for the kind
   before one that only sits on such a page, one naming no past year first.
   A page chosen as a page that answers with a PDF (an extension-less
   ``/constitution``) is read as a document of its kind first
   (`page_document`).
2. **Fetching** (`read_document`) through the polite client with the page's
   society purpose (robots.txt and the D3 override exactly as for the
   site's pages, the raw cache, no login wall followed), never downloading
   more than `MAX_DOCUMENT_BYTES` (`PoliteClient.fetch(max_bytes=…)`). Where
   a redirect ends must still be in the site's scope, or be its builder's
   file store reached from the site's own file path (`BUILDER_FILE_STORES`:
   Squarespace's ``/s/`` → ``static1.squarespace.com``): anything else
   ("redirected outside the site") is never the society's. A document is
   read only when it is a PDF (content type or ``%PDF`` magic), at most
   `MAX_DOCUMENT_BYTES`, `MAX_DOCUMENT_PAGES` and `MAX_DOCUMENT_CHARS` of
   text, unencrypted, and has a text layer (`MIN_TEXT_CHARS` per page on
   average: a scanned constitution is skipped, never read by vision). Its
   text is extracted with pypdf and reflowed into paragraphs (`reflow`,
   linear in the text): the model reads, and its quotes are checked
   against, exactly that text.
3. **What a document may give** (`allowed_fields`, used by
   `mapping.ExtractionMapper`): a document is a page of kind
   ``document:<kind>`` with a record of its own (source URL the PDF's,
   ``society_website``, primary, marked ``internal["document"]``), so a
   value is attributed to it (list items too: a document's items are a
   value of its own), quote verified against its text, restated and
   retracted like a page's; a document a later model reading of the site no
   longer reads has its readings retracted (`enrich.restate_readings`). A
   constitution states standing rules: only ``membership`` is read from it.
   Other documents give the practical fields (`DOCUMENT_FIELDS`) and
   sessions; never descriptions, facets, tags, links, committee members,
   partners or needs. A **dated** document (`document_dated`: its text,
   file name or link names an earlier academic year — "Freshers 2025",
   "amended 2019"; a founding year or a statute's aside — or its upload
   path is more than a year older than this academic year, or, for a
   freshers', novices', fees or membership document, older than July of
   the year it began) gives no dated field (`DATED_FIELDS`: trials,
   sessions, how to join, times, kit costs) and of its membership only who
   may join and whether it is automatic (`dated_membership`: no price, no
   free tier, no fee or bursary note); and no value is read on a quote that
   itself names a past year. A value whose quote is on no page, when
   documents were read, is held to every document's rules (it may be one's,
   quoted loosely). Officers' names never reach a value, a quote or a note:
   a reading whose quote names a person — one the model listed, an
   address, a CRSid, or a name by the D1 rule (`mapping.quote_names_someone`)
   — is dropped, here and when an earlier reading is carried forward, and
   the load's D1 redaction runs on every value as for pages.
"""

from __future__ import annotations

import io
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import unquote, urlsplit

import pypdf

from camsocs_pipeline.extract.org import DOCUMENT_KIND_PREFIX
from camsocs_pipeline.sources.base import FetchResult, PoliteClient
from camsocs_pipeline.sources.policy import FetchPurpose
from camsocs_pipeline.sources.su import academic_year_of
from camsocs_pipeline.sources.termcards import never_fetched
from camsocs_pipeline.sources.websites.discover import DOCUMENT_FILE, in_scope
from camsocs_pipeline.sources.websites.page import Page
from camsocs_pipeline.sources.websites.site import Fetched, names_past_year

logger = logging.getLogger(__name__)

#: A page kind of a document: ``document:constitution``.
DOCUMENT_PREFIX = DOCUMENT_KIND_PREFIX
#: Documents read per site, at most.
MAX_DOCUMENTS = 2
#: Larger documents are not read (a scanned handbook, a magazine).
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024
#: Longer documents are not read.
MAX_DOCUMENT_PAGES = 30
#: Characters of extracted text per page, on average, below which a PDF is
#: taken to be scanned (images of pages, no text layer): never read.
MIN_TEXT_CHARS = 200
#: What a document is asked for as.
DOCUMENT_ACCEPT = "application/pdf,*/*;q=0.5"

#: Kinds of document, in the order they are worth reading, with the words
#: that name one in an anchor, its sentence or a file name.
DOCUMENT_KINDS: dict[str, str] = {
    "constitution": r"constitution|bye[- _]?laws|standing[- _]?orders|club[- _]?rules",
    "membership": r"memberships?|join(ing)?[- _]?(us|form|info)",
    "fees": r"fees?|prices?|subscriptions?|subs",
    "freshers": r"freshers?|welcome[- _]?(guide|pack|booklet|information)",
    "novices": r"novices?|beginners?|learn[- _]?to[- _]?\w+",
    # A guide to the society, never any guide it links ("Sustainability
    # Guide", "Guide to Welfare", "Liberation Guide").
    "handbook": r"handbook|faqs?|(members?|membership|new[- _]?members?|welcome|info(rmation)?"
    r"|starter|club|society|jcr|mcr)['’]?s?[- _]?(guide|pack|booklet)",
    "kit": r"kit|stash|equipment",
}
_KIND_PATTERNS = {
    kind: re.compile(r"(?<![a-z])(" + pattern + r")(?![a-z])", re.I)
    for kind, pattern in DOCUMENT_KINDS.items()
}
#: Page kinds whose document links count as that kind of document when
#: their anchor says nothing itself (`_BARE_ANCHOR`: "Download", "here").
INHERITED_KINDS = {
    "constitution": "constitution",
    "membership": "membership",
    "join": "membership",
    "novices": "novices",
    "kit": "kit",
}
#: An anchor that says nothing of what it links: "Download", "here", "PDF".
#: An empty anchor (an image's, a ".") says nothing either, but is no
#: invitation to read the file: it is never taken as the page's kind.
_BARE_ANCHOR = re.compile(
    r"^\W*(click\s+)?(here|download(\s+(it|here|now|pdf))?|pdf|view(\s+it)?|read(\s+(it|more))?"
    r"|link|document|file|open)\W*$",
    re.I,
)
#: A term card file: read by the term card readers, never here.
_TERMCARD = re.compile(
    r"term[- _]?cards?|termcards?|events?[- _]?cards?|programme|fixtures|timetable|calendar"
    r"|schedule",
    re.I,
)
#: Documents that are no society's rules or guide to joining it: minutes,
#: accounts, agendas, policies, codes of conduct, risk assessments, welfare
#: and safety notes, a sponsor's or partner's file, a shop's catalogue, slides, a
#: guide for one role (an actor's handbook).
_NOT_A_GUIDE = re.compile(
    r"(?<![a-z])(minutes|agenda|accounts|budget|financial[- _]?statements?|statements?|risk"
    r"|polic(y|ies)|safeguarding|privacy|gdpr|report|newsletter|magazine|menu|poster|flyer"
    r"|code[- _]?of[- _]?conduct|welfare|safety|health|selection|merch(andise)?|shop"
    r"|catalogue|catalog|slides|sponsors?|sponsorship|partners?|partnership"
    r"|actor['’]?s?)"
    r"(?![a-z])",
    re.I,
)

#: Fields a constitution may give: its standing rules on membership.
CONSTITUTION_FIELDS = ("membership",)
#: Fields any other document may give (besides sessions).
DOCUMENT_FIELDS = (
    "howToJoin",
    "timeCommitment",
    "accessibilityNote",
    "beginnerFriendly",
    "membership",
    "trials",
    "chatChannels",
    "sport.kitCostNote",
    "sport.venues",
    "sport.genderCategories",
)
#: Fields that describe one year's arrangements: never read from a dated
#: document (nor are its sessions, nor a priced membership).
DATED_FIELDS = ("howToJoin", "timeCommitment", "trials", "sport.kitCostNote", "sport.venues")

#: A dated upload path: WordPress ``/uploads/2024/07/``, Drupal's ``/files/2024-07/``.
_UPLOAD_PATH = re.compile(r"/(20\d\d)[/-](0[1-9]|1[0-2])/")
#: Kinds of document written for one year's intake or prices: uploaded
#: before July of the year this academic year began, it is last year's.
TIME_BOUND_KINDS = frozenset({"freshers", "novices", "fees", "membership"})
#: More extracted text than this and a document is not read (a long PDF of
#: tiny text, or one whose text is placed word by word).
MAX_DOCUMENT_CHARS = 200_000
#: Hosts a site builder serves a site's own files from, reached only by a
#: redirect from that site's own file path: (the link's path prefix, the
#: file store's host suffix). Squarespace's ``/s/<file>.pdf`` redirects to
#: ``static1.squarespace.com``; Wix's ``/_files/`` may redirect to its file hosts.
BUILDER_FILE_STORES = (
    ("/s/", "static1.squarespace.com"),
    ("/_files/", ".filesusr.com"),
    ("/_files/", "static.wixstatic.com"),
)


@dataclass(frozen=True)
class DocumentLink:
    """A PDF a page read links, and the kind it was chosen as."""

    kind: str
    url: str
    #: The page that links it.
    at: str
    #: Its anchor, its file name and the sentence of a bare ("here") anchor.
    words: str
    #: 0: the anchor names the kind; 1: its file name, or the sentence
    #: around a bare ("here") anchor, does; 2: only the linking page's kind
    #: does (a bare anchor's).
    strength: int


def is_document(kind: str) -> bool:
    """Whether a page kind is a document's (``document:<kind>``)."""
    return kind.startswith(DOCUMENT_PREFIX)


def document_kind(kind: str) -> str:
    """``constitution`` for ``document:constitution``."""
    return kind.removeprefix(DOCUMENT_PREFIX)


def _file_words(url: str) -> str:
    name = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    name = re.sub(r"\.pdf$", "", name, flags=re.I)
    # A builder's file id ("3650ea_8ff48e14500a49…") says nothing, and its
    # digits are no year; a date written in digits ("2025-10-09") is one.
    name = re.sub(
        r"[0-9a-f_-]{16,}",
        lambda m: " " if re.search(r"\d", m[0]) and re.search(r"[a-f]", m[0]) else m[0],
        name,
    )
    # "QueensJCRConstitution2020" → "Queens JCR Constitution 2020".
    name = re.sub(
        r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])",
        " ",
        name,
    )
    return re.sub(r"[-_+.]+", " ", name)


def _kind_of(words: str) -> str | None:
    return next((kind for kind, p in _KIND_PATTERNS.items() if p.search(words)), None)


def choose_documents(
    pages: Iterable[Fetched],
    home: str,
    read_at: datetime,
    *,
    also: tuple[str, ...] = (),
    limit: int = MAX_DOCUMENTS,
) -> list[DocumentLink]:
    """The documents worth reading among the PDFs `pages` link (module
    docstring, step 1), best first, at most `limit`, one per kind; a
    document whose name names an academic year before `read_at`'s after
    one that does not."""
    candidates: dict[str, DocumentLink] = {}
    order: dict[str, int] = {}
    for item in pages:
        if item.page is None or is_document(item.kind):
            continue
        for link in item.page.links:
            url = link.url.split("#", 1)[0]
            if not in_scope(url, home, also=also, document=True) or never_fetched(url):
                continue
            file_words = _file_words(url)
            name = f"{link.text} {file_words}"
            # The anchor and file name say what the file is.
            if _TERMCARD.search(name) or _NOT_A_GUIDE.search(name):
                continue
            bare = _BARE_ANCHOR.match(link.text) is not None
            # Only a bare anchor's sentence speaks for the file ("Read our
            # constitution here"); any other anchor says what it links.
            context = link.context if bare else ""
            words = " ".join(part for part in (name, context) if part.strip())
            kind, strength = _kind_of(link.text), 0
            if kind is None:
                kind, strength = _kind_of(file_words), 1
            if kind is None and bare:
                # The sentence decides, or the page's kind: never when the
                # sentence says the file is a term card, a policy, minutes…
                if _TERMCARD.search(context) or _NOT_A_GUIDE.search(context):
                    continue
                kind, strength = _kind_of(context), 1
                if kind is None:
                    kind, strength = INHERITED_KINDS.get(item.kind), 2
            if kind is None:
                continue
            found = DocumentLink(kind, url, item.url, words, strength)
            order.setdefault(url, len(order))
            before = candidates.get(url)
            if before is None or (found.strength, _rank(found.kind)) < (
                before.strength,
                _rank(before.kind),
            ):
                candidates[url] = found
    ranked = sorted(
        candidates.values(),
        key=lambda d: (
            d.strength,
            _rank(d.kind),
            names_past_year(d.words, read_at),
            order[d.url],
        ),
    )
    chosen: list[DocumentLink] = []
    kinds: set[str] = set()
    for document in ranked:
        if document.kind in kinds:
            continue
        kinds.add(document.kind)
        chosen.append(document)
        if len(chosen) >= limit:
            break
    return chosen


def _rank(kind: str) -> int:
    return list(DOCUMENT_KINDS).index(kind)


# --- reading ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class DocumentText:
    """A document's text, or why it is not read."""

    text: str | None
    title: str = ""
    pages: int = 0
    skipped: str | None = None


def is_pdf(result: FetchResult) -> bool:
    """A fetched PDF: its content type says so or its body starts ``%PDF``."""
    if not result.ok or not result.content:
        return False
    kind = (result.content_type or "").lower()
    if "html" in kind:
        return False
    return result.content.lstrip()[:5] == b"%PDF-"


def reflow(text: str) -> str:
    """A PDF's text lines joined into paragraphs: a line that does not end a
    sentence runs on into the next one starting in lower case, and a word a
    line break hyphenated ("mem-" / "bership") is joined again. Blank lines,
    headings and numbered clauses stay apart. Every character is the
    document's own; only line breaks are removed. Linear in the text: each
    paragraph's pieces are joined once."""
    paragraphs: list[list[str]] = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            if paragraphs and paragraphs[-1]:
                paragraphs.append([])
            continue
        pieces = paragraphs[-1] if paragraphs else []
        previous = pieces[-1] if pieces else ""
        runs_on = (
            previous
            and not previous.endswith((".", ":", ";", "!", "?"))
            and (line[0].islower() or line[0] in ",;)")
        )
        if runs_on and re.search(r"[a-z]-$", previous) and line[0].islower():
            pieces[-1] = previous[:-1]
            pieces.append(line)
        elif runs_on:
            pieces.append(" " + line)
        else:
            paragraphs.append([line])
    return "\n".join("".join(pieces) for pieces in paragraphs).strip()


def extract_text(data: bytes) -> DocumentText:
    """The text layer of a PDF (`reflow`ed), or why it is not read: too
    large, too long (pages or text, `MAX_DOCUMENT_CHARS`), encrypted,
    unreadable or scanned."""
    if len(data) > MAX_DOCUMENT_BYTES:
        return DocumentText(None, skipped="larger than the document size cap")
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return DocumentText(None, skipped="encrypted PDF")
        count = len(reader.pages)
        if count > MAX_DOCUMENT_PAGES:
            return DocumentText(None, pages=count, skipped="more pages than the document cap")
        parts: list[str] = []
        size = 0
        for page in reader.pages:
            parts.append(page.extract_text() or "")
            size += len(parts[-1])
            if size > MAX_DOCUMENT_CHARS:
                return DocumentText(None, pages=count, skipped="more text than the document cap")
        title = str((reader.metadata or {}).get("/Title") or "").strip()
    except Exception as error:  # pypdf raises many kinds on a broken file
        logger.info("unreadable PDF: %s", error)
        return DocumentText(None, skipped="unreadable PDF")
    text = reflow("\n\n".join(parts))
    letters = sum(char.isalnum() for char in text)
    if count == 0 or letters < MIN_TEXT_CHARS * count:
        return DocumentText(None, pages=count, skipped="no text layer (scanned)")
    return DocumentText(text, title=title[:200], pages=count)


def read_document(
    client: PoliteClient,
    link: DocumentLink,
    purpose: FetchPurpose,
    home: str,
    *,
    also: tuple[str, ...] = (),
    fresh_for: timedelta | None = None,
) -> tuple[Fetched | None, str | None]:
    """(the document as a page of kind ``document:<kind>``, None) or
    (None, why it was not read). Fetched with the site's `purpose`: robots
    and the D3 override hold for it exactly as for the site's pages. A body
    over `MAX_DOCUMENT_BYTES` is never downloaded whole (the client stops
    reading it). Where the file ends up after redirects must still be in
    the site's scope (`home`, `also`; `discover.in_scope`), or be the site
    builder's file store reached from the site's own file path
    (`BUILDER_FILE_STORES`): a college's, a department's or a national
    body's file is never the society's."""
    result = client.fetch(
        link.url,
        fresh_for=fresh_for,
        accept=DOCUMENT_ACCEPT,
        purpose=purpose,
        max_bytes=MAX_DOCUMENT_BYTES,
    )
    if not result.ok:
        return None, result.outcome + (f" ({result.detail})" if result.detail else "")
    if not is_pdf(result):
        return None, "not a PDF"
    final = result.final_url or result.url
    if final != link.url:
        if never_fetched(final):
            return None, "redirected to a host never read"
        if not _same_site(final, link.url, home, also):
            return None, "redirected outside the site"
    document = extract_text(result.content or b"")
    if document.text is None:
        return None, document.skipped
    page = Page(url=final, title=document.title, text=document.text)
    return Fetched(DOCUMENT_PREFIX + link.kind, result, page, words=link.words), None


def _same_site(final: str, linked: str, home: str, also: tuple[str, ...]) -> bool:
    """Whether a document reached by a redirect is still the site's own: in
    its scope (a PDF's or, extension-less, a page's), or its builder's file
    store reached from the site's own file path."""
    path = urlsplit(final).path
    if in_scope(final, home, also=also, document=DOCUMENT_FILE.search(path) is not None):
        return True
    if not in_scope(linked, home, also=also, document=True):
        return False
    host = (urlsplit(final).hostname or "").lower()
    source = urlsplit(linked).path
    return urlsplit(final).scheme == "https" and any(
        source.startswith(prefix) and (host == store or host.endswith(store))
        for prefix, store in BUILDER_FILE_STORES
    )


def page_document(fetched: Fetched, home: str) -> DocumentLink | None:
    """A page chosen as a page that answered with a PDF (an extension-less
    ``/constitution``): read as a document of the page's kind where that
    kind is one (`INHERITED_KINDS`), else not at all."""
    kind = INHERITED_KINDS.get(fetched.kind) or (
        fetched.kind if fetched.kind in DOCUMENT_KINDS else None
    )
    if kind is None or not is_pdf(fetched.result):
        return None
    return DocumentLink(kind, fetched.result.url, home, _file_words(fetched.url), 0)


# --- what a document may give -------------------------------------------------------------------


def allowed_fields(kind: str, dated: bool) -> frozenset[str]:
    """The LLM fields a document of `kind` (without the prefix) may give."""
    fields = CONSTITUTION_FIELDS if kind == "constitution" else DOCUMENT_FIELDS
    if dated:
        fields = tuple(name for name in fields if name not in DATED_FIELDS)
    return frozenset(fields)


def restated_fields(kind: str) -> frozenset[str]:
    """The LLM fields a reading restates on a document of `kind`: those it
    may give, whether dated or not (a dated document's are restated as not
    found, so an earlier reading of them is retracted)."""
    return allowed_fields(kind, dated=False)


def sessions_allowed(kind: str, dated: bool) -> bool:
    """Whether a document's sessions are read: never a constitution's, never
    a dated document's."""
    return kind != "constitution" and not dated


def document_dated(
    url: str, text: str, read_at: datetime, *, kind: str = "", words: str = ""
) -> bool:
    """Whether a document was written for an earlier academic year: its
    text, its file name or its link (`words`: anchor, file name, a bare
    anchor's sentence) names one ("Freshers 2025", "amended 2019"; a founding
    year or a statute's aside, `site.names_past_year`), or its upload path
    is more than a year before this academic year began, or, for a guide to
    one year's intake or prices (`TIME_BOUND_KINDS`), before July of the
    year it began."""
    if (
        names_past_year(text, read_at)
        or names_past_year(_file_words(url), read_at)
        or names_past_year(words, read_at)
    ):
        return True
    path = _UPLOAD_PATH.search(urlsplit(url).path)
    if path is None:
        return False
    start = int(academic_year_of(read_at)[:4])
    year, month = int(path.group(1)), int(path.group(2))
    if kind in TIME_BOUND_KINDS:
        return (year, month) < (start, 7)
    # Older than October of the year before this academic year began.
    return (year, month) < (start - 1, 10)


#: Membership parts a dated document may still give: who may join and
#: whether joining is automatic are standing rules; prices (a free
#: membership too), fee and bursary notes and reimbursement are one year's.
STANDING_MEMBERSHIP = ("eligibility", "automatic")


def dated_membership(value: dict[str, Any]) -> dict[str, Any] | None:
    """What a dated document's membership reading may give (`STANDING_MEMBERSHIP`
    and tiers with neither a price nor ``free``), or None if nothing."""
    tiers = [
        tier
        for tier in value.get("tiers") or []
        if "pricePence" not in tier and tier.get("period") != "free"
    ]
    kept: dict[str, Any] = {"tiers": tiers}
    for key in STANDING_MEMBERSHIP:
        if key in value:
            kept[key] = value[key]
    if not (tiers or kept.get("eligibility") or kept.get("automatic")):
        return None
    return kept


__all__ = [
    "BUILDER_FILE_STORES",
    "CONSTITUTION_FIELDS",
    "DATED_FIELDS",
    "DOCUMENT_FIELDS",
    "DOCUMENT_KINDS",
    "DOCUMENT_PREFIX",
    "MAX_DOCUMENTS",
    "MAX_DOCUMENT_BYTES",
    "MAX_DOCUMENT_CHARS",
    "MAX_DOCUMENT_PAGES",
    "MIN_TEXT_CHARS",
    "STANDING_MEMBERSHIP",
    "TIME_BOUND_KINDS",
    "DocumentLink",
    "DocumentText",
    "allowed_fields",
    "choose_documents",
    "dated_membership",
    "document_dated",
    "document_kind",
    "extract_text",
    "is_document",
    "is_pdf",
    "page_document",
    "read_document",
    "reflow",
    "restated_fields",
    "sessions_allowed",
]
