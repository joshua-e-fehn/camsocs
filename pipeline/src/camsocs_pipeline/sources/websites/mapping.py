"""Mapping the LLM's `OrgExtraction` onto the pages that hold its quotes.

Every value is attributed to the page whose text contains its evidence quote
(exact first, then normalised); a value without a verbatim quote goes to the
home page as ``inferred`` (`claims.llm_field`). Things that would create
rows — sessions, people, partners — are kept only with a verified quote.
Public text never carries an address. A description, how-to-join, note or
membership text that names a committee member is kept as the page wrote it:
the load step replaces the name with the role before anything is published
(decision D1, `extract.redact`). The names the model listed as committee go
on the home page's ``broker["private_names"]`` (never posted) so that step
always removes them. Titles and venues that name someone are still dropped.

Free text the model *wrote* (a summary, a "neutral sentence") is ``inferred``
even when its quote is verbatim: the quote supports the gist, not the words.
Only text that is itself on the page is ``found`` (`FREE_TEXT_FIELDS`).

The SU profile's text, which the model reads in a call of its own, is a
page whose readings are the SU profile's: source type ``su_profile``,
``secondary`` evidence (an SU description can be years old, so the
society's own pages outrank it), and only the practical fields
(`SU_FIELDS`) and sessions — never committee members, partners, needs,
descriptions or facets. An SU text that names an earlier academic year
gives no sessions, trials, prices or how-to-join (`names_past_year`,
`SU_DATED_FIELDS`), and no field is read from the SU text on a quote that
itself names a past year. Were it ever read with the
society's pages, a quote both hold would be theirs (`locate`).

A society's own **documents** (PDFs its pages link, `websites.documents`)
are pages of kind ``document:<kind>`` with records of their own. A quote an
HTML page and a document both hold is the page's. A document gives only the
fields `documents.allowed_fields` lets it (a constitution its membership
rules only), sessions only where `documents.sessions_allowed`, never
committee members, partners or needs; a dated document no dated field and of
its membership only who may join (`documents.dated_membership`); no value is
read from one on a quote that names a past year or may name a person
(`quote_names_someone`: an officer a constitution names). A quote found on
no page, when documents were read, is held to every document's rules; and
with documents in the prompt no (quote-less) tags are kept.

Every reading of a site restates every LLM field for every page it read: a
page that gave a value this time gets it, one that did not gets a
``not_found`` (``not_published`` where the value was withheld because it names
someone or carries an address), so an item a page dropped is retracted rather
than kept by an older reading of that page.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import urlsplit

from camsocs_pipeline.claims import llm_field, llm_items_field, missing_field
from camsocs_pipeline.extract.evidence import EvidenceMatch, check_quote
from camsocs_pipeline.extract.org import DAYS, OrgCall, OrgExtraction
from camsocs_pipeline.extract.redact import names_someone
from camsocs_pipeline.keys import session_key
from camsocs_pipeline.models.observation import IdentityHints, Observation, RelObs
from camsocs_pipeline.resolve.names import company_name
from camsocs_pipeline.sources.websites.documents import (
    allowed_fields,
    dated_membership,
    document_dated,
    document_kind,
    is_document,
    restated_fields,
    sessions_allowed,
)
from camsocs_pipeline.sources.websites.links import chat_invite, is_form_service, mailing_list_of
from camsocs_pipeline.sources.websites.page import Link
from camsocs_pipeline.sources.websites.site import (
    EVIDENCE,
    SU_EVIDENCE,
    SU_PROFILE,
    Fetched,
    PartnerMention,
    SiteRecords,
    Target,
    TargetResult,
    names_past_year,
)

#: Page kinds whose named people are committee members.
PEOPLE_PAGES = frozenset({"committee", "contact", "about"})

#: Fields the LLM reading may claim. Each reading claims each of them on every
#: page it read — a value, or `not_found` / `not_published` — so a page's
#: earlier reading is always replaced (`ExtractionMapper.restate`).
LLM_FIELDS = (
    "shortDescription",
    "description",
    "howToJoin",
    "timeCommitment",
    "accessibilityNote",
    "beginnerFriendly",
    "joinUrl",
    "termcardUrl",
    "membership",
    "trials",
    "categories",
    "activityTypes",
    "audiences",
    "languages",
    "tags",
    "mailingList",
    "chatChannels",
)

#: Fields a reading of the SU profile's text may claim (besides sessions),
#: attributed to that profile (`su_profile`, secondary). Descriptions are the
#: harvest's own; categories and the other facets are classify's.
SU_FIELDS = (
    "howToJoin",
    "timeCommitment",
    "accessibilityNote",
    "beginnerFriendly",
    "membership",
    "trials",
)

#: SU-text fields that describe one year's arrangements (a price, a trials
#: line, where to sign up): not read from an SU text that names an earlier
#: academic year (`names_past_year`); nor are its sessions. Whatever the
#: field, nothing is read from the SU text on a quote that itself names a
#: past year (`ExtractionMapper.su_dated_quote`).
SU_DATED_FIELDS = ("trials", "membership", "howToJoin")

#: Fields only the sports-club reading claims (and restates).
SPORT_FIELDS = ("sport.genderCategories", "sport.venues", "sport.kitCostNote")

#: Text the model may compose rather than copy: `found` only when the value
#: itself is on the page, else `inferred` (module docstring).
FREE_TEXT_FIELDS = frozenset(
    {
        "shortDescription",
        "description",
        "howToJoin",
        "timeCommitment",
        "accessibilityNote",
        "sport.kitCostNote",
    }
)

#: Longest trial date kept, as written; a longer entry is dropped, never cut.
MAX_TRIAL_DATE_CHARS = 120

#: Words that state a membership period; a period the text does not state is
#: left out rather than assumed.
_PERIOD_WORDS = {
    "life": re.compile(r"\blife(time|long)?\b", re.I),
    "year": re.compile(r"\b(year|years|yearly|annual|annually|p\.?\s?a\.?)\b", re.I),
    "term": re.compile(r"\b(term|terms|termly)\b", re.I),
    "one_off": re.compile(r"\b(one[- ]off|one[- ]time|once)\b", re.I),
    "free": re.compile(
        r"\b(free( of charge| to join)?|no (\w+ ){0,2}(fees?|charges?|costs?|subscriptions?)"
        r"|neither an? (\w+ ){0,2}fees?|without (any )?(a )?(\w+ )?fee)\b",
        re.I,
    ),
}
#: A quote that says membership itself costs nothing, in one clause: "membership
#: is free", "free membership", "no membership fee", "it is free to join",
#: "neither a membership fee nor …". Not "feel free to join", "free entry for
#: members" or "free to attend without being a member" (`_NOT_FREE_MEMBERSHIP`).
_FREE_MEMBERSHIP = re.compile(
    r"\bmembership\s+(fees?\s+)?(is|are)\s+(\w+\s+)?(free|nil)\b"
    r"|\bmembership\s*[:–-]\s*free\b"
    r"|\bfree\s+(\w+\s+)?membership\b"
    r"|\bno\s+(\w+\s+)?(membership|joining|subscription|annual)\s+(fees?|charges?|costs?|subs)\b"
    r"|\bno\s+(fees?|charges?|costs?)\s+(to|for)\s+(join|joining|membership|becom(e|ing)\s+a\s+member)\b"
    r"|\bneither\s+an?\s+(membership|joining|subscription)\s+fees?\b"
    r"|\b(is|it's|its|are)\s+(\w+\s+)?free\s+to\s+(join(?!\s+in\b)|become\s+a\s+member)\b"
    r"|\bjoining\s+(us\s+|the\s+\w+\s+)?is\s+(\w+\s+)?free\b"
    r"|\bcosts?\s+nothing\s+to\s+join\b",
    re.I,
)
_NOT_FREE_MEMBERSHIP = re.compile(
    r"\bfeel\s+free\b|\bfree\s+(entry|admission|tasters?|trials?|sessions?|drinks?|food|copies"
    r"|to\s+(attend|borrow|choose|come|take\s+part|participate))\b|\bwithout\s+being\s+a\s+member"
    r"|\b(don't|do\s+not|doesn't|does\s+not|no\s+need\s+to|not\s+need\s+to)\s+(need\s+to\s+)?be"
    r"\s+a\s+member|\bnon-?members?\b|\bfirst\s+(term|year|session|week|month|class|lesson)\b"
    # "anyone is free to join" is a welcome; a coach's, a reciprocal or a
    # programme's free place is not the society's membership.
    r"|\b(anyone|everyone|everybody|you|all|students?|people)\s+(\w+\s+)?(is|are)\s+free\s+to\b"
    r"|\b(coach(es)?|volunteers?|reciprocal|programmes?|programs?|courses?)\b",
    re.I,
)
#: A price in a quote: then a "free" reading of it is not the whole story.
_PRICE = re.compile(r"£\s?\d|\b\d+\s?p\b|\b\d+\s*(pounds|quid|gbp)\b", re.I)
#: The bodies of people a JCR, MCR or chaplaincy is made of.
_BODY = (
    r"(students?|undergraduates?|undergrads?|postgraduates?|postgrads?|graduates?|freshers"
    r"|residents|fellows)"
)
#: A quote saying everyone in a body of students IS a member (a JCR, an MCR).
#: "All are welcome to become members" and "All students are eligible" are not
#: (`_NOT_AUTOMATIC`), nor "all members of the Committee are members".
_AUTOMATIC = re.compile(
    r"\bautomatically\s+(become\s+|be\s+)?(an?\s+)?members?\b"
    rf"|\b(made\s+up|composed|consists?)\s+of\s+(all|every)\s+(\w+\s+){{0,3}}?{_BODY}\b"
    rf"|\bthe\s+body\s+of\s+(all|over\s+\d+|more\s+than\s+\d+)\s+(\w+\s+){{0,3}}?{_BODY}\b"
    rf"|\ball\s+(\w+\s+){{0,5}}?{_BODY}\b[^.;]{{0,60}}?\bare\s+(automatically\s+)?(\w+\s+)?members\b"
    rf"|\bevery\s+(\w+\s+){{0,5}}?{_BODY}\b[^.;]{{0,60}}?\bis\s+(automatically\s+)?an?\s+(\w+\s+)?"
    r"member\b",
    re.I,
)
#: A quote saying membership comes without joining: "you automatically become
#: a member", "all undergraduates are automatically members".
_AUTOMATIC_JOIN = re.compile(
    r"\bautomatic(ally)?\s+(become\s+|be\s+|are\s+|is\s+)?(an?\s+)?(\w+\s+)?members?(ship)?\b"
    r"|\bmembership\s+is\s+automatic\b",
    re.I,
)
#: A quote saying membership is NOT automatic ("you do not automatically
#: become a member", "students are not automatically members; register …").
_DENIES_AUTOMATIC = re.compile(
    r"(\b(not|never|no\s+longer)|n't)\s+(\w+\s+){0,2}automatic"
    r"|\bautomatic(ally)?\s+(\w+\s+){0,2}(not|never)\b",
    re.I,
)
#: A sentence saying who *may* be a member, not who is one.
_NOT_AUTOMATIC = re.compile(
    r"\b(welcome[ds]?|eligible|can|may|able|invited|encouraged|entitled|allowed|wish(ing)?|want"
    r"|if|opt)\b",
    re.I,
)
#: A trial reading that says what a newcomer actually meets.
_TRIAL_WORDS = re.compile(
    r"\b(tasters?|free\s+(\w+\s+)?(taster|session|trial|class|lesson|try)s?|first\s+session"
    r"|pre-?season|trials?|try[- ]?outs?|auditions?|selection|selected|tubbing|inductions?"
    r"|open\s+(days?|evenings?|sessions?|practices?|training)|(come\s+and\s+|have\s+)a\s+go"
    r"|try\s+(it\s+)?out|first\s+(\w+\s+){0,2}(weeks?|sessions?|classes|lessons)\b[^.;]{0,40}"
    r"\bfree)\b",
    re.I,
)
#: A trial timing named by term or week rather than by date, as written.
_TERM_LIKE = re.compile(
    r"\b(michaelmas|lent|easter|freshers'?|start of (the )?(term|year|season))\b", re.I
)
#: Chat platforms as pages write them (`CHAT_PLATFORMS`).
_CHAT_WORDS = {
    "whatsapp": r"whats\s?app",
    "discord": r"discord",
    "telegram": r"telegram",
    "slack": r"slack",
    "groupme": r"group\s?me",
}
_CHAT_NOUN = r"(group(\s?chats?)?s?|chats?|channels?|servers?|communit(y|ies)|workspaces?)"
#: A chat that is not the organisation's own: a hall's, a year's, alumni's,
#: parents', one person's number or a bot.
_NOT_OUR_CHAT = re.compile(
    r"\b(halls?|residents?|neighbou?rs?|staircases?|alumn(i|ae|us|a)|your\s+year|year\s+(group|chat)s?"
    r"|parents?|numbers?|bots?|my)\b",
    re.I,
)
#: An officer writing in the first person ("the many chats I will be sending").
_FIRST_PERSON = re.compile(r"\bI\b(?!\.)|\bI'(ll|m|ve|d)\b")
#: A link in text, with or without a scheme: a shortener (tiny.cc/x, bit.ly/x,
#: forms.gle/x) leads to an invite as surely as the invite itself. A bare
#: domain with no path ("your cam.ac.uk inbox") names a place, not a link.
_URLISH = re.compile(
    r"https?://\S+|www\.\S+|\b[\w-]+(\.[\w-]+)*\.(com|gg|me|org|uk|cc|ly|gle|ee|io|net|co|link|so"
    r"|gd|to|at|in)/[^\s)\]>\"']*",
    re.I,
)
#: A sentence telling a reader how to get onto a mailing list.
_LIST_JOIN = re.compile(
    r"\b(sign(ing)?\s+up|subscrib(e|ing)|join(ing)?|(be|get)\s+added|add\s+you(rself)?|register"
    r"|receive|get)\b[^.;!?]{0,60}\b(mailing[- ]?lists?|newsletters?|e-?mail\s+(list|bulletin)s?)\b"
    r"|\b(mailing[- ]?lists?|newsletters?)\b[^.;!?]{0,40}\b(sign\s+up|subscribe|join)\b",
    re.I,
)
#: An address written so a scraper cannot read it: never decoded, never kept.
_OBFUSCATED_ADDRESS = re.compile(
    r"[(\[{]\s*at\s*[)\]}]|[(\[{]\s*dot\s*[)\]}]|\b\w[\w.-]*\s+at\s+\w[\w-]*\s+dot\s+\w+\b", re.I
)
#: A UK phone number (one person's).
_PHONE = re.compile(r"(\+44\s?\(?0?\)?\s?|\b0)\d{2,4}[\s-]?\d{3,4}[\s-]?\d{3,4}\b")
#: What a link in a stored quote becomes.
LINK_WITHHELD = "[link withheld]"


def _private_join_text(text: str) -> bool:
    """Whether a how-to-join text holds an address (obfuscated or not) or a
    phone number: never published, recorded as withheld."""
    return "@" in text or bool(_OBFUSCATED_ADDRESS.search(text) or _PHONE.search(text))


def _withhold_links(quote: str | None) -> str | None:
    """`quote` with every link in it (an invite, a shortener) withheld."""
    return _URLISH.sub(LINK_WITHHELD, quote) if quote else quote


def _free_membership(quote: str) -> bool:
    """Whether `quote` says membership itself is free: a `_FREE_MEMBERSHIP`
    phrase in a clause with nothing that makes it about something else
    (`_NOT_FREE_MEMBERSHIP`), and no price anywhere in the quote."""
    if _PRICE.search(quote):
        return False
    return any(
        _FREE_MEMBERSHIP.search(clause) and not _NOT_FREE_MEMBERSHIP.search(clause)
        for clause in re.split(r"[.;!?]|,\s*but\b", quote)
    )


def _automatic(quote: str) -> bool:
    """Whether `quote` says everyone in a body of students is a member: an
    `_AUTOMATIC` sentence with no word of eligibility or welcome in it."""
    return any(
        _AUTOMATIC.search(sentence) and not _NOT_AUTOMATIC.search(sentence)
        for sentence in re.split(r"(?<=[.;!?])\s+", quote)
    )


def _chat_said(platform: str, quote: str) -> bool:
    """Whether `quote` speaks of the organisation's group chat on `platform`
    (a group, chat, channel, server or community next to its name), not of
    messaging one person there, a hall's, a year's or alumni's chat, or an
    officer's own messages."""
    if _NOT_OUR_CHAT.search(quote) or _FIRST_PERSON.search(quote):
        return False
    word = _CHAT_WORDS[platform]
    patterns = (
        rf"\b{word}\W+(\w+\W+){{0,2}}{_CHAT_NOUN}\b",
        rf"\b{_CHAT_NOUN}\s+(on|in|via)\s+(\w+\s+)?{word}\b",
    )
    return any(re.search(p, quote, re.I) for p in patterns)


def strip_markdown(text: str) -> str:
    """`text` without markdown marks: a link or image as its label, no
    emphasis, heading or bullet marks, no backslash escapes."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(\*\*|\*)(?=\S)|(?<=\S)(\*\*|\*)", "", text)
    text = re.sub(r"(?<!\w)(__|_)(?=\S)|(?<=\S)(__|_)(?!\w)", "", text)
    text = re.sub(r"^\s*#+\s*", "", text, flags=re.M)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.M)
    return re.sub(r"\\([\\`*_{}\[\]()#+\-.!])", r"\1", text)


def _body_chat(platform: str, quote: str) -> bool:
    """Whether `quote` names the chat as a JCR's or MCR's own: the body's
    name right before the platform ("the MCR WhatsApp group", "our JCR
    Discord"), not a society's or a year's chat it lists."""
    word = _CHAT_WORDS[platform]
    return bool(re.search(rf"\b(JCR|MCR|BCR|GCR)['’]?s?\s+(?i:{word})\b", quote))


_PARTNER_TYPES = {
    "company": "company",
    "ngo": "ngo",
    "public_body": "public_body",
    "uni_office": "uni_office",
    "department": "department",
    "college": "college",
    "other_university_society": "other_university_society",
}
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
#: A trial date as written: a day and month ("Sat 10 Oct", "10/10"), or ISO.
_DATE_LIKE = re.compile(
    r"\d{4}-\d{2}-\d{2}|\d{1,2}[/.]\d{1,2}|\b\d{1,2}(st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|"
    r"jul|aug|sep|oct|nov|dec)|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{1,2}\b",
    re.I,
)
_KEBAB = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


# A venue that names no place: a town alone or a vague phrase.
_VAGUE_VENUE = re.compile(
    r"^\s*(the\s+)?(cambridge|city\s+centre|various(\s+(venues|locations|places))?"
    r"|college\s+(venues|grounds|pitches)|colleges|tbc|tba)\s*\.?\s*$",
    re.IGNORECASE,
)
_NOTHING_STATED = re.compile(
    r"\b(no|not)\b[^.]*\b(stated|given|mentioned|listed|published|specified)\b",
    re.IGNORECASE,
)


class ExtractionMapper:
    """Turns one `OrgExtraction` into field claims on the pages that hold
    their quotes."""

    def __init__(
        self,
        target: Target,
        pages: list[Fetched],
        buckets: SiteRecords,
        call: OrgCall,
        found: set[str],
        links: list[Link],
        result: TargetResult,
        *,
        sporty: bool = False,
        chats: bool = True,
        body_chats: bool = False,
    ) -> None:
        self.target = target
        self.pages = pages
        self.buckets = buckets
        self.call = call
        self.found = found
        self.links = links
        self.result = result
        #: The prompt asked for the sport fields (`enrich.is_sporty`).
        self.sporty = sporty
        #: Group chats may be read off these pages (`enrich.chats_readable`):
        #: not on a host not named after the society, where its chats are the
        #: host's, nor on a JCR's or MCR's, which lists residents' chats.
        self.chats = chats
        #: On a JCR's or MCR's own site: a chat the quote names as the body's
        #: own ("the Christ's MCR WhatsApp group") is still read.
        self.body_chats = body_chats
        self.home = pages[0].url
        self.texts = {page.url: page.page.text if page.page else "" for page in pages}
        for page in pages:
            if (
                page.kind == SU_PROFILE
                and (plain := strip_markdown(self.texts[page.url])) != (self.texts[page.url])
            ):
                # The SU text is markdown; the model quotes what it reads as
                # prose ("Weekly Round, Thursdays 8pm" for "**Weekly Round**,
                # Thursdays 8pm"). Its quotes are checked against both.
                self.texts[page.url] += "\n\n" + plain
        self.kinds = {page.url: page.kind for page in pages}
        self.people: set[str] = set()
        #: Fields the deterministic reading already claimed (the LLM never does).
        self.deterministic = frozenset(found)
        #: field → page whose value was withheld (names someone / an address).
        self.withheld: dict[str, str] = {}
        #: The SU profile's text read with the pages (`SiteRecords.su_page`).
        self.su_urls = {page.url for page in pages if page.kind == SU_PROFILE}
        #: SU texts that name an earlier academic year ("Freshers' Fair 2020",
        #: "Summer 2021"): written for a year now past, so their sessions and
        #: trials are not read as current (nothing outranks them for an
        #: organisation with only an SU profile).
        self.stale_su = {
            url
            for url in self.su_urls
            if names_past_year(self.texts[url], buckets.by_url[url].retrieved_at)
        }
        #: The society's documents read with its pages: url → (kind, dated).
        self.documents: dict[str, tuple[str, bool]] = {}
        for page in pages:
            if is_document(page.kind):
                read_at = buckets.by_url[page.url].retrieved_at
                kind = document_kind(page.kind)
                dated = document_dated(
                    page.url, self.texts[page.url], read_at, kind=kind, words=page.words
                )
                self.documents[page.url] = (kind, dated)
        #: Words of the society's own name: never a person's (`names_someone`).
        self.own_words = tuple(re.findall(r"[^\W\d_]+", f"{target.name} {target.key}"))

    # -- attribution ---------------------------------------------------------------------

    def locate(self, quote: str | None) -> tuple[str, EvidenceMatch]:
        """The page holding `quote` (exact first), else the home page / ABSENT.
        The society's own pages come before its documents, and both before
        its SU text: a quote both hold is the site's."""
        for group in (
            [url for url in self.texts if url not in self.su_urls and url not in self.documents],
            [url for url in self.texts if url in self.documents],
            [url for url in self.texts if url in self.su_urls],
        ):
            best: tuple[str, EvidenceMatch] | None = None
            for url in group:
                match = check_quote(quote, self.texts[url])
                if match is EvidenceMatch.EXACT:
                    return url, match
                if match is EvidenceMatch.NORMALISED and best is None:
                    best = (url, match)
            if best is not None:
                return best
        return self.home, EvidenceMatch.ABSENT

    def origin(self, url: str) -> tuple[str, str]:
        """(source type, evidence) of what is read at `url`: the SU text's
        readings are the SU profile's and secondary."""
        if url in self.su_urls:
            return SU_PROFILE, SU_EVIDENCE
        return self.buckets.by_url[url].source_type, EVIDENCE

    def allowed(self, name: str, url: str) -> bool:
        """Whether a value of `name` read at `url` is kept (`SU_FIELDS`)."""
        if url in self.stale_su and name in SU_DATED_FIELDS:
            return False
        if url in self.documents:
            return name in allowed_fields(*self.documents[url])
        return self.restated(name, url)

    def restated(self, name: str, url: str) -> bool:
        """Whether this reading speaks for `name` at `url` at all: every LLM
        field on the society's pages, `SU_FIELDS` on the SU text, a
        document's on a document (`documents.restated_fields`). A stale SU
        text's or a dated document's dated fields are restated (as not
        found) though never read."""
        if url in self.documents:
            return name in restated_fields(self.documents[url][0])
        return url not in self.su_urls or name in SU_FIELDS

    def su_dated_quote(self, url: str, quote: str | None) -> bool:
        """Whether `quote`, read on the SU text or a document at `url`,
        names an earlier academic year ("£10 for the 2019-20 year"): then it
        says nothing current, whatever the field. On a document, a quote
        that names a person the model listed (an officer) is refused too."""
        if url not in self.su_urls and url not in self.documents:
            return False
        if url in self.documents and self.names_someone(quote):
            return True
        return bool(quote) and names_past_year(quote or "", self.buckets.by_url[url].retrieved_at)

    def names_someone(self, quote: str | None) -> bool:
        """Whether a quote may name a person (`redact.names_someone`): one
        the model listed, a personal address or CRSid, or a name by the D1
        rule. A document names its officers; such a quote is never stored."""
        return quote_names_someone(quote, sorted(self.people), self.own_words)

    def keeps(self, name: str, url: str, match: EvidenceMatch, quote: str | None) -> bool:
        """Whether a value of `name` quoted as `quote` (found at `url`, by
        `match`) is kept: `allowed` there and no dated or naming quote
        (`su_dated_quote`). A quote found on no page, when documents were
        read with the pages, may be a document's quoted loosely: it is held
        to every rule of every document read (the fields all of them may
        give, a dated one's rules, no named person)."""
        if not self.allowed(name, url) or self.su_dated_quote(url, quote):
            return False
        if match is not EvidenceMatch.ABSENT or not self.documents:
            return True
        if any(name not in allowed_fields(*document) for document in self.documents.values()):
            return False
        if self.names_someone(quote):
            return False
        dated = any(dated for _kind, dated in self.documents.values())
        return not (dated and names_past_year(quote or "", self.buckets.by_url[url].retrieved_at))

    def dated_at(self, url: str, match: EvidenceMatch) -> bool:
        """Whether a value read at `url` may be a dated document's: read
        there, or quoted from no page while a dated document was read."""
        if url in self.documents:
            return self.documents[url][1]
        return match is EvidenceMatch.ABSENT and any(d for _k, d in self.documents.values())

    def put(
        self,
        name: str,
        value: Any,
        quote: str | None,
        *,
        composed: tuple[str, ...] = (),
        no_links: bool = False,
    ) -> None:
        """Claim `value` on the page holding `quote`. ``composed``: texts
        inside the value the model may have written itself; the value is
        ``inferred`` unless each of them is on that page. ``no_links``: the
        stored quote has its links withheld (a chat's or a list's quote may
        hold an invite or a shortener to one)."""
        if value is None or name in self.found:
            return
        url, match = self.locate(quote)
        if not self.keeps(name, url, match, quote):
            return
        if name == "membership" and self.dated_at(url, match):
            # A dated document's prices (a free membership too) and notes are
            # a past year's; who may join is a standing rule.
            value = dated_membership(value)
            if value is None:
                return
            composed = tuple(text for text in composed if text in value.values())
        source_type, evidence = self.origin(url)
        obs = llm_field(
            name,
            value,
            quote=quote,
            source_text=self.texts[url],
            source_type=source_type,
            model=self.call.model,
            prompt_version=self.call.prompt_version,
            evidence=evidence,
        )
        if name in FREE_TEXT_FIELDS and not _on_page(value, self.texts[url]):
            # The quote is there; these words are the model's. A summary is
            # never "read from a published source".
            obs.status = "inferred"
        if any(not _on_page(text, self.texts[url]) for text in composed):
            obs.status = "inferred"
        if no_links:
            obs.evidence_quote = _withhold_links(obs.evidence_quote)
        self.buckets.add(url, obs)
        self.found.add(name)

    def put_text(self, name: str, item: Any, limit: int) -> None:
        """A free-text field: withheld (never stored, recorded as such) when
        it carries an address. Committee members' names are redacted at load
        (D1)."""
        if item is None or name in self.found:
            return
        value = self.public_text(item.value, limit, names_ok=True)
        if value is None:
            if item.value and item.value.strip():
                self.withheld.setdefault(name, self.locate(item.evidence_quote)[0])
            return
        self.put(name, value, item.evidence_quote)

    def put_items(self, name: str, items: list[tuple[Any, str]], *, no_links: bool = False) -> None:
        """A list value, item by item (`llm_items_field`); ``no_links`` as in
        `put`."""
        # Items quoted from the SU text are not this reading's to claim.
        located = [(item, *self.locate(item[1])) for item in items]
        located = [
            (item, url, match)
            for item, url, match in located
            if self.keeps(name, url, match, item[1])
        ]
        if not located or name in self.found:
            return
        # A document's items are its own, with its own source URL; the
        # pages' items are one value, at the page most of them came from.
        groups: dict[str, list[tuple[Any, str]]] = {}
        pages = [(item, url) for item, url, _match in located if url not in self.documents]
        if pages:
            votes = Counter(url for _item, url in pages)
            groups[votes.most_common(1)[0][0]] = [item for item, _url in pages]
        for item, url, _match in located:
            if url in self.documents:
                groups.setdefault(url, []).append(item)
        for url, group in groups.items():
            source_type, evidence = self.origin(url)
            obs = llm_items_field(
                name,
                group,
                source_texts=(
                    [self.texts[url]] if url in self.documents else list(self.texts.values())
                ),
                source_type=source_type,
                model=self.call.model,
                prompt_version=self.call.prompt_version,
                evidence=evidence,
            )
            if no_links:
                obs.evidence_quote = _withhold_links(obs.evidence_quote)
            self.buckets.add(url, obs)
        self.found.add(name)

    def public_text(self, text: str | None, limit: int, *, names_ok: bool = False) -> str | None:
        """Text for a public field: trimmed to `limit`, and refused if it
        carries an email address. ``names_ok``: a field the load step redacts
        (D1, `extract.redact`), so a committee member's name may stay for now;
        otherwise (a title, a venue) text naming one is refused."""
        if not text or not text.strip():
            return None
        value = " ".join(text.split()) if limit <= 500 else text.strip()
        if "@" in value:
            return None
        if not names_ok and any(_names(name, value) for name in self.people):
            return None
        if len(value) > limit:
            cut = value[: limit - 1].rsplit(" ", 1)[0]
            value = cut.rstrip(",;:") + "…"
        return value

    # -- the fields ----------------------------------------------------------------------

    def map(self, x: OrgExtraction) -> None:
        self.people = {person.name.strip() for person in x.committee if person.name.strip()}
        if self.people:
            # Private (never posted): what the D1 redaction must remove.
            home = self.buckets.by_url[self.home]
            home.broker["private_names"] = sorted(self.people)
        self.committee(x)
        for name, item, limit in (
            ("shortDescription", x.short_description, 200),
            ("description", x.description, 3_000),
            ("howToJoin", x.how_to_join, 2_000),
            ("timeCommitment", x.time_commitment, 500),
            ("accessibilityNote", x.accessibility_note, 2_000),
        ):
            self.put_text(name, item, limit)
        if x.beginner_friendly is not None:
            self.put(
                "beginnerFriendly", x.beginner_friendly.value, x.beginner_friendly.evidence_quote
            )
        for name, item in (("joinUrl", x.join_url), ("termcardUrl", x.termcard_url)):
            if item is not None and (url := self.known_link(item.value)):
                self.put(name, url, item.evidence_quote)
        self.membership(x)
        self.automatic_join(x)
        self.trials(x)
        self.put_items("categories", [(c.value, c.evidence_quote) for c in x.categories])
        self.put_items("activityTypes", [(a.value, a.evidence_quote) for a in x.activity_types])
        self.put_items("audiences", [(a.value, a.evidence_quote) for a in x.audiences])
        self.put_items(
            "languages",
            [
                (lang.value.lower(), lang.evidence_quote)
                for lang in x.languages
                if re.fullmatch(r"[a-zA-Z]{2}", lang.value)
            ],
        )
        tags = [
            tag.strip().lower()
            for tag in x.tags
            if _KEBAB.match(tag.strip().lower()) and len(tag) <= 40
        ]
        # Tags have no quote: with documents in the prompt, they could be
        # read off a document they may not come from, so none are kept.
        if (
            tags
            and "tags" not in self.found
            and self.home not in self.su_urls
            and not self.documents
        ):
            self.buckets.add(
                self.home,
                llm_field(
                    "tags",
                    tags[:6],
                    quote=None,
                    source_text="",
                    source_type="society_website",
                    model=self.call.model,
                    prompt_version=self.call.prompt_version,
                    evidence=EVIDENCE,
                ),
            )
            self.found.add("tags")
        self.sessions(x)
        self.needs_offers(x)
        self.partners(x)
        self.mailing_list(x)
        self.chat_channels(x)
        self.sport(x)
        self.restate()

    def membership(self, x: OrgExtraction) -> None:
        """The membership value (`_membership_value`). When the model gave
        none but its verified how-to-join quote says everyone in a group is a
        member, that quote is the membership: automatic, for whom it says."""
        if x.membership is not None:
            value = _membership_value(
                x.membership, lambda text, limit: self.public_text(text, limit, names_ok=True)
            )
            page_text = self.texts[self.locate(x.membership.evidence_quote)[0]]
            if (
                value
                and any("pricePence" in tier for tier in value["tiers"])
                and "eligibility" in value
                and not _on_page(value["eligibility"], page_text)
            ):
                # Priced tiers are read from the page; who may join, in the
                # model's own words, would make the whole reading inferred.
                # The prices are kept and the paraphrase left out.
                del value["eligibility"]
            # Who may join and what a fee note says are the model's words:
            # found only when those words are on the page, tiers or not.
            composed = tuple(value[k] for k in ("eligibility", "feeNote") if value and k in value)
            if self.membership_said(value, x.membership.evidence_quote):
                self.put("membership", value, x.membership.evidence_quote, composed=composed)
            if value is not None:
                return
        join = x.how_to_join
        quote = join.evidence_quote if join else ""
        if not quote or not _automatic(quote):
            return
        if self.locate(quote)[1] is EvidenceMatch.ABSENT:
            return
        if eligibility := self.public_text(quote, 300, names_ok=True):
            value = {"tiers": [], "automatic": True, "eligibility": eligibility}
            if self.membership_said(value, quote):
                self.put("membership", value, quote)

    def automatic_join(self, x: OrgExtraction) -> None:
        """How to join a body everyone in a group belongs to (a JCR, an MCR):
        when the model gave no how-to-join, its verified membership quote
        that says membership is automatic ("You automatically become a
        member if you are a postgraduate student at …") is the answer, in
        the page's own words."""
        found = x.membership
        if "howToJoin" in self.found or x.how_to_join is not None or found is None:
            return
        quote = found.evidence_quote or ""
        if (
            not _AUTOMATIC_JOIN.search(quote)
            or _DENIES_AUTOMATIC.search(quote)
            or _PRICE.search(quote)
        ):
            return
        if self.locate(quote)[1] is EvidenceMatch.ABSENT:
            return
        if (text := self.public_text(quote, 300, names_ok=True)) and not _private_join_text(text):
            self.put("howToJoin", text, quote)

    def membership_said(self, value: dict[str, Any] | None, quote: str | None) -> bool:
        """A membership reading of the society's own pages is kept; one quoted
        from its SU text only when it says something (`_says_membership`)."""
        url = self.locate(quote)[0]
        if url not in self.su_urls and url not in self.documents:
            return True
        return _says_membership(value, quote)

    def trials(self, x: OrgExtraction) -> None:
        """Trials as the model read them. A reading that says no trials are
        needed but names no taster, free session, pre-season, trial or
        selection says nothing a newcomer can use, and is left out."""
        found = x.trials
        if found is None or found.required is None:
            return
        trials: dict[str, Any] = {"required": found.required}
        page_text = self.texts[self.locate(found.evidence_quote)[0]]
        # As written, or not at all: a date cut mid-phrase would be stored
        # as words the source never wrote, and a date or term the page does
        # not hold is the model's ("in Michaelmas" for "at the start of the
        # season"). A term ("in Michaelmas") counts when the page says it.
        dates = [
            " ".join(d.split())
            for d in found.dates
            if (_DATE_LIKE.search(d) or _TERM_LIKE.search(d))
            and len(" ".join(d.split())) <= MAX_TRIAL_DATE_CHARS
            and _on_page(" ".join(d.split()), page_text)
        ][:10]
        if dates:
            trials["dates"] = dates
        if applies := self.public_text(found.applies_to, 120, names_ok=True):
            trials["appliesTo"] = applies
        note = self.public_text(found.note, 300, names_ok=True)
        if note:
            trials["note"] = note
        if (
            not found.required
            and not dates
            and "appliesTo" not in trials
            and not _TRIAL_WORDS.search(f"{note or ''} {found.evidence_quote}")
        ):
            return
        # Whom trials are for and the note are the model's words: found only
        # when those words are on the page.
        composed = tuple(trials[k] for k in ("appliesTo", "note") if k in trials)
        self.put("trials", trials, found.evidence_quote, composed=composed)

    def mailing_list(self, x: OrgExtraction) -> None:
        """A mailing list the pages describe: how to get onto it (roles, no
        address, no link in the text) and a sign-up link only when it is one
        of the links shown. Kept only with a verified quote."""
        found = x.mailing_list
        if found is None or "mailingList" in self.found:
            return
        if self.locate(found.evidence_quote)[1] is EvidenceMatch.ABSENT:
            return
        value: dict[str, Any] = {"platform": "other"}
        if url := self.known_link(found.signup_url):
            value = self.signup(url) or value
        how = found.how_to_join
        if how and how.strip() and _private_join_text(how):
            # An address (even written "x (at) y (dot) net") or a phone number.
            self.withheld.setdefault("mailingList", self.locate(found.evidence_quote)[0])
        elif how and not _URLISH.search(how):
            if text := self.public_text(how, 300, names_ok=True):
                value["howToJoin"] = text
            elif how.strip():
                self.withheld.setdefault("mailingList", self.locate(found.evidence_quote)[0])
        elif not (how and how.strip()) and not found.signup_url:
            # No how-to-join and no link given (a link refused leaves the
            # list's route unknown, not described): a quote that itself says how
            # to get onto the list is that how-to-join, as the page words it.
            quote = " ".join((found.evidence_quote or "").split())
            if (
                _LIST_JOIN.search(quote)
                and not _URLISH.search(quote)
                and not _private_join_text(quote)
                and (text := self.public_text(quote, 300, names_ok=True))
            ):
                value["howToJoin"] = text
        if "signupUrl" not in value and "howToJoin" not in value:
            return
        composed = (value["howToJoin"],) if "howToJoin" in value else ()
        self.put("mailingList", value, found.evidence_quote, composed=composed, no_links=True)

    def signup(self, url: str) -> dict[str, Any] | None:
        """A `mailingList` value for a sign-up link: a list service's
        (`mailing_list_of`), a hosted form, or a page of the site itself.
        Never anything else: a ``wa.me`` number is one person's phone, a
        chat platform's link is a chat, and a shortener can hide an invite."""
        listing = mailing_list_of(url)
        if listing is not None:
            return dict(listing[0])
        if is_form_service(url) or self.on_site(url):
            return {"platform": "other", "signupUrl": url}
        return None

    def on_site(self, url: str) -> bool:
        """Whether `url` is a page of the site read (its host, under the home
        page's path: a free builder's host is shared)."""
        home, there = urlsplit(self.home), urlsplit(url)
        if there.scheme not in ("http", "https"):
            return False
        if _bare_host(there.netloc) != _bare_host(home.netloc):
            return False
        base = home.path.rstrip("/")
        return not base or there.path == base or there.path.startswith(base + "/")

    def chat_channels(self, x: OrgExtraction) -> None:
        """Group chats the organisation runs, one per platform: kept only
        with a verified quote that speaks of a group chat on that platform
        (`_chat_said`). Never a URL: a how-to-join holding a link, an
        address or a phone number is left out, and links in the stored quote
        are withheld. None where the deterministic reader reads none
        (`self.chats`)."""
        if not (self.chats or self.body_chats):
            return
        items: list[tuple[Any, str]] = []
        seen: set[str] = set()
        for chat in x.chat_channels:
            quote = chat.evidence_quote
            if chat.platform in seen or not _chat_said(chat.platform, quote):
                continue
            if not self.chats and not _body_chat(chat.platform, quote):
                continue
            if self.locate(quote)[1] is EvidenceMatch.ABSENT:
                continue
            seen.add(chat.platform)
            value: dict[str, Any] = {"platform": chat.platform}
            how = chat.how_to_join
            text = self.public_text(how, 300, names_ok=True)
            # How to join is kept only as the page words it: the model's own
            # instruction ("Email the Secretary to be added") is not read.
            if (
                text
                and not _URLISH.search(text)
                and not _private_join_text(text)
                and chat_invite(text) is None
                and _on_page(text.rstrip(" .!?;:"), self.texts[self.locate(quote)[0]])
            ):
                value["howToJoin"] = text
            items.append((value, quote))
        self.put_items("chatChannels", items, no_links=True)

    def sport(self, x: OrgExtraction) -> None:
        """The sports-club fields, read only when they were asked for."""
        if not self.sporty or x.sport is None:
            return
        facts = x.sport
        self.put_items(
            "sport.genderCategories",
            [(g.value, g.evidence_quote) for g in facts.gender_categories],
        )
        venues: list[tuple[Any, str]] = []
        for venue in facts.venues:
            value = self.public_text(venue.value, 200)
            # A venue is copied, never composed: it must be on a page read.
            if (
                value
                and not value.endswith("…")
                and not _VAGUE_VENUE.match(value)
                and self.on_some_page(value)
            ):
                venues.append((value, venue.evidence_quote))
        self.put_items("sport.venues", venues)
        note = facts.kit_cost_note
        # A clause that only says nothing is stated is no fact: it is left
        # out, and a note with nothing else is no note.
        if note and _NOTHING_STATED.search(note.value):
            rest = _without_nothing_stated(note.value)
            # The rest stands only on a quote that says it: one sharing its
            # content words, not merely any quote long enough.
            if rest and not _supports(note.evidence_quote, rest):
                rest = None
            note = note.model_copy(update={"value": rest}) if rest else None
        self.put_text("sport.kitCostNote", note, 500)

    def on_some_page(self, value: str) -> bool:
        return any(_on_page(value, text) for text in self.texts.values())

    def restate(self) -> None:
        """Every LLM field on every page read: the value it gave, else a
        negative claim — `not_published` where a value was withheld, else
        `not_found` — so this reading replaces each page's previous one."""
        for name in LLM_FIELDS + (SPORT_FIELDS if self.sporty else ()):
            if name in self.deterministic:
                continue
            for url in self.texts:
                record = self.buckets.by_url[url]
                if not self.restated(name, url) or any(obs.field == name for obs in record.fields):
                    continue
                reason = "not_published" if self.withheld.get(name) == url else "not_found"
                absent = missing_field(
                    name, reason, extractor=self.call.model, evidence=self.origin(url)[1],
                    method="llm",
                )  # fmt: skip
                absent.prompt_version = self.call.prompt_version
                self.buckets.add(url, absent)

    def known_link(self, url: str | None) -> str | None:
        """`url` only if it is one of the links the model was shown."""
        if not url or chat_invite(url) is not None:
            # A chat invite is never stored, as a join link or otherwise.
            return None
        wanted = url.strip().rstrip("/")
        for link in self.links:
            if link.url.rstrip("/") == wanted:
                return link.url
        return None

    def committee(self, x: OrgExtraction) -> None:
        for person in x.committee:
            name, role = person.name.strip(), person.role.strip()
            if not _plausible_name(name) or not role or len(role) > 80:
                continue
            url, match = self.locate(person.evidence_quote)
            if (
                match is EvidenceMatch.ABSENT
                or url in self.documents
                or check_quote(name, self.texts[url]) is EvidenceMatch.ABSENT
            ):
                continue
            kind = self.kinds.get(url, "home")
            lists_committee = re.search(r"committee|exec|our team|meet the", self.texts[url], re.I)
            if kind not in PEOPLE_PAGES and not (kind == "home" and lists_committee):
                continue
            record = self.buckets.by_url[url]
            people = record.broker.setdefault("people", [])
            if all(p["name"] != name for p in people):
                people.append({"name": name, "role": role, "method": "llm"})
                self.result.stats.people += 1

    def sessions(self, x: OrgExtraction) -> None:
        seen: set[str] = set()
        for session in x.sessions:
            title = self.public_text(session.title, 300)
            if not title:
                continue
            url, match = self.locate(session.evidence_quote)
            if match is EvidenceMatch.ABSENT or url in self.stale_su:
                continue
            if url in self.documents and (
                not sessions_allowed(*self.documents[url])
                or self.su_dated_quote(url, session.evidence_quote)
            ):
                continue
            day = DAYS.index(session.day) if session.day else None
            start = (
                session.start_time
                if session.start_time and _HHMM.match(session.start_time)
                else None
            )
            end = session.end_time if session.end_time and _HHMM.match(session.end_time) else None
            try:
                key = session_key(self.target.key, title, day, start)
            except ValueError:
                continue
            if key in seen:
                continue
            seen.add(key)
            values: dict[str, Any] = {
                "title": title,
                "dayOfWeek": day,
                "startTime": start,
                "endTime": end,
            }
            values["venueText"] = self.public_text(session.venue, 300)
            values["termScope"] = session.term_scope
            values["note"] = self.public_text(session.note, 500, names_ok=True)
            page = self.buckets.by_url[url]
            source_type, evidence = self.origin(url)
            fields = [
                llm_field(
                    name,
                    value,
                    quote=session.evidence_quote,
                    source_text=self.texts[url],
                    source_type=source_type,
                    model=self.call.model,
                    prompt_version=self.call.prompt_version,
                    evidence=evidence,
                )
                for name, value in values.items()
                if value is not None
            ]
            self.buckets.records.append(
                Observation(
                    source_type=source_type,
                    source_key=f"{url}#session:{key}",
                    source_url=url,
                    retrieved_at=page.retrieved_at,
                    content_sha256=page.content_sha256,
                    entity_type="session",
                    identity=IdentityHints(name=title, known_key=key),
                    parent=IdentityHints(name=self.target.name, known_key=self.target.key),
                    entity_key=key,
                    fields=fields,
                )
            )
            self.result.stats.sessions += 1

    def needs_offers(self, x: OrgExtraction) -> None:
        for kind, items in (("needs", x.needs), ("offers", x.offers)):
            seen: set[str] = set()
            for item in items:
                url, match = self.locate(item.evidence_quote)
                if (
                    match is EvidenceMatch.ABSENT
                    or item.item in seen
                    or url in self.su_urls
                    or url in self.documents
                ):
                    continue
                seen.add(item.item)
                entries = self.buckets.by_url[url].broker.setdefault(kind, [])
                if all(entry["item"] != item.item for entry in entries):
                    entries.append(
                        {
                            "item": item.item,
                            "evidence_quote": item.evidence_quote[:1_000],
                            "method": "llm",
                        }
                    )

    def partners(self, x: OrgExtraction) -> None:
        seen: set[str] = set()
        for partner in x.sponsors_partners:
            name = " ".join(partner.name.split())
            if not name or len(name) > 120 or name.lower() in seen:
                continue
            if any(word in name.lower() for word in ("university of cambridge", "cambridge su")):
                continue
            url, match = self.locate(partner.evidence_quote)
            if (
                match is EvidenceMatch.ABSENT
                or url in self.su_urls
                or url in self.documents
                or check_quote(name, self.texts[url]) is EvidenceMatch.ABSENT
            ):
                continue
            seen.add(name.lower())
            sponsor = partner.relation == "sponsor"
            org_type = _PARTNER_TYPES.get(partner.kind)
            # One company is one counterpart, whatever legal form or office
            # the page wrote ("McKinsey & Company, Inc. Prague" → McKinsey).
            canonical, aliases = company_name(name) if org_type == "company" else (name, [])
            relationship = RelObs(
                type="sponsors" if sponsor else "partner_of",
                to_identity=IdentityHints(name=canonical, aliases=aliases, org_type=org_type),
                evidence_url=url,
                note=partner.evidence_quote[:300],
                direction="incoming" if sponsor else "outgoing",
                method="llm",
                evidence=EVIDENCE,
                quote_check=match.value,
                visibility="public" if sponsor else None,
            )
            record = self.buckets.by_url[url]
            self.result.partners.append(
                PartnerMention(record, relationship, partner.evidence_quote, self.texts[url])
            )
            self.result.stats.partners += 1


def _says_membership(value: dict[str, Any] | None, quote: str | None) -> bool:
    """An SU text's membership reading is kept only when it says something:
    a price or a stated period, or the quote speaks of membership (not just
    "open to all")."""
    if not value:
        return False
    tiers = value.get("tiers", [])
    stated = any("pricePence" in tier or "period" in tier for tier in tiers)
    return stated or bool(quote and re.search(r"\bmember", quote, re.IGNORECASE))


#: A personal address in a quote, or where one was withheld (`withhold_private`).
_PERSONAL_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+|\[personal email withheld\]")
#: A CRSid written on its own ("fe123"): one person's.
_CRSID = re.compile(r"(?<![\w.@/-])[a-z]{2,5}[0-9]{1,5}(?![\w@])")


def quote_names_someone(
    quote: str | None, people: Sequence[str] = (), own_words: Sequence[str] = ()
) -> bool:
    """Whether a document's quote may name a person: one of `people` (whom
    the model listed), a personal address (or where one was withheld), a
    CRSid, or a name by the D1 rule (`redact.names_someone`; `own_words`:
    the society's own name). Constitutions and handbooks name their
    officers: such a quote is never stored."""
    text = quote or ""
    if any(_names(name, text) for name in people if name.strip()):
        return True
    if _PERSONAL_ADDRESS.search(text) or _CRSID.search(text):
        return True
    return names_someone(text, list(people), own_words)


def _names(name: str, text: str) -> bool:
    """Whether `text` names the person `name` (a whole-word match; a single
    first name must also match its capital, so "Joy" is not "enjoy")."""
    words = name.split()
    pattern = r"(?<![\w])" + r"\s+".join(map(re.escape, words)) + r"(?![\w])"
    flags = re.IGNORECASE if len(words) > 1 else 0
    return re.search(pattern, text, flags) is not None


def _bare_host(netloc: str) -> str:
    host = netloc.lower().split(":")[0]
    return host.removeprefix("www.")


def _on_page(value: Any, page_text: str) -> bool:
    """Whether a free-text value is itself on the page (a trailing "…" from
    our own trimming aside)."""
    if not isinstance(value, str):
        return False
    text = value.removesuffix("…").strip()
    return check_quote(text, page_text) is not EvidenceMatch.ABSENT


def _stated_period(period: str | None, *texts: str | None) -> str | None:
    """`period` only when the tier's own words or the quote state it."""
    if period is None:
        return None
    words = _PERIOD_WORDS.get(period)
    return period if words and any(t and words.search(t) for t in texts) else None


def _membership_value(
    membership: Any, public_text: Callable[[str | None, int], str | None]
) -> dict[str, Any] | None:
    """The membership value, with every text through `public_text` (a label
    that names someone drops its tier; a note or bursary note is left out) and
    a period only where the text states it."""
    tiers = []
    for tier in membership.tiers:
        label = public_text(tier.label, 120)
        if not label:
            continue
        note = public_text(tier.note, 300)
        period = _stated_period(tier.period, tier.label, tier.note, membership.evidence_quote)
        entry: dict[str, Any] = {"label": label}
        if period is not None:
            entry["period"] = period
        if tier.price_pence is not None and period != "free":
            entry["pricePence"] = int(tier.price_pence)
        if note:
            entry["note"] = note
        tiers.append(entry)
    quote = membership.evidence_quote or ""
    if not tiers and _free_membership(quote):
        # "We have neither a membership fee nor ...": membership is free.
        tiers.append({"label": "Membership", "period": "free"})
    bursary = public_text(membership.bursary_note, 500)
    eligibility = public_text(membership.eligibility, 300)
    fee_note = public_text(membership.fee_note, 300)
    # Automatic only where the quote says everyone in a group is a member,
    # never on the model's word alone ("all welcome" is not membership).
    automatic: bool | None = None
    if membership.automatic is False:
        automatic = False
    elif _automatic(quote) and not any("pricePence" in tier for tier in tiers):
        # A priced tier says joining is not automatic, whatever else it says.
        automatic = True
    if automatic and not tiers and not eligibility:
        # Whom it is automatic for, in the page's own words.
        eligibility = public_text(quote, 300)
    if not (tiers or bursary or eligibility or fee_note or automatic):
        return None
    value: dict[str, Any] = {"tiers": tiers}
    if bursary:
        value["bursaryNote"] = bursary
    if membership.college_reimbursable is not None:
        value["collegeReimbursable"] = membership.college_reimbursable
    if eligibility:
        value["eligibility"] = eligibility
    if automatic is not None:
        value["automatic"] = automatic
    if fee_note:
        value["feeNote"] = fee_note
    return value


_STOPWORDS = frozenset(
    (
        "about",
        "after",
        "also",
        "been",
        "before",
        "does",
        "from",
        "have",
        "here",
        "into",
        "just",
        "more",
        "most",
        "only",
        "other",
        "over",
        "some",
        "such",
        "than",
        "that",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "very",
        "what",
        "when",
        "where",
        "which",
        "while",
        "will",
        "with",
        "would",
        "your",
        "stated",
        "given",
        "mentioned",
        "listed",
        "published",
        "specified",
    )
)


def _content_words(text: str) -> set[str]:
    return {
        word for word in re.findall(r"[a-z][a-z'-]{3,}", text.lower()) if word not in _STOPWORDS
    }


def _supports(quote: str | None, text: str) -> bool:
    """Whether `quote` says what `text` says, as far as words go: at least two
    of `text`'s content words (all of them, when it has fewer) are in it."""
    words = _content_words(text)
    if not words or not quote:
        return False
    shared = words & _content_words(quote)
    return len(shared) >= min(2, len(words))


def _without_nothing_stated(text: str) -> str | None:
    """`text` without its clauses that only say something is not stated;
    None when what is left is too short to be a fact."""
    clauses = re.split(r"(?<=[.;!?])\s+|;\s*", text.strip())
    kept = [c.strip() for c in clauses if c.strip() and not _NOTHING_STATED.search(c)]
    rest = " ".join(kept).strip().rstrip(";,").strip()
    if len(rest) < 15:
        return None
    return rest if rest.endswith((".", "!", "?")) else rest + "."


_ROLE_ONLY = re.compile(
    r"^(president|chair|secretary|treasurer|officer|committee|captain|vacant|tbc|tba|n/?a)$", re.I
)


def _plausible_name(name: str) -> bool:
    """A person's name as a committee page writes it — "Jane Doe", or just
    "Jane" (many list first names only) — not a role, address or sentence."""
    words = name.split()
    return (
        1 <= len(words) <= 5
        and len(name) <= 80
        and "@" not in name
        and not any(char.isdigit() for char in name)
        and all(word[0].isupper() for word in words if word[0].isalpha())
        and not _ROLE_ONLY.match(name)
    )


__all__ = [
    "FREE_TEXT_FIELDS",
    "LLM_FIELDS",
    "PEOPLE_PAGES",
    "SU_FIELDS",
    "ExtractionMapper",
    "quote_names_someone",
]
