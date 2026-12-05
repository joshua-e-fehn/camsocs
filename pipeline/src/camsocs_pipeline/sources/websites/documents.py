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
   from the link's anchor, the sentence around a "here" anchor and the file
   name; a link that names no kind counts on a page of one (a constitution
   page's "Download" link, `INHERITED_KINDS`). A term card file is left to
   the term card readers (`termcards`), and so is everything else: at most
   one document per kind and `MAX_DOCUMENTS` per site, kinds in
   `DOCUMENT_KINDS` order, a document named for the kind before one that
   only sits on such a page, one naming no past year first.
2. **Fetching** (`read_document`) through the polite client with the page's
   society purpose (robots.txt and the D3 override exactly as for the
   site's pages, the raw cache, no login wall followed). A document is read
   only when it is a PDF (content type or ``%PDF`` magic), at most
   `MAX_DOCUMENT_BYTES` and `MAX_DOCUMENT_PAGES`, unencrypted, and has a
   text layer (`MIN_TEXT_CHARS` per page on average: a scanned constitution
   is skipped, never read by vision). Its text is extracted with pypdf and
   reflowed into paragraphs (`reflow`): the model reads, and its quotes are
   checked against, exactly that text.
3. **What a document may give** (`allowed_fields`, used by
   `mapping.ExtractionMapper`): a document is a page of kind
   ``document:<kind>`` with a record of its own (source URL the PDF's,
   ``society_website``, primary), so a value is attributed to it, quote
   verified against its text, restated and retracted like a page's. A
   constitution states standing rules: only ``membership`` is read from it.
   Other documents give the practical fields (`DOCUMENT_FIELDS`) and
   sessions; never descriptions, facets, links, committee members, partners
   or needs. A **dated** document (`document_dated`: its text or file name
   names an earlier academic year — "Freshers 2025", "amended 2019" — or
   its upload path is more than a year older than this academic year) gives
   no dated field (`DATED_FIELDS`: trials, sessions, how to join, times,
   kit costs) and no priced membership; and no value is read on a quote
   that itself names a past year. Officers' names never reach a value, a
   quote or a note: a reading whose quote names a person the model listed
   is dropped, and the load's D1 redaction runs on every value as for
   pages.
"""

from __future__ import annotations

import io
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import unquote, urlsplit

import pypdf

from camsocs_pipeline.extract.org import DOCUMENT_KIND_PREFIX
from camsocs_pipeline.sources.base import FetchResult, PoliteClient
from camsocs_pipeline.sources.policy import FetchPurpose
from camsocs_pipeline.sources.su import academic_year_of
from camsocs_pipeline.sources.termcards import never_fetched
from camsocs_pipeline.sources.websites.discover import in_scope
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
_BARE_ANCHOR = re.compile(
    r"^\W*(click\s+)?(here|download(\s+(it|here|now|pdf))?|pdf|view(\s+it)?|read(\s+(it|more))?"
    r"|link|document|file|open)?\W*$",
    re.I,
)
#: A term card file: read by the term card readers, never here.
_TERMCARD = re.compile(
    r"term[- _]?cards?|termcards?|programme|fixtures|timetable|calendar|schedule", re.I
)
#: Documents that are no society's rules or guide: minutes, accounts,
#: agendas, policies, risk assessments, forms to fill in.
_NOT_A_GUIDE = re.compile(
    r"(?<![a-z])(minutes|agenda|accounts|budget|financial[- _]?statements?|risk[- _]?assessment"
    r"|polic(y|ies)|safeguarding|privacy|gdpr|report|newsletter|magazine|menu|poster|flyer)"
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


@dataclass(frozen=True)
class DocumentLink:
    """A PDF a page read links, and the kind it was chosen as."""

    kind: str
    url: str
    #: The page that links it.
    at: str
    #: Its anchor, its file name and the sentence of a "here" anchor.
    words: str
    #: 0: the anchor names the kind; 1: its file name or the sentence around
    #: a "here" anchor does; 2: only the linking page's kind does.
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
    # digits are no year.
    name = re.sub(r"[0-9a-f_-]{16,}", lambda m: " " if re.search(r"\d", m[0]) else m[0], name)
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
            name = f"{link.text} {_file_words(url)}"
            # The anchor and file name say what the file is; a "here"
            # anchor's sentence may be about something else ("the minutes
            # of our meetings are here", linking the constitution).
            if _TERMCARD.search(name) or _NOT_A_GUIDE.search(name):
                continue
            words = " ".join(part for part in (name, link.context) if part.strip())
            kind, strength = _kind_of(link.text), 0
            if kind is None:
                kind, strength = _kind_of(_file_words(url)) or _kind_of(link.context), 1
            if kind is None and _BARE_ANCHOR.match(link.text):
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
    document's own; only line breaks are removed."""
    out: list[str] = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            if out and out[-1]:
                out.append("")
            continue
        previous = out[-1] if out else ""
        runs_on = (
            previous
            and not previous.endswith((".", ":", ";", "!", "?"))
            and (line[0].islower() or line[0] in ",;)")
        )
        if runs_on and re.search(r"[a-z]-$", previous) and line[0].islower():
            out[-1] = previous[:-1] + line
        elif runs_on:
            out[-1] = f"{previous} {line}"
        else:
            out.append(line)
    return "\n".join(out).strip()


def extract_text(data: bytes) -> DocumentText:
    """The text layer of a PDF (`reflow`ed), or why it is not read: too
    large, too long, encrypted, unreadable or scanned."""
    if len(data) > MAX_DOCUMENT_BYTES:
        return DocumentText(None, skipped="larger than the document size cap")
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return DocumentText(None, skipped="encrypted PDF")
        count = len(reader.pages)
        if count > MAX_DOCUMENT_PAGES:
            return DocumentText(None, pages=count, skipped="more pages than the document cap")
        parts = [page.extract_text() or "" for page in reader.pages]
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
    *,
    fresh_for: timedelta | None = None,
) -> tuple[Fetched | None, str | None]:
    """(the document as a page of kind ``document:<kind>``, None) or
    (None, why it was not read). Fetched with the site's `purpose`: robots
    and the D3 override hold for it exactly as for the site's pages."""
    result = client.fetch(
        link.url,
        fresh_for=fresh_for,
        accept=DOCUMENT_ACCEPT,
        purpose=purpose,
    )
    if not result.ok:
        return None, result.outcome + (f" ({result.detail})" if result.detail else "")
    if not is_pdf(result):
        return None, "not a PDF"
    final = result.final_url or result.url
    if final != link.url and never_fetched(final):
        return None, "redirected to a host never read"
    document = extract_text(result.content or b"")
    if document.text is None:
        return None, document.skipped
    page = Page(url=final, title=document.title, text=document.text)
    return Fetched(DOCUMENT_PREFIX + link.kind, result, page), None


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


def document_dated(url: str, text: str, read_at: datetime) -> bool:
    """Whether a document was written for an earlier academic year: its text
    or file name names one ("Freshers 2025", "amended 2019"; a founding
    year aside, `mapping.names_past_year`), or its upload path is more than
    a year before this academic year began."""
    if names_past_year(text, read_at) or names_past_year(_file_words(url), read_at):
        return True
    path = _UPLOAD_PATH.search(urlsplit(url).path)
    if path is None:
        return False
    start = int(academic_year_of(read_at)[:4])
    year, month = int(path.group(1)), int(path.group(2))
    # Older than October of the year before this academic year began.
    return (year, month) < (start - 1, 10)


__all__ = [
    "CONSTITUTION_FIELDS",
    "DATED_FIELDS",
    "DOCUMENT_FIELDS",
    "DOCUMENT_KINDS",
    "DOCUMENT_PREFIX",
    "MAX_DOCUMENTS",
    "MAX_DOCUMENT_BYTES",
    "MAX_DOCUMENT_PAGES",
    "MIN_TEXT_CHARS",
    "DocumentLink",
    "DocumentText",
    "allowed_fields",
    "choose_documents",
    "document_dated",
    "document_kind",
    "extract_text",
    "is_document",
    "is_pdf",
    "read_document",
    "reflow",
    "restated_fields",
    "sessions_allowed",
]
