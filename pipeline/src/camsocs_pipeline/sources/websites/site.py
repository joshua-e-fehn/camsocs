"""What one organisation's site reading produces: the target, the pages
fetched, the observations per page, the counts — shared by the enricher
(`enrich.py`) and the LLM answer's mapping (`mapping.py`)."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime

from camsocs_pipeline.extract.llm import NoLLMHost, assert_llm_source_allowed
from camsocs_pipeline.models.observation import (
    FetchInfo,
    FieldObs,
    IdentityHints,
    Observation,
    RelObs,
)
from camsocs_pipeline.sources.base import FetchResult, PoliteClient
from camsocs_pipeline.sources.links import host_of, name_tokens
from camsocs_pipeline.sources.policy import SOCIETY_WEBSITE, FetchPurpose, ai_optout_override
from camsocs_pipeline.sources.su import academic_year_of
from camsocs_pipeline.sources.websites.page import Page
from camsocs_pipeline.sources.websites.render import RENDERED_NOTE

#: An organisation's own website or Linktree is its own channel.
EVIDENCE = "primary"


#: The source type of an SU profile's text read by the model.
SU_PROFILE = "su_profile"
#: Values read from SU text are `secondary`: the description can be years
#: old, so a society's own website (primary) outranks it.
SU_EVIDENCE = "secondary"


#: A year in text, unless it dates the society's history ("founded in 1998",
#: "since 2015") or names a statute ("the Charities Act 2011", "the Data
#: Protection Act 2018"), which say nothing about when the text was written.
_YEAR = re.compile(r"\b(20[0-9]{2})\b")
_HISTORY = re.compile(
    r"(found|establish|since|formed|began|begun|started|created|history|anniversary|origin)"
    r"\w*\W+(\w+\W+){0,3}$",
    re.IGNORECASE,
)
_STATUTE = re.compile(r"\b(Act|Acts|Regulations|Order)\s+(of\s+)?$")


def names_past_year(text: str, retrieved_at: datetime) -> bool:
    """Whether `text` names a year before the academic year it was read in
    ("2020" or "2025-26" read in 2026-27), other than a founding year or a
    statute's ("the Charities Act 2011")."""
    current = int(academic_year_of(retrieved_at)[:4])
    for match in _YEAR.finditer(text):
        year = int(match.group(1))
        before = text[max(0, match.start() - 60) : match.start()]
        if year >= current or _HISTORY.search(before) or _STATUTE.search(before):
            continue
        # "2025-26" read in 2026-27 is past; "2026-27" starts with the current year.
        return True
    return False


@dataclass(frozen=True)
class SuText:
    """What the society wrote on its SU profile (short and long description,
    as the `su_profile` harvest staged them: CRSids and chat invites already
    withheld), read again by the model with its own pages. Nothing is
    fetched for it."""

    url: str
    text: str
    retrieved_at: datetime
    content_sha256: str | None = None


@dataclass
class Target:
    """One resolved organisation to enrich."""

    key: str
    name: str
    aliases: list[str] = field(default_factory=list)
    org_type: str | None = None
    level: str | None = None
    college: str | None = None
    su_category: str | None = None
    sport_registered: bool = False
    instagram: str | None = None
    website: str | None = None
    linktree: str | None = None
    #: Other websites the registers state, in their order: read when the
    #: first answers dead, so a fallback is never shown unchecked.
    fallbacks: list[str] = field(default_factory=list)
    #: The SU profile's text, when it has one (`SuText`).
    su: SuText | None = None

    @property
    def words(self) -> set[str]:
        return name_tokens(self.name, *self.aliases)


@dataclass
class Fetched:
    kind: str
    result: FetchResult
    page: Page | None = None
    #: A document's link: its anchor, file name and a bare anchor's sentence
    #: (`documents.DocumentLink.words`), which may date it.
    words: str = ""
    #: The page was read as a headless browser rendered it (`render.py`).
    rendered: bool = False
    #: The page is an app's shell that did not render: not read this run.
    render_failed: bool = False

    @property
    def url(self) -> str:
        return self.result.final_url or self.result.url


def fetch_info(result: FetchResult) -> FetchInfo:
    """The page's `sources` row. A page read only because the society purpose
    overrode robots.txt (`sources/policy.py`) is ``disallowed`` with the
    override in its access note."""
    if result.outcome == "disallowed_by_robots":
        return FetchInfo(robots_verdict="disallowed", access_note=result.detail)
    notes = [result.override] if result.override else []
    if result.outcome not in ("fetched", "unchanged"):
        notes.append(result.detail or result.outcome)
    return FetchInfo(
        http_status=result.status,
        robots_verdict="disallowed" if result.override else "allowed",
        access_note="; ".join(notes) or None,
    )


def ai_reading(
    client: PoliteClient, page: Page | None, purpose: FetchPurpose = SOCIETY_WEBSITE
) -> str:
    """Whether a page's text may reach the model (§14), checked per page:
    ``allowed`` (no AI opt-out), ``override`` (an opt-out — an AI crawler
    blocked by name, ``Content-Signal: ai-input=no``, or the page's own
    ``noai`` / ``noimageai`` — that the D3 society override lifts; the
    caller records `policy.AI_OVERRIDE_NOTE`) or ``refused`` (talks.cam,
    tbc.xyz, a general host, or a page not read)."""
    if page is None:
        return "refused"
    try:
        assert_llm_source_allowed(page.url)
    except NoLLMHost:
        return "refused"
    opted_out = bool({"noai", "noimageai"} & page.robots) or not client.ai_input_allowed(page.url)
    if not opted_out:
        return "allowed"
    return "override" if ai_optout_override(page.url, purpose) else "refused"


def with_note(fetch: FetchInfo | None, note: str) -> FetchInfo | None:
    """`fetch` with `note` added to its access note (once)."""
    if fetch is None:
        return None
    current = fetch.access_note
    if current and note in current.split("; "):
        return fetch
    return fetch.model_copy(update={"access_note": f"{current}; {note}" if current else note})


def when(result: FetchResult) -> datetime:
    try:
        return datetime.fromisoformat(result.fetched_at)
    except ValueError:
        return datetime.now(UTC)


@dataclass
class PartnerMention:
    """A sponsor / partner named on a page, waiting for its key (the stage
    keys them on one thread: the resolver is not thread-safe)."""

    record: Observation
    relationship: RelObs
    quote: str
    page_text: str


@dataclass
class Stats:
    pages: int = 0
    llm_calls: int = 0
    llm_cached: int = 0
    llm_seconds: float = 0.0
    llm_failed: int = 0
    llm_skipped_robots: int = 0
    #: The society's own documents read (`websites.documents`).
    documents: int = 0
    fields_found: int = 0
    fields_inferred: int = 0
    fields_missing: int = 0
    people: int = 0
    sessions: int = 0
    partners: int = 0
    unreachable: int = 0
    disallowed: int = 0
    not_about: int = 0
    by_field: Counter = field(default_factory=Counter)

    def add(self, other: Stats) -> None:
        for name, value in vars(other).items():
            if name == "by_field":
                self.by_field.update(value)
            else:
                setattr(self, name, getattr(self, name) + value)


@dataclass
class TargetResult:
    target: Target
    website: list[Observation] = field(default_factory=list)
    #: The website just read answered dead (404/410, a login wall, nothing).
    website_dead: bool = False
    #: A stated website failed in a way that may pass (a 5xx, a timeout): no
    #: dead-site claim unless it has failed for weeks (`enrich._website`).
    transient_failure: bool = False
    #: The dead-site claims such a failure earned after weeks, by page: lifted
    #: again when its whole host is down (`enrich.enrich_all`).
    lasting_failures: list[tuple[Observation, FieldObs]] = field(default_factory=list)
    #: Its home page answered in this run (not served fresh from the cache):
    #: counted against a host's failing sites (`enrich._host_outage`).
    home_answered: bool = False
    linktree: list[Observation] = field(default_factory=list)
    #: The model's readings of the SU profile's text (source type `su_profile`).
    su_profile: list[Observation] = field(default_factory=list)
    #: Whether the model read the SU text this run.
    su_read: bool = False
    partners: list[PartnerMention] = field(default_factory=list)
    stats: Stats = field(default_factory=Stats)
    notes: list[str] = field(default_factory=list)
    #: The text of every page the model read this run, by URL: an earlier
    #: reading's quote is checked against it before it is carried forward
    #: (`enrich.carry_forward`).
    page_texts: dict[str, str] = field(default_factory=dict)
    #: The society's documents read this run (`websites.documents`), by URL:
    #: their kind (``constitution``), so an earlier reading of a document is
    #: carried forward only where the document may give the field.
    documents: dict[str, str] = field(default_factory=dict)
    #: Those of them written for an earlier academic year
    #: (`documents.document_dated`, which reads their link too).
    dated_documents: set[str] = field(default_factory=set)


class SiteRecords:
    """The observations of one site: one per page read, in reading order."""

    def __init__(self, target: Target, source_type: str) -> None:
        self.target = target
        self.source_type = source_type
        self.records: list[Observation] = []
        self.by_url: dict[str, Observation] = {}
        self.texts: dict[str, str] = {}

    def page(self, fetched: Fetched) -> Observation:
        url = fetched.url
        if url not in self.by_url:
            record = Observation(
                source_type=self.source_type,
                source_key=url,
                source_url=url,
                retrieved_at=when(fetched.result),
                content_sha256=fetched.result.content_sha256,
                fetch=(
                    with_note(fetch_info(fetched.result), RENDERED_NOTE)
                    if fetched.rendered
                    else fetch_info(fetched.result)
                ),
                entity_type="organisation",
                identity=IdentityHints(name=self.target.name, known_key=self.target.key),
                entity_key=self.target.key,
            )
            self.by_url[url] = record
            self.records.append(record)
            self.texts[url] = fetched.page.text if fetched.page else ""
        return self.by_url[url]

    def su_page(self, su: SuText) -> Fetched:
        """The SU profile's text as a page for the model: its record has
        source type `su_profile` and the profile's URL, so what the model
        reads there is attributed to the SU, not the site."""
        fetched = Fetched(
            SU_PROFILE,
            FetchResult(
                url=su.url,
                final_url=su.url,
                outcome="fetched",
                status=200,
                fetched_at=su.retrieved_at.isoformat(),
                content_sha256=su.content_sha256,
            ),
            Page(url=su.url, text=su.text),
        )
        if su.url not in self.by_url:
            record = Observation(
                source_type=SU_PROFILE,
                source_key=su.url,
                source_url=su.url,
                retrieved_at=su.retrieved_at,
                content_sha256=su.content_sha256,
                fetch=FetchInfo(http_status=200, robots_verdict="allowed"),
                entity_type="organisation",
                identity=IdentityHints(name=self.target.name, known_key=self.target.key),
                entity_key=self.target.key,
            )
            self.by_url[su.url] = record
            self.records.append(record)
            self.texts[su.url] = su.text
        return fetched

    def add(self, url: str, obs: FieldObs) -> None:
        record = self.by_url[url]
        if any(existing.field == obs.field for existing in record.fields):
            return  # one claim per field per page: the server keeps only one
        record.fields.append(obs)


def count_field(stats: Stats, obs: FieldObs) -> None:
    if obs.value is None:
        stats.fields_missing += 1
        return
    inferred = obs.status == "inferred" or (
        obs.method == "llm" and obs.quote_check not in ("exact", "normalised")
    )
    if inferred:
        stats.fields_inferred += 1
    else:
        stats.fields_found += 1
    stats.by_field[obs.field] += 1


__all__ = [
    "EVIDENCE",
    "SU_EVIDENCE",
    "SU_PROFILE",
    "Fetched",
    "PartnerMention",
    "SiteRecords",
    "Stats",
    "SuText",
    "Target",
    "TargetResult",
    "ai_reading",
    "count_field",
    "fetch_info",
    "host_of",
    "names_past_year",
    "when",
    "with_note",
]
