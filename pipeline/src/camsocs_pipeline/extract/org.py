"""LLM extraction of an organisation's practical information from its own
website (T5), prompt ``org_v2`` (`prompts/org_v2.md`).

The model returns an `OrgExtraction`: every value with an
``evidence_quote``. Nothing here decides what is true — the enrichment stage
checks every quote against the page text it came from
(`extract.evidence.check_quote`), attributes the value to that page, and
records an unverified value as ``inferred`` (or drops it, for things that
would create entities: sessions, people, partners).

Robustness over strictness: enum values outside our vocabularies are dropped
item by item (a model inventing ``"technology"`` as a category loses that
item, not the whole reply), and unknown keys are ignored.

Results are cached under ``var/cache/llm/<prompt version>/<sha256>.json``,
keyed by model, prompt version and the exact prompt, so an unchanged site
costs no call on the next run.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from string import Template
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from camsocs_pipeline.extract.llm import LLMClient
from camsocs_pipeline.extract.memo import write_json_atomic
from camsocs_pipeline.models.vocab import (
    ACTIVITY_TYPES,
    AUDIENCES,
    CATEGORIES,
    CHAT_PLATFORMS,
    GENDER_CATEGORIES,
    MEMBERSHIP_PERIODS,
    NEED_OFFER_ITEMS,
    TERM_SCOPES,
)

logger = logging.getLogger(__name__)

#: org_v2 (2026-12-04): how_to_join no longer covers mailing lists or chats,
#: which have fields of their own; eligibility, team trials and tasters are
#: read. Claims under org_v1 meant the older semantics; the reply cache is
#: keyed on the version, so the first run after the bump is a full re-read.
PROMPT_VERSION = "org_v2"
PROMPT_PATH = Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md"

#: The prompt version in which each field's definition last changed (fields
#: not listed: org_v1). A model reading made under an earlier version meant
#: something else by the field and is never carried into a later reading
#: (`websites.enrich.carry_forward`); bump a field here whenever its wording
#: in the prompt changes its meaning.
FIELD_SEMANTICS: dict[str, str] = {
    "accessibilityNote": "org_v2",
    "trials": "org_v2",
    "howToJoin": "org_v2",
    "membership": "org_v2",
    "sport.kitCostNote": "org_v2",
    "mailingList": "org_v2",
    "chatChannels": "org_v2",
}


def _version_number(prompt_version: str | None) -> int | None:
    match = re.fullmatch(r"org_v(\d+)", prompt_version or "")
    return int(match.group(1)) if match else None


def same_semantics(field: str, prompt_version: str | None) -> bool:
    """Whether a reading of `field` made under `prompt_version` means what
    the current prompt means by it (`FIELD_SEMANTICS`)."""
    made = _version_number(prompt_version)
    since = _version_number(FIELD_SEMANTICS.get(field, "org_v1"))
    current = _version_number(PROMPT_VERSION)
    return (
        made is not None and since is not None and current is not None and since <= made <= current
    )


#: Characters of page text the model reads per organisation (all pages together).
TEXT_BUDGET = 20_000
#: Share of the budget per page kind before redistribution; what short pages
#: leave over goes to the longer ones (`budget_pages`).
PAGE_SHARE = {
    "home": 3_200,
    "about": 2_400,
    "join": 2_000,
    "committee": 1_200,
    "contact": 800,
    "events": 1_300,
    "sponsors": 800,
    "membership": 1_600,
    "faq": 2_000,
    "novices": 1_600,
    "termcard": 1_000,
    "lists": 600,
    "access": 1_200,
    "kit": 800,
    "regular": 1_200,
    "constitution": 1_200,
    "feedback": 500,
    # A page read because the site's navigation links it (`discover.fill_from_nav`).
    "page": 800,
}
#: Share of a society's own document (a PDF its pages link, page kind
#: ``document:<kind>``, `sources.websites.documents`), and also its cap: a
#: long constitution keeps its head and then its fact lines (`_cut`:
#: membership, fees, kit…) within these characters, and is never given what
#: shorter pages leave over (that goes to the site's own pages).
DOCUMENT_SHARE = 1_500
#: The page kind prefix of a document.
DOCUMENT_KIND_PREFIX = "document:"
#: Said to the model, among the organisation's context lines, only when a
#: document is read with the pages (so every other prompt, and its cached
#: reply, is unchanged): what a document's page block is.
DOCUMENT_CONTEXT = (
    "Pages whose kind starts with 'document:' are PDF documents the organisation "
    "links from its own site. A constitution states standing rules (who may be a "
    "member, how membership works), not this year's arrangements; a document that "
    "names an earlier year describes that year."
)
MAX_LINKS = 40

DAYS = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
PARTNER_KINDS = (
    "company",
    "ngo",
    "public_body",
    "uni_office",
    "department",
    "college",
    "student_society",
    "other_university_society",
    "other",
)


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


class QuotedText(_Model):
    value: str
    evidence_quote: str = ""


class QuotedBool(_Model):
    value: bool
    evidence_quote: str = ""


class Tier(_Model):
    label: str
    price_pence: int | None = Field(default=None, ge=0, le=1_000_000)
    #: None when the model gives none or an unknown one: never assumed.
    period: Literal[MEMBERSHIP_PERIODS] | None = None
    note: str | None = None

    @field_validator("period", mode="before")
    @classmethod
    def _period(cls, value: Any) -> Any:
        return value if value in MEMBERSHIP_PERIODS else None


class Membership(_Model):
    tiers: list[Tier] = Field(default_factory=list)
    bursary_note: str | None = None
    college_reimbursable: bool | None = None
    #: Who may be (or is) a member, as the pages state it.
    eligibility: str | None = None
    #: True only when the pages say all of a group ARE members (a JCR made
    #: up of all its college's undergraduates); never for "all welcome".
    automatic: bool | None = None
    #: A fee stated without an amount, or that membership is not needed.
    fee_note: str | None = None
    evidence_quote: str = ""


class Trials(_Model):
    #: None when the model gives none: the reading is then dropped, never
    #: assumed either way.
    required: bool | None = None
    #: The team or squad the trials select for, when not the whole group.
    applies_to: str | None = None
    dates: list[str] = Field(default_factory=list)
    note: str | None = None
    evidence_quote: str = ""


class MailingListMention(_Model):
    """How anyone gets onto the group's mailing list or newsletter."""

    how_to_join: str | None = None
    signup_url: str | None = None
    evidence_quote: str = ""


class ChatMention(_Model):
    """A group chat the organisation itself runs; never an invite link."""

    platform: Literal[CHAT_PLATFORMS]
    how_to_join: str | None = None
    evidence_quote: str = ""

    @field_validator("platform", mode="before")
    @classmethod
    def _platform(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value


def _in_vocab(items: Any, values: tuple[str, ...]) -> list[Any]:
    """The items whose ``value`` is in the vocabulary; the rest are dropped."""
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict) and item.get("value") in values]


class Category(_Model):
    value: Literal[CATEGORIES]
    evidence_quote: str = ""


class ActivityType(_Model):
    value: Literal[ACTIVITY_TYPES]
    evidence_quote: str = ""


class Audience(_Model):
    value: Literal[AUDIENCES]
    evidence_quote: str = ""


class Gender(_Model):
    value: Literal[GENDER_CATEGORIES]
    evidence_quote: str = ""


class SportFacts(_Model):
    """Asked of sports clubs only (`render_prompt(sporty=True)`)."""

    gender_categories: list[Gender] = Field(default_factory=list)
    venues: list[QuotedText] = Field(default_factory=list)
    kit_cost_note: QuotedText | None = None

    @field_validator("gender_categories", mode="before")
    @classmethod
    def _genders(cls, value: Any) -> Any:
        return _in_vocab(value, GENDER_CATEGORIES)

    @field_validator("venues", mode="before")
    @classmethod
    def _venues(cls, value: Any) -> Any:
        if not isinstance(value, list):
            return []
        return [v for v in value if isinstance(v, dict) and isinstance(v.get("value"), str)][:6]


class Language(_Model):
    value: str = Field(description="ISO 639-1 code, e.g. de")
    evidence_quote: str = ""


class Session(_Model):
    title: str
    day: Literal[DAYS] | None = None
    start_time: str | None = Field(default=None, description="HH:MM, 24-hour")
    end_time: str | None = Field(default=None, description="HH:MM, 24-hour")
    venue: str | None = None
    term_scope: Literal[TERM_SCOPES] | None = None
    note: str | None = None
    evidence_quote: str = ""

    @field_validator("day", mode="before")
    @classmethod
    def _day(cls, value: Any) -> Any:
        if isinstance(value, str) and value.strip().lower() in DAYS:
            return value.strip().lower()
        return None

    @field_validator("term_scope", mode="before")
    @classmethod
    def _term(cls, value: Any) -> Any:
        return value if value in TERM_SCOPES else None


class NeedOffer(_Model):
    item: Literal[NEED_OFFER_ITEMS]
    evidence_quote: str = ""


class Person(_Model):
    name: str
    role: str
    evidence_quote: str = ""


class Partner(_Model):
    name: str
    relation: Literal["sponsor", "partner"] = "partner"
    kind: Literal[PARTNER_KINDS] = "other"
    evidence_quote: str = ""

    @field_validator("kind", mode="before")
    @classmethod
    def _kind(cls, value: Any) -> Any:
        return value if value in PARTNER_KINDS else "other"

    @field_validator("relation", mode="before")
    @classmethod
    def _relation(cls, value: Any) -> Any:
        return value if value in ("sponsor", "partner") else "partner"


class OrgExtraction(_Model):
    """What the model may say about one organisation. Every value is quoted."""

    is_about_organisation: bool = True
    short_description: QuotedText | None = None
    description: QuotedText | None = None
    how_to_join: QuotedText | None = None
    join_url: QuotedText | None = None
    membership: Membership | None = None
    beginner_friendly: QuotedBool | None = None
    trials: Trials | None = None
    time_commitment: QuotedText | None = None
    activity_types: list[ActivityType] = Field(default_factory=list)
    audiences: list[Audience] = Field(default_factory=list)
    languages: list[Language] = Field(default_factory=list)
    categories: list[Category] = Field(default_factory=list, max_length=3)
    tags: list[str] = Field(default_factory=list, max_length=8)
    sessions: list[Session] = Field(default_factory=list)
    termcard_url: QuotedText | None = None
    accessibility_note: QuotedText | None = None
    needs: list[NeedOffer] = Field(default_factory=list)
    offers: list[NeedOffer] = Field(default_factory=list)
    committee: list[Person] = Field(default_factory=list)
    sponsors_partners: list[Partner] = Field(default_factory=list)
    mailing_list: MailingListMention | None = None
    chat_channels: list[ChatMention] = Field(default_factory=list)
    #: Only in the sports-club prompt; None in every other reading.
    sport: SportFacts | None = None

    @field_validator("activity_types", mode="before")
    @classmethod
    def _activity(cls, value: Any) -> Any:
        return _in_vocab(value, ACTIVITY_TYPES)

    @field_validator("audiences", mode="before")
    @classmethod
    def _audiences(cls, value: Any) -> Any:
        return _in_vocab(value, AUDIENCES)

    @field_validator("categories", mode="before")
    @classmethod
    def _categories(cls, value: Any) -> Any:
        return _in_vocab(value, CATEGORIES)[:3]

    @field_validator("needs", "offers", mode="before")
    @classmethod
    def _need_offer(cls, value: Any) -> Any:
        if not isinstance(value, list):
            return []
        return [v for v in value if isinstance(v, dict) and v.get("item") in NEED_OFFER_ITEMS]

    @field_validator("chat_channels", mode="before")
    @classmethod
    def _chats(cls, value: Any) -> Any:
        if not isinstance(value, list):
            return []
        return [
            v
            for v in value
            if isinstance(v, dict) and str(v.get("platform", "")).lower() in CHAT_PLATFORMS
        ]

    @field_validator("tags", mode="before")
    @classmethod
    def _tags(cls, value: Any) -> Any:
        return [tag for tag in value if isinstance(tag, str)][:8] if isinstance(value, list) else []


# --- the prompt -------------------------------------------------------------------------


@dataclass(frozen=True)
class PromptPage:
    kind: str
    url: str
    text: str


#: SU category (data-model §5) → our categories it maps onto.
SU_CATEGORY_HINTS: dict[str, tuple[str, ...]] = {
    "academic life": ("academic", "science_tech"),
    "skills & professional development": (
        "careers_professional",
        "entrepreneurship",
        "science_tech",
    ),
    "creative & media": ("arts_creative", "music", "theatre_film_dance", "media_publishing"),
    "cultural & faith": ("cultural_international", "faith", "identity_wellbeing"),
    "political & causes": ("politics_debate", "causes_volunteering"),
    "hobbies & interests": ("hobbies_games", "identity_wellbeing"),
    "sports & activities": ("sport", "outdoors"),
}


#: A page kind's share when its URL says it is about the group's past: a
#: long history page must not crowd out training and membership pages.
HISTORY_SHARE = 600
_HISTORY_URL = re.compile(r"histor|heritage|alumni|archive", re.I)

#: Consecutive non-empty lines that, seen again, are the site's chrome (a
#: navigation menu, a footer) rather than page content. Four, so that a table
#: whose rows share a value or two ("Tu&Th 17:30-19:30") keeps every row.
CHROME_RUN = 4
#: Within one page a repeat is chrome only when it is this long (a menu shown
#: twice): shorter repeats are items alike ("19:45 / 21:15 / Google Calendar"
#: under each event) and stay.
IN_PAGE_RUN = 8
#: Lines that are consent or platform boilerplate, never a fact about the group.
_BOILERPLATE = re.compile(
    r"^\s*(skip to (main )?content|report abuse|powered by\b.{0,40}|accept( all)? cookies"
    r"|essential (cookies )?only|reject( all)? cookies|cookie (settings|preferences|policy)"
    r"|privacy policy|this site is protected by recaptcha.*|manage (cookies|consent))\s*$"
    r"|\bcookies?\b.{0,300}\b(consent|continuing to browse|brows(er|ers|ing)|web ?site|this site"
    r"|analytics|third[- ]party|personalise|tracking)\b",
    re.I,
)
#: Lines worth keeping from the part of a long page past its head: the facts
#: the fields ask for (prices, days and times, joining, trials, kit, access,
#: chats, mailing lists).
FACT_LINE = re.compile(
    r"£\s?\d|\b\d{1,2}([:.]\d{2})?\s?(am|pm)\b|\b([01]?\d|2[0-3])[:.][0-5]\d\b"
    r"|\b(mon|tues|wednes|thurs|fri|satur|sun)days?\b"
    r"|\b(members?(hip)?|fees?|subscriptions?|free|join(ing)?|tasters?|trials?|auditions?"
    r"|try[- ]?outs?|selection|pre-?season|training|sessions?|practices?|rehearsals?"
    r"|kit|equipment|borrow|lend|hire|provided?|accessib\w*|disab\w*|wheelchair|step[- ]free"
    r"|neurodiver\w*|whats ?app|discord|telegram|slack|groupme|mailing ?list|newsletter)\b",
    re.I,
)
#: Share of a long page's allowance kept as its head before fact lines.
HEAD_SHARE = 0.5
#: Marks text left out between kept parts of a page; never inside a quote.
GAP = "[…]"


def _norm_line(line: str) -> str:
    return " ".join(line.split()).casefold()


def strip_site_chrome(pages: list[PromptPage]) -> list[PromptPage]:
    """Each page without what the site repeats around its content: a run of
    `CHROME_RUN` lines already seen on an earlier page is dropped, and so is
    a run of at least `IN_PAGE_RUN` lines repeated within one page (only its
    first showing stays); consent or platform boilerplate lines are dropped.
    Shorter repeats within a page (an event's times under every event) stay.
    Every line kept is the page's own text, so quotes stay verifiable
    against the full page."""
    earlier: set[tuple[str, ...]] = set()
    out: list[PromptPage] = []
    for page in pages:
        lines = page.text.split("\n")
        content = [i for i, line in enumerate(lines) if line.strip()]
        drop: set[int] = set()
        here: set[tuple[str, ...]] = set()
        #: Starts of runs repeated within this page, to be dropped when their
        #: overlapping runs together cover `IN_PAGE_RUN` lines.
        repeats: list[int] = []
        for start in range(len(content) - CHROME_RUN + 1):
            run_at = content[start : start + CHROME_RUN]
            run = tuple(_norm_line(lines[i]) for i in run_at)
            if run in earlier:
                drop.update(run_at)
            elif run in here:
                repeats.append(start)
            here.add(run)
        for first, last in _spans(repeats):
            if last - first + CHROME_RUN >= IN_PAGE_RUN:
                drop.update(content[first : last + CHROME_RUN])
        earlier |= here
        drop.update(i for i in content if _BOILERPLATE.search(lines[i]))
        kept = [line for i, line in enumerate(lines) if i not in drop]
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
        out.append(PromptPage(page.kind, page.url, text))
    return out


def _spans(starts: list[int]) -> list[tuple[int, int]]:
    """Consecutive runs of `starts` as (first, last) pairs."""
    spans: list[tuple[int, int]] = []
    for start in starts:
        if spans and start == spans[-1][1] + 1:
            spans[-1] = (spans[-1][0], start)
        else:
            spans.append((start, start))
    return spans


def budget_pages(pages: list[PromptPage], budget: int = TEXT_BUDGET) -> list[PromptPage]:
    """Cut each page's text to its share of `budget`, giving what short pages
    leave over to the longer ones. The site's repeated chrome is removed
    first (`strip_site_chrome`), and a page still too long keeps its head and
    then the lines that hold facts the fields ask for (`_cut`). A document
    is held to `DOCUMENT_SHARE` characters."""
    pages = strip_site_chrome(pages)
    shares = {i: _share(page) for i, page in enumerate(pages)}
    total = sum(shares.values()) or 1
    allowance = {i: budget * share / total for i, share in shares.items()}
    spare = 0.0
    for i, page in enumerate(pages):
        if page.kind.startswith(DOCUMENT_KIND_PREFIX) and allowance[i] > DOCUMENT_SHARE:
            # A document never takes more than its share (`DOCUMENT_SHARE`).
            spare += allowance[i] - DOCUMENT_SHARE
            allowance[i] = DOCUMENT_SHARE
    spare += sum(max(0.0, allowance[i] - len(page.text)) for i, page in enumerate(pages))
    hungry = [
        i
        for i, page in enumerate(pages)
        if len(page.text) > allowance[i] and not page.kind.startswith(DOCUMENT_KIND_PREFIX)
    ]
    out: list[PromptPage] = []
    for i, page in enumerate(pages):
        limit = allowance[i] + (spare / len(hungry) if i in hungry else 0)
        out.append(PromptPage(page.kind, page.url, _cut(page.text, int(limit))))
    return out


def _share(page: PromptPage) -> int:
    if page.kind.startswith(DOCUMENT_KIND_PREFIX):
        return DOCUMENT_SHARE
    share = PAGE_SHARE.get(page.kind, 1_000)
    if page.kind == "about" and _HISTORY_URL.search(page.url):
        return min(share, HISTORY_SHARE)
    return share


def _head(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind("\n")
    if space < limit * 0.8:
        space = cut.rfind(" ")
    return cut[: space if space > limit * 0.5 else limit].rstrip()


def _cut(text: str, limit: int) -> str:
    """`text` within `limit`: whole when it fits; else its head (`HEAD_SHARE`
    of the limit), then, in page order, the later lines matching `FACT_LINE`
    with the line before each (its heading), runs separated by `GAP`. Every
    kept line is verbatim page text."""
    if len(text) <= limit:
        return text
    head = _head(text, int(limit * HEAD_SHARE))
    lines = text[len(head) :].split("\n")
    # The first line may be the rest of one the head cut mid-way.
    if not text[len(head) : len(head) + 1].startswith("\n") and lines:
        lines[0] = ""
    room = limit - len(head)
    picked: list[int] = []
    for i, line in enumerate(lines):
        if not line.strip() or not FACT_LINE.search(line):
            continue
        want = [j for j in (i - 1, i) if j >= 0 and lines[j].strip() and j not in picked]
        joins = bool(picked) and want[0] == picked[-1] + 1
        cost = sum(len(lines[j]) + 1 for j in want) + (0 if joins else len(GAP) + 1)
        if cost > room:
            continue
        picked.extend(want)
        room -= cost
    if not picked:
        return head
    parts = [head]
    for n, j in enumerate(picked):
        if n == 0 or j != picked[n - 1] + 1:
            parts.append(GAP)
        parts.append(lines[j].rstrip())
    return "\n".join(parts)


def render_prompt(
    *,
    name: str,
    context: list[str],
    pages: list[PromptPage],
    links: list[tuple[str, str]],
    su_category: str | None = None,
    sporty: bool = False,
) -> str:
    """The prompt for one organisation. ``sporty`` adds the sports-club
    fields (`SPORT_FIELDS`); without it the text is exactly what it was
    before they existed, so readings of other groups stay cached."""
    template = Template(PROMPT_PATH.read_text(encoding="utf-8"))
    hint = ""
    if su_category:
        mapped = SU_CATEGORY_HINTS.get(su_category.strip().lower())
        hint = f' The Cambridge SU files it under "{su_category}"'
        hint += f" (usually {', '.join(mapped)})." if mapped else "."
    blocks = [
        f"=== PAGE {number}: {page.kind} | {page.url} ===\n{page.text or '(no text)'}"
        for number, page in enumerate(budget_pages(pages), start=1)
    ]
    link_lines = [f"- [{text or 'link'}]({url})" for text, url in links[:MAX_LINKS]]
    return template.safe_substitute(
        name=name,
        context="\n".join(context) or "(nothing else is known)",
        category_hint=hint,
        sport_fields=SPORT_FIELDS if sporty else "",
        pages="\n\n".join(blocks),
        links="\n".join(link_lines) or "(none)",
    )


#: Appended to the field list for a sports club (prompts/org_v2_sport.md). It
#: starts with a newline so the line it follows is unchanged when left out.
SPORT_FIELDS = (
    "\n" + (PROMPT_PATH.parent / f"{PROMPT_VERSION}_sport.md").read_text(encoding="utf-8").rstrip()
)


# --- the call ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OrgCall:
    extraction: OrgExtraction
    model: str
    prompt_version: str
    cached: bool
    seconds: float
    #: The reply's identity: a hash of the model and what it answered
    #: (`reply_id`). A cached replay has the digest of the reply it replays;
    #: a fresh sample (a changed prompt, a pruned or unreadable cache) has
    #: another unless it answered word for word the same.
    digest: str = ""


def reply_id(model: str, extraction: Mapping[str, Any]) -> str:
    """The identity of a model reply (`OrgCall.digest`)."""
    canonical = json.dumps(
        {"model": model, "extraction": extraction}, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def extract_org(client: LLMClient, prompt: str, *, cache_dir: Path | None = None) -> OrgCall:
    """Run the extraction (bulk model), or return the cached result for the
    identical prompt. Raises `LLMValidationError` / transport errors as the
    client does."""
    model = client.model_for("bulk")
    digest = hashlib.sha256(f"{model}\n{PROMPT_VERSION}\n{prompt}".encode()).hexdigest()
    path = cache_dir / "llm" / PROMPT_VERSION / f"{digest}.json" if cache_dir else None
    if path is not None and path.exists():
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            extraction = OrgExtraction.model_validate(cached["extraction"])
            reply = reply_id(cached["model"], cached["extraction"])
            return OrgCall(extraction, cached["model"], PROMPT_VERSION, True, 0.0, reply)
        except (OSError, ValueError, KeyError) as error:
            logger.warning("Ignoring unreadable LLM cache %s: %s", path, error)
    started = time.monotonic()
    call = client.complete_json(
        schema=OrgExtraction,
        messages=[{"role": "user", "content": prompt}],
        prompt_version=PROMPT_VERSION,
        tier="bulk",
    )
    seconds = time.monotonic() - started
    payload = {"model": call.model, "extraction": call.value.model_dump(mode="json")}
    if path is not None:
        write_json_atomic(path, payload)
    reply = reply_id(call.model, payload["extraction"])
    return OrgCall(call.value, call.model, PROMPT_VERSION, False, seconds, reply)


__all__ = [
    "DAYS",
    "DOCUMENT_CONTEXT",
    "DOCUMENT_KIND_PREFIX",
    "DOCUMENT_SHARE",
    "FIELD_SEMANTICS",
    "PROMPT_VERSION",
    "SPORT_FIELDS",
    "SU_CATEGORY_HINTS",
    "TEXT_BUDGET",
    "OrgCall",
    "OrgExtraction",
    "PromptPage",
    "SportFacts",
    "budget_pages",
    "extract_org",
    "render_prompt",
    "reply_id",
    "same_semantics",
]
