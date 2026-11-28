"""The ingestion API's payloads, as pydantic models — the pipeline's half of
the argument validators in webapp/convex/ingest/*.ts and convex/runs.ts.

Python names are snake_case; on the wire they are camelCase
(``model_dump(by_alias=True)``). `to_wire` is the one way a model becomes a
request body: it drops every ``None`` — the pipeline never sends null for a
field it did not observe (AGENTS.md; Bundestracker lost 633 records to one).
Models forbid unknown fields, so a typo fails here rather than as a 400.

Routes (all ``POST /api/pipeline/<path>``, Bearer ``PIPELINE_API_KEY``):

=====================  ==============================  ===========================
path                   body                            Convex function
=====================  ==============================  ===========================
claims                 `ClaimsBatch`                   ingest/claims:ingest
sources                `SourcesBatch`                  ingest/sources:upsert
orgInternal            `OrgInternalBatch`              ingest/orgInternal:patch
relationships          `RelationshipsBatch`            ingest/relationships:upsert
eventOrganisers        `EventOrganisersBatch`          ingest/relationships:setEventOrganisers
brokerInferences       `BrokerInferences`              ingest/broker:ingest
files                  `FileUpload`                    (http action) → ingest/files
inbound/pending        `InboundPendingRequest`         ingest/inbound:pending
inbound/file           `InboundFileRequest`            (http action) → ingest/inbound:fileOf
inbound/mark           `InboundMarkBatch`              ingest/inbound:mark
inbound/summary        `InboundSummaryRequest`         ingest/inbound:summaryPage
crosswalk              `CrosswalkRequest`              ingest/orgInternal:crosswalk
worklist               ``{paginationOpts}``            ingest/orgInternal:worklistPage
suppressions           ``{}``                          ingest/suppressions:list
coverage               `CoverageRequest`               coverage:page
coverage/events        `EventsCoverageRequest`         coverage:eventsPage
termDates              `TermDatesBatch`                ingest/termDates:upsert
collegeFinances        `CollegeFinancesBatch`          ingest/collegeFinances:upsert
derive                 ``{}``                          derive:daily
purge                  `PurgeRequest`                  ingest/purge:purge (dev only)
events/scan            `EventsScanRequest`             ingest/cleanup:eventsPage
events/remove          `RemoveEventsRequest`           ingest/cleanup:removeEvents
runs/start, finish     see pipeline/load.py            runs:start / runs:finish
=====================  ==============================  ===========================

Never sent: `confidence` (computed on the server), relationship keys
(minted on the server), `status` of a resolved field.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from camsocs_pipeline.models.vocab import (
    CLAIM_METHODS,
    CLAIM_STATUSES,
    ENTITY_TYPES,
    EVENT_ORGANISER_ROLES,
    EVIDENCE_KINDS,
    INBOUND_EXTRACTION_STATUSES,
    MISSING_REASONS,
    NEED_OFFER_ITEMS,
    QUOTE_CHECKS,
    RELATIONSHIP_TYPES,
    RELATIONSHIP_VISIBILITIES,
    ROBOTS_VERDICTS,
    SOURCE_TYPES,
    TERMS,
    Vocab,
)

EntityTypeStr = Vocab(ENTITY_TYPES)
ClaimMethodStr = Vocab(CLAIM_METHODS)
ClaimStatusStr = Vocab(CLAIM_STATUSES)
EvidenceKindStr = Vocab(EVIDENCE_KINDS)
MissingReasonStr = Vocab(MISSING_REASONS)
QuoteCheckStr = Vocab(QUOTE_CHECKS)
SourceTypeStr = Vocab(SOURCE_TYPES)
RobotsVerdictStr = Vocab(ROBOTS_VERDICTS)
RelationshipTypeStr = Vocab(RELATIONSHIP_TYPES)
RelationshipVisibilityStr = Vocab(RELATIONSHIP_VISIBILITIES)
OrganiserRoleStr = Vocab(EVENT_ORGANISER_ROLES)
NeedOfferItemStr = Vocab(NEED_OFFER_ITEMS)
ExtractionStr = Vocab(INBOUND_EXTRACTION_STATUSES)
#: What `inbound/mark` accepts: a stored status, or `retry` (one failed
#: attempt; not a status: the mail stays `pending`, ENG-284).
MarkOutcomeStr = Vocab((*INBOUND_EXTRACTION_STATUSES, "retry"))
TermStr = Vocab(TERMS)


class WireModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, extra="forbid", frozen=False
    )

    def to_wire(self) -> dict[str, Any]:
        """The JSON body: camelCase, every None omitted."""
        return self.model_dump(by_alias=True, exclude_none=True, mode="json")


# --- claims ---------------------------------------------------------------------------


class ClaimInput(WireModel):
    """One observed value of one field (convex/ingest/claims.ts
    `claimInputValidator`). Build with `claims.build_claim`."""

    entity_type: EntityTypeStr
    entity_key: str
    field: str
    #: Omitted for a negative claim. Never None on the wire (to_wire drops it).
    value: Any = None
    value_raw: str | None = None
    status: ClaimStatusStr | None = None
    missing_reason: MissingReasonStr | None = None
    evidence: EvidenceKindStr
    method: ClaimMethodStr
    extractor: str
    prompt_version: str | None = None
    evidence_quote: str | None = None
    quote_check: QuoteCheckStr | None = None
    #: `keys.source_key(source_url)` — the `sources` row of the fetched page.
    source_key: str
    source_url: str
    source_type: SourceTypeStr
    #: Epoch milliseconds.
    retrieved_at: int
    content_sha256: str | None = None


class ClaimsBatch(WireModel):
    run_key: str | None = None
    claims: list[ClaimInput]


class Rejection(WireModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    index: int
    entity_type: str
    entity_key: str
    field: str
    reason: str


class EntityCounts(WireModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    created: int = 0
    updated: int = 0
    unchanged: int = 0


class ClaimsResult(WireModel):
    """What `claims` answers: claim-log counts, entity counts, and every
    claim refused with its reason (the rest of the batch still landed)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    entities: EntityCounts = Field(default_factory=EntityCounts)
    rejected: list[Rejection] = Field(default_factory=list)


# --- sources, orgInternal --------------------------------------------------------------


class SourceInput(WireModel):
    #: Must be `keys.source_key(url)`.
    key: str
    url: str
    source_type: SourceTypeStr
    org_key: str | None = None
    http_status: int | None = None
    access_note: str | None = None
    content_sha256: str | None = None
    last_fetched_at: int
    yielded: list[str] | None = None
    robots_verdict: RobotsVerdictStr
    robots_checked_at: int


class SourcesBatch(WireModel):
    sources: list[SourceInput]


class PlaywazeIds(WireModel):
    community_id: str | None = None
    league_ids: list[str] | None = None
    team_ids: list[str] | None = None


class SeniorTreasurer(WireModel):
    name: str | None = None
    department: str | None = None


class EmailHealth(WireModel):
    mx_ok: bool
    last_bounce_at: int | None = None
    checked_at: int


class WebsiteHealth(WireModel):
    last_status: int
    checked_at: int
    platform: str | None = None


class OrgInternalPatch(WireModel):
    """Patch by org key; absent fields untouched; list fields merge server-side."""

    org_key: str
    su_org_id: str | None = None
    su_slug: str | None = None
    proctors_name: str | None = None
    sport_slug: str | None = None
    camdram_slug: str | None = None
    camdram_id: int | None = None
    talks_list_ids: list[str] | None = None
    ics_urls: list[str] | None = None
    luma_calendar_ids: list[str] | None = None
    google_calendar_ids: list[str] | None = None
    playwaze: PlaywazeIds | None = None
    cucbc_club: str | None = None
    sympa_list: str | None = None
    ticketing_urls: list[str] | None = None
    instagram_handle: str | None = None
    instagram_business: bool | None = None
    instagram_user_id: str | None = None
    website_domain: str | None = None
    senior_treasurer: SeniorTreasurer | None = None
    legal_form: str | None = None
    email_health: EmailHealth | None = None
    website_health: WebsiteHealth | None = None


class OrgInternalBatch(WireModel):
    patches: list[OrgInternalPatch]


# --- relationships, event organisers ------------------------------------------------------


class RelationshipEvidence(WireModel):
    source_url: str
    event_key: str | None = None
    note: str | None = None
    seen_at: int


class RelationshipInput(WireModel):
    """The key is minted on the server (`keys.relationship_key` predicts it)."""

    from_key: str
    to_key: str
    type: RelationshipTypeStr
    evidence: RelationshipEvidence
    method: ClaimMethodStr
    evidence_kind: EvidenceKindStr
    quote_check: QuoteCheckStr | None = None
    visibility: RelationshipVisibilityStr | None = None


class RelationshipsBatch(WireModel):
    relationships: list[RelationshipInput]


class EventOrganiser(WireModel):
    org_key: str
    role: OrganiserRoleStr


class EventOrganiserSet(WireModel):
    """The event's organiser set. ``replace`` (the default) makes it the whole
    set; ``merge`` only adds — sent when the source names organisers this run
    could not resolve, so a partial or empty index never removes known ones."""

    event_key: str
    organisers: list[EventOrganiser]
    mode: Literal["replace", "merge"] = "replace"


class EventOrganisersBatch(WireModel):
    events: list[EventOrganiserSet]


class SupersededEvent(WireModel):
    """An event key retired to another source's event (ENG-47,
    convex/ingest/superseded.ts): this load folded the reading behind `key`
    into the event `by` (`events.duplicates`), so `key` is never posted again
    and would otherwise keep showing beside it until its date passed."""

    key: str
    by: str


class SupersededEventsBatch(WireModel):
    events: list[SupersededEvent]


# --- broker -------------------------------------------------------------------------------


class InferredItem(WireModel):
    item: NeedOfferItemStr
    evidence_quote: str | None = None
    source_url: str
    method: Literal["parser", "llm"]


class BrokerProfileInput(WireModel):
    """Inferred needs/offers replace the previous inferred ones of that kind;
    confirmed entries are never touched."""

    org_key: str
    needs: list[InferredItem] | None = None
    offers: list[InferredItem] | None = None


class PersonLink(WireModel):
    platform: str
    url: str


class PersonInput(WireModel):
    """A named committee member *as published*. Private: broker tables only."""

    #: `keys.person_key(org_key, name)`.
    key: str
    org_key: str
    name: str
    role: str
    academic_year: str | None = None
    start_date: str | None = None
    #: Default: the next 30 June after `seen_at`.
    stale_after: str | None = None
    source_url: str
    seen_at: int
    public_links: list[PersonLink] | None = None
    method: Literal["parser", "llm"]


class BrokerInferences(WireModel):
    profiles: list[BrokerProfileInput] | None = None
    people: list[PersonInput] | None = None


# --- files, inbox, term dates, maintenance ---------------------------------------------------


class FileUpload(WireModel):
    #: Base64 of at most 2 MB of PNG / JPEG / WebP / GIF / AVIF / PDF bytes.
    data: str
    content_type: Literal[
        "image/png", "image/jpeg", "image/webp", "image/gif", "image/avif", "application/pdf"
    ]


class FileResult(WireModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    storage_id: str
    sha256: str
    inserted: int = 0
    unchanged: int = 0


class InboundPendingRequest(WireModel):
    limit: int | None = None


class InboundAttachment(WireModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    storage_id: str
    filename: str
    content_type: str


class PendingMail(WireModel):
    """A forwarded list mail awaiting extraction. Personal data: never logged."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    message_id: str
    received_at: int
    from_: str = Field(alias="from")
    list_id: str | None = None
    list_name: str | None = None
    subject: str
    text: str
    html_storage_id: str | None = None
    attachments: list[InboundAttachment] = Field(default_factory=list)
    org_key: str | None = None
    #: A trusted receiver verified the From domain (DKIM / DMARC; the server's
    #: `senderAuthenticated`). Only then may the mail speak for an organisation.
    sender_verified: bool = False
    #: `Auto-Submitted` / `Precedence` keywords (lower-cased, parameters cut;
    #: the server's `robotHeader`): robot mail can be skipped without reading
    #: the body. None on mail stored before ENG-284 or without the header.
    auto_submitted: str | None = None
    precedence: str | None = None
    #: Failed attempts so far (`InboundMark` with `retry`); None = none.
    attempts: int | None = None


class CrosswalkRequest(WireModel):
    cursor: str | None = None
    limit: int | None = None


class CrosswalkRow(WireModel):
    """One organisation and the identifiers it is known by (read-only)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    org_key: str
    name: str | None = None
    aliases: list[str] = Field(default_factory=list)
    short_name: str | None = None
    org_type: str | None = None
    level: str | None = None
    college_keys: list[str] = Field(default_factory=list)
    is_counterpart: bool = False
    su_org_id: str | None = None
    su_slug: str | None = None
    proctors_name: str | None = None
    sport_slug: str | None = None
    camdram_slug: str | None = None
    camdram_id: int | None = None
    cucbc_club: str | None = None
    instagram_handle: str | None = None
    website_domain: str | None = None


class InboundMark(WireModel):
    """One mail's outcome. `retry` records a failed attempt (transport: the
    LLM or Convex did not answer); the note is then the exception's class
    name only (the server keeps the leading identifier, ≤ 200 characters).
    The third retry makes the mail `failed`."""

    message_id: str
    extraction: MarkOutcomeStr
    extracted_event_keys: list[str] | None = None
    org_key: str | None = None
    note: str | None = None


class InboundMarkBatch(WireModel):
    items: list[InboundMark]


class InboundSummaryRequest(WireModel):
    #: Convex's pagination cursor; omitted for the first page.
    cursor: str | None = None


class InboundCountPair(WireModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    yes: int = 0
    no: int = 0


class InboundNoteCount(WireModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    category: str
    count: int


class InboundDayCounts(WireModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    #: A UTC date, ``YYYY-MM-DD``.
    day: str
    received: int = 0
    pending: int = 0
    done: int = 0
    failed: int = 0
    skipped: int = 0


class InboundSummaryPage(WireModel):
    """One page of the inbox queue's counts (`inbound/summary`). Counts only:
    no subject, sender, body, list name or message id is ever in it."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    rows: int
    by_extraction: dict[str, int]
    by_note: list[InboundNoteCount] = Field(default_factory=list)
    sender_verified: InboundCountPair = Field(default_factory=InboundCountPair)
    has_list_id: InboundCountPair = Field(default_factory=InboundCountPair)
    has_org_key: InboundCountPair = Field(default_factory=InboundCountPair)
    robot_header: InboundCountPair = Field(default_factory=InboundCountPair)
    retrying: int = 0
    cooling_down: int = 0
    oldest_pending_received_at: int | None = None
    #: The oldest pending mail with no failed attempt (absent from a server
    #: before the field: the monitor then judges `oldest_pending_received_at`).
    oldest_fresh_pending_received_at: int | None = None
    days: list[InboundDayCounts] = Field(default_factory=list)
    is_done: bool = True
    continue_cursor: str | None = None


class InboundFileRequest(WireModel):
    message_id: str
    storage_id: str


class InboundFile(WireModel):
    """One attachment of a forwarded mail (base64). Personal data: never logged."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    data: str
    content_type: str
    filename: str


class MailingListInfo(WireModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    platform: str | None = None
    address: str | None = None
    signup_url: str | None = None


class WorklistOrg(WireModel):
    """One organisation as `worklist` pages it (ingest/orgInternal.ts
    `worklistPage`): what the mailing-list sign-up worklist ranks on."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    key: str
    slug: str
    name: str
    short_name: str | None = None
    aliases: list[str] = Field(default_factory=list)
    status: str
    org_type: str | None = None
    level: str | None = None
    mailing_list: MailingListInfo | None = None
    sympa_list: str | None = None
    feeds: list[str] = Field(default_factory=list)
    upcoming_event_sources: list[str] = Field(default_factory=list)


class WorklistPage(WireModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    page: list[WorklistOrg]
    is_done: bool
    continue_cursor: str


class TermDate(WireModel):
    academic_year: str
    term: TermStr
    full_term_start: str
    full_term_end: str
    source_url: str


class TermDatesBatch(WireModel):
    terms: list[TermDate]


class CollegeFinanceCitation(WireModel):
    """The accounts page behind an override (`college_finance_overrides.json`)."""

    url: str
    page: str
    reason: str


class CollegeFinanceSource(WireModel):
    extract_url: str
    #: The extract's ``Last-Modified``, epoch ms; omitted when not sent.
    extract_modified: int | None = None
    register_url: str
    override_citation: CollegeFinanceCitation | None = None


class CollegeFinance(WireModel):
    """One college's financial period from the Charity Commission register
    (convex/ingest/collegeFinances.ts; source-research §22). A figure the
    return did not state is omitted, never sent as null."""

    charity_number: str
    college_key: str
    period_end: str
    endowment_gbp: int | None = None
    net_assets_gbp: int | None = None
    income_gbp: int | None = None
    status: Literal["register", "override", "needs_review"]
    checks: list[str] = Field(default_factory=list)
    source: CollegeFinanceSource
    retrieved_at: int


class CollegeFinancesBatch(WireModel):
    finances: list[CollegeFinance]


class PurgeRequest(WireModel):
    confirm: Literal["PURGE-DEV"] = "PURGE-DEV"


class EventsScanRequest(WireModel):
    cursor: str | None = None
    limit: int | None = None


class ScannedEvent(WireModel):
    """One stored event as `camsocs clean-events` judges it (read-only)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    key: str
    title: str
    description: str | None = None
    venue_text: str | None = None
    starts_at: int
    source: str
    source_url: str
    visibility: str
    hosting: str | None = None
    organiser_keys: list[str] = Field(default_factory=list)
    sweep_group: str | None = None
    last_seen_at: int


class EventsScanPage(WireModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    page: list[ScannedEvent]
    is_done: bool
    continue_cursor: str


class RemoveEventsRequest(WireModel):
    keys: list[str]
    confirm: Literal["REMOVE-EVENTS"] = "REMOVE-EVENTS"


# --- suppressions, coverage ------------------------------------------------------------


class SuppressedField(WireModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    org_key: str
    field: str


class SuppressionList(WireModel):
    """What accepted removals and objections took off the site (read-only;
    webapp/convex/lib/suppressions.ts). Contacts are sha256 hashes of the
    trimmed, lower-cased address — never the address."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    organisations: list[str] = Field(default_factory=list)
    fields: list[SuppressedField] = Field(default_factory=list)
    contact_hashes: list[str] = Field(default_factory=list)
    people: list[str] = Field(default_factory=list)
    events: list[str] = Field(default_factory=list)
    #: sha256 of each normalised name (`suppressions.name_hash`).
    name_hashes: list[str] = Field(default_factory=list)
    #: More rows than the server returns in one read: the list is incomplete.
    truncated: bool = False


class CoverageRequest(WireModel):
    cursor: str | None = None
    limit: int | None = None


class CoverageCounts(WireModel):
    """One page's coverage counts (webapp/lib/broker/coverage.ts `CoverageCounts`)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    total: int = 0
    hidden: int = 0
    counterparts: int = 0
    by_level: dict[str, int] = Field(default_factory=dict)
    by_status: dict[str, int] = Field(default_factory=dict)
    by_level_status: dict[str, dict[str, int]] = Field(default_factory=dict)
    by_org_type: dict[str, int] = Field(default_factory=dict)
    headline: dict[str, int] = Field(default_factory=dict)
    held: dict[str, int] = Field(default_factory=dict)
    missing: dict[str, int] = Field(default_factory=dict)


class CoveragePage(WireModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    counts: CoverageCounts
    rows: int
    is_done: bool
    continue_cursor: str


class EventsCoverageRequest(WireModel):
    from_: int = Field(alias="from")
    cursor: str | None = None
    limit: int | None = None


class EventsCoveragePage(WireModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")
    by_source: dict[str, int] = Field(default_factory=dict)
    by_visibility: dict[str, int] = Field(default_factory=dict)
    cancelled: int = 0
    rows: int
    is_done: bool
    continue_cursor: str


__all__ = [
    "BrokerInferences",
    "BrokerProfileInput",
    "ClaimInput",
    "ClaimsBatch",
    "ClaimsResult",
    "CollegeFinance",
    "CollegeFinanceCitation",
    "CollegeFinanceSource",
    "CollegeFinancesBatch",
    "CoverageCounts",
    "CoveragePage",
    "CoverageRequest",
    "CrosswalkRequest",
    "CrosswalkRow",
    "EventOrganiser",
    "EventOrganiserSet",
    "EventOrganisersBatch",
    "EventsCoveragePage",
    "EventsCoverageRequest",
    "EventsScanPage",
    "EventsScanRequest",
    "FileResult",
    "FileUpload",
    "InboundCountPair",
    "InboundDayCounts",
    "InboundFile",
    "InboundFileRequest",
    "InboundMark",
    "InboundMarkBatch",
    "InboundNoteCount",
    "InboundPendingRequest",
    "InboundSummaryPage",
    "InboundSummaryRequest",
    "InferredItem",
    "MailingListInfo",
    "OrgInternalBatch",
    "OrgInternalPatch",
    "PendingMail",
    "PersonInput",
    "PurgeRequest",
    "Rejection",
    "RelationshipEvidence",
    "RelationshipInput",
    "RelationshipsBatch",
    "RemoveEventsRequest",
    "ScannedEvent",
    "SourceInput",
    "SourcesBatch",
    "SupersededEvent",
    "SupersededEventsBatch",
    "SuppressedField",
    "SuppressionList",
    "TermDate",
    "TermDatesBatch",
    "WireModel",
    "WorklistOrg",
    "WorklistPage",
]
