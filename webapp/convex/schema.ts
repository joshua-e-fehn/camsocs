import { defineSchema, defineTable } from "convex/server"
import { type Infer, type Validator, v } from "convex/values"
import {
  ACTIVITY_TYPES,
  AUDIENCES,
  BLUE_STATUSES,
  CATEGORIES,
  CLAIM_METHODS,
  COLLEGE_BODIES,
  CONSENT_BASES,
  EMAIL_TYPES,
  ENTITY_TYPES,
  EVENT_HOSTING,
  EVENT_ORGANISER_ROLES,
  EVENT_SOURCES,
  EVENT_STATUSES,
  EVENT_TYPES,
  EVENT_VISIBILITIES,
  EVIDENCE_KINDS,
  FIELD_STATUSES,
  GENDER_CATEGORIES,
  HARVEST_RUN_STATUSES,
  HARVEST_STAGE_STATUSES,
  INBOUND_EXTRACTION_STATUSES,
  INTERACTION_CHANNELS,
  INTRODUCTION_STATUSES,
  ITEM_LOCATION_KINDS,
  ITEM_LOCATION_METHODS,
  ITEM_LOCATION_PRECISIONS,
  LISTING_REQUEST_KINDS,
  LISTING_REQUEST_STATUSES,
  MISSING_REASONS,
  NEED_OFFER_ITEMS,
  NEED_OFFER_STATUSES,
  ORG_LEVELS,
  ORG_STATUSES,
  ORG_TYPES,
  PECR_SUBSCRIBER_TYPES,
  QUOTE_CHECKS,
  RELATIONSHIP_TYPES,
  RELATIONSHIP_VISIBILITIES,
  REVIEW_STATUSES,
  ROBOTS_VERDICTS,
  SOURCE_TYPES,
  SUPPRESSION_SCOPES,
  TALK_KINDS,
  TALK_LISTINGS,
  TALK_RUN_STATUSES,
  TALK_SCHOOLS,
  TALK_SOURCE_TYPES,
  TERM_SCOPES,
  TERMS,
} from "../lib/vocab"
import { EVENT_STREAMS } from "./lib/derived"
import {
  chatChannelValidator,
  imageValidator,
  mailingListValidator,
  membershipValidator,
  priceValidator,
  registrationsValidator,
  roleEmailValidator,
  socialValidator,
  speakerValidator,
  sportValidator,
  trialsValidator,
} from "./lib/fields"
import { literalUnion } from "./lib/validators"

/**
 * The application schema — docs/data-model.md is the contract; change it
 * there first. Better Auth's tables live in its own component
 * (convex/betterAuth/schema.ts), not here.
 *
 * Rules every table follows (data-model §0; Bundestracker, salo-ba):
 *
 *  1. **Minted string keys, never `v.id`, for identity** (`org-<slug>`,
 *     `evt-<sha1>`, … — lib/keys.ts, mirrored by pipeline keys.py). A re-run
 *     finds the same row and a URL survives a table rebuild. `v.id` appears
 *     only for `_storage` files.
 *  2. **The pipeline is the source of truth.** Pipeline-owned tables are
 *     written only by `internal*` mutations behind `/api/pipeline/*`
 *     (convex/http.ts). Manual and owner corrections are `fieldClaims` rows
 *     with `method: "manual" | "owner_submitted"`, never direct edits.
 *  3. **Provenance per field.** `fieldClaims` is the append-only log of
 *     observations; each entity carries the *resolved* plain values plus
 *     `meta[field]` (`FieldMeta`), both computed on the server
 *     (convex/lib/resolve.ts). Confidence is computed by rule and never
 *     accepted from the caller.
 *  4. **Unknown is not empty.** A field with no value has
 *     `meta[field].status = "missing"` and a `missingReason`. Plain fields are
 *     `v.optional`; arrays are always present (empty, not missing). The
 *     pipeline never sends `null` for an unobserved field — it omits it.
 *  5. **Privacy boundary.** Public queries return only the public projection
 *     (convex/lib/projections.ts). The internal tables (`fieldClaims`,
 *     `sources`, `orgInternal`, `harvestRuns`, `inboundEmails`,
 *     `listingRequests`, `listingRequestSubmits`, `storedFiles`,
 *     `suppressions`, `coverageSnapshots`, `talkRuns`) and the broker tables (`people`,
 *     `orgBrokerProfiles`, `coverageConfirmations`, `interactions`, `introductions`) are never
 *     returned by a public query; broker functions call `requireBrokerUser`.
 *     `cam_only` events need a verified @cam.ac.uk session; `members_only`
 *     are never shown.
 *  6. **Times.** Instants are epoch ms (UTC); dates are ISO `YYYY-MM-DD`;
 *     display is Europe/London.
 *  7. **Vocabularies** are the `as const` tuples in lib/vocab.ts, via
 *     `literalUnion`; the pipeline mirrors them and a test asserts parity.
 *  8. **`createdAt` / `updatedAt` are stamped by the mutation**, never posted.
 */

// --- shared shapes ------------------------------------------------------------------------

/** Provenance of one resolved field (data-model §1). */
export const fieldConflictValidator = v.object({
  value: v.any(),
  sourceUrl: v.string(),
  sourceType: literalUnion(SOURCE_TYPES),
  retrievedAt: v.number(),
  method: literalUnion(CLAIM_METHODS),
})

export const fieldMetaValidator = v.object({
  status: literalUnion(FIELD_STATUSES),
  evidence: v.optional(literalUnion(EVIDENCE_KINDS)),
  missingReason: v.optional(literalUnion(MISSING_REASONS)),
  /** 0..1, computed by rule (data-model §1.1). */
  confidence: v.optional(v.number()),
  sourceUrl: v.optional(v.string()),
  sourceType: v.optional(literalUnion(SOURCE_TYPES)),
  retrievedAt: v.optional(v.number()),
  method: v.optional(literalUnion(CLAIM_METHODS)),
  /** Independent sources (distinct hosts) that agree with the value. */
  claimCount: v.optional(v.number()),
  /** When `status` is `conflicting`: the readings that disagree with `value`. */
  conflicts: v.optional(v.array(fieldConflictValidator)),
  /** When `status` is `conflicting`: the displayed value's own status. */
  winnerStatus: v.optional(literalUnion(FIELD_STATUSES)),
})
export type FieldMetaDoc = Infer<typeof fieldMetaValidator>

export const metaValidator = v.record(v.string(), fieldMetaValidator)

/** One stage's result inside a run — what `pipeline/report.py` posts. */
export const harvestStageResult = v.object({
  name: v.string(),
  status: literalUnion(HARVEST_STAGE_STATUSES),
  inserted: v.number(),
  updated: v.number(),
  unchanged: v.number(),
  /** Items the stage saw but did not write — robots-disallowed, quarantined,
   * unchanged-on-fetch. Counted so a stage's report adds up. */
  skipped: v.number(),
  error: v.union(v.null(), v.string()),
  notes: v.array(v.string()),
  /** Named counts a stage reports beyond the four above, e.g. the resolve
   * stage's quarantine (`quarantineHeld`, `quarantineDropped`,
   * `quarantineReview`), read by the broker overview. Omitted when none. */
  metrics: v.optional(v.record(v.string(), v.number())),
  /** Wall-clock time the stage took, in milliseconds. Optional (widen-only,
   * deploy.md §5): rows and posts from before it was recorded omit it, and
   * readers treat it as "not recorded". */
  durationMs: v.optional(v.number()),
})
export type HarvestStageResult = Infer<typeof harvestStageResult>

/**
 * One row per pipeline run that reached Convex (`--dry-run` never writes).
 * `status` is derived server-side from `stages` in `runs.finish`, never posted.
 */
export const harvestRunFields = {
  /** Minted by the pipeline per invocation, e.g. `20261007T215500Z-3f9a1c`. */
  runKey: v.string(),
  /** The CLI command, e.g. `sync`. */
  command: v.string(),
  /** Stage names in the order requested. */
  requestedStages: v.array(v.string()),
  /** `camsocs_pipeline.__version__` of the code that ran. */
  pipelineVersion: v.string(),
  /** The stage group that ran (`events`, `full`, `talks`), when the run was a
   * `sync --group`. Optional (widen-only, deploy.md §5): absent on older rows
   * and ad-hoc runs; readers then fall back to parsing `command`. */
  group: v.optional(v.string()),
  /** The code revision that ran (a git commit sha, or `CAMSOCS_REVISION`).
   * Optional (widen-only): absent means "not recorded". */
  revision: v.optional(v.string()),
  status: literalUnion(HARVEST_RUN_STATUSES),
  startedAt: v.number(),
  /** null until `runs.finish`. */
  finishedAt: v.union(v.null(), v.number()),
  stages: v.array(harvestStageResult),
  warnings: v.array(v.string()),
  /** A run-level failure (e.g. the health check failed mid-run). */
  error: v.union(v.null(), v.string()),
  createdAt: v.number(),
  updatedAt: v.number(),
}

const stamps = { createdAt: v.number(), updatedAt: v.number() }

// --- pipeline-owned public tables (data-model §2) ----------------------------------------

/** Resolved values — written only by convex/ingest/claims.ts and convex/derive.ts. */
export const organisationFields = {
  key: v.string(),
  /** Derived: the key without `org-`. Unique. */
  slug: v.string(),
  name: v.string(),
  aliases: v.array(v.string()),
  shortName: v.optional(v.string()),
  orgType: v.optional(literalUnion(ORG_TYPES)),
  level: v.optional(literalUnion(ORG_LEVELS)),
  collegeKeys: v.array(v.string()),
  collegeBody: v.optional(literalUnion(COLLEGE_BODIES)),
  parentKey: v.optional(v.string()),
  isCounterpart: v.boolean(),
  /** Marked defunct by a source (e.g. a college's inactive list) or manually. */
  defunct: v.optional(v.boolean()),
  /**
   * Hidden from the public site by the broker (a "remove" or "object" listing
   * request). Not a claim: set only by `broker.orgs.setHidden`, never by the
   * pipeline, and kept through every re-resolution. A hidden organisation has
   * no `orgCards` row, so no public query lists, links or names it.
   */
  hidden: v.optional(v.boolean()),
  /** Derived (data-model §6). */
  status: literalUnion(ORG_STATUSES),
  /** Derived: max of the claimed value and the latest past event. */
  lastActiveAt: v.optional(v.number()),
  registrations: registrationsValidator,
  categories: v.array(literalUnion(CATEGORIES)),
  activityTypes: v.array(literalUnion(ACTIVITY_TYPES)),
  audiences: v.array(literalUnion(AUDIENCES)),
  languages: v.array(v.string()),
  tags: v.array(v.string()),
  suCategory: v.optional(v.string()),
  department: v.optional(v.string()),
  logo: v.optional(imageValidator),
  shortDescription: v.optional(v.string()),
  description: v.optional(v.string()),
  howToJoin: v.optional(v.string()),
  joinUrl: v.optional(v.string()),
  membership: v.optional(membershipValidator),
  beginnerFriendly: v.optional(v.boolean()),
  trials: v.optional(trialsValidator),
  timeCommitment: v.optional(v.string()),
  termcardUrl: v.optional(v.string()),
  accessibilityNote: v.optional(v.string()),
  sport: v.optional(sportValidator),
  website: v.optional(v.string()),
  email: v.optional(v.string()),
  /** Derived from `email` (convex/lib/derived.ts classifyEmail). */
  emailType: v.optional(literalUnion(EMAIL_TYPES)),
  roleEmails: v.array(roleEmailValidator),
  contactFormUrl: v.optional(v.string()),
  mailingList: v.optional(mailingListValidator),
  socials: v.array(socialValidator),
  chatChannels: v.array(chatChannelValidator),
  /** Derived: name, aliases, short name, short description, tags, categories. */
  searchText: v.string(),
  meta: metaValidator,
  /** Derived: tracked fields whose status is `missing` — the outreach list. */
  missingFields: v.array(v.string()),
  ...stamps,
}

/**
 * The directory card of an organisation: a small, public-safe copy of the
 * fields the list and its filters need, maintained by convex/derive.ts
 * whenever the organisation changes. `orgs.list` / `orgs.facets` scan this
 * (a few hundred bytes per row) instead of the full rows (descriptions and
 * per-field meta run to ~10 KB each). Holds nothing that is not public.
 */
export const orgCardFields = {
  key: v.string(),
  slug: v.string(),
  name: v.string(),
  /** Lowercased name, for ordering. */
  nameSort: v.string(),
  shortName: v.optional(v.string()),
  shortDescription: v.optional(v.string()),
  orgType: v.optional(literalUnion(ORG_TYPES)),
  level: v.optional(literalUnion(ORG_LEVELS)),
  status: literalUnion(ORG_STATUSES),
  isCounterpart: v.boolean(),
  collegeKeys: v.array(v.string()),
  categories: v.array(literalUnion(CATEGORIES)),
  activityTypes: v.array(literalUnion(ACTIVITY_TYPES)),
  audiences: v.array(literalUnion(AUDIENCES)),
  beginnerFriendly: v.optional(v.boolean()),
  sport: v.optional(
    v.object({
      sport: v.optional(v.string()),
      blueStatus: v.optional(literalUnion(BLUE_STATUSES)),
      genderCategories: v.array(literalUnion(GENDER_CATEGORIES)),
    }),
  ),
  logoStorageId: v.optional(v.id("_storage")),
  searchText: v.string(),
  updatedAt: v.number(),
}

export const teamFields = {
  key: v.string(),
  orgKey: v.string(),
  name: v.string(),
  rank: v.optional(v.number()),
  gender: v.optional(literalUnion(GENDER_CATEGORIES)),
  league: v.optional(v.string()),
  memberCollegeKeys: v.array(v.string()),
  meta: metaValidator,
  ...stamps,
}

export const sessionFields = {
  key: v.string(),
  orgKey: v.string(),
  title: v.string(),
  dayOfWeek: v.optional(v.number()),
  startTime: v.optional(v.string()),
  endTime: v.optional(v.string()),
  venueKey: v.optional(v.string()),
  venueText: v.optional(v.string()),
  termScope: v.optional(literalUnion(TERM_SCOPES)),
  note: v.optional(v.string()),
  meta: metaValidator,
  ...stamps,
}

export const eventFields = {
  key: v.string(),
  title: v.string(),
  description: v.optional(v.string()),
  startsAt: v.number(),
  endsAt: v.optional(v.number()),
  /** Derived: `endsAt` of a multi-day event (lib/calendar.ts `spanEndOf`),
   * else absent — indexed, so a run that began before a view still shows. */
  spanEndsAt: v.optional(v.number()),
  allDay: v.boolean(),
  /** Derived from `termDates`, e.g. "MT26 Wk 3". */
  termWeekLabel: v.optional(v.string()),
  venueKey: v.optional(v.string()),
  venueText: v.optional(v.string()),
  /** Set by `eventOrganisers` (the join table is authoritative). */
  organiserKeys: v.array(v.string()),
  coHostKeys: v.array(v.string()),
  sponsorKeys: v.array(v.string()),
  speakers: v.array(speakerValidator),
  price: v.optional(priceValidator),
  bookingUrl: v.optional(v.string()),
  signupRequired: v.optional(v.boolean()),
  visibility: literalUnion(EVENT_VISIBILITIES),
  eventType: literalUnion(EVENT_TYPES),
  image: v.optional(imageValidator),
  cancelled: v.boolean(),
  status: literalUnion(EVENT_STATUSES),
  source: literalUnion(EVENT_SOURCES),
  externalId: v.string(),
  sourceUrl: v.string(),
  /** Whether its organisations host it or only take part (decision D6).
   * Optional: rows written before D6 have none and host (the projection and
   * lib/materialise.ts default it). */
  hosting: v.optional(literalUnion(EVENT_HOSTING)),
  /** The external event's own page, for a `takes_part` event. */
  externalUrl: v.optional(v.string()),
  /** Derived: the latest retrieval of any of its claims. */
  lastSeenAt: v.number(),
  /** Derived: the listing it was read from (lib/derived.ts `sweepGroupOf`);
   * a future event far behind its listing's newest sighting is withdrawn. */
  sweepGroup: v.optional(v.string()),
  /** The event that took this one over (ENG-47, convex/ingest/superseded.ts):
   * the reading behind this key now folds into a higher-ranked source's event
   * (pipeline events/duplicates.py) and is never posted under it again. A
   * superseded event is in no public list, and its page answers with the
   * survivor's; the key's own identity claims, posted again, clear it. */
  supersededBy: v.optional(v.string()),
  /** When `supersededBy` was last set. */
  supersededAt: v.optional(v.number()),
  /** Derived: `university` for the University's own listing, else `society`
   * (lib/derived.ts `eventStreamOf`, ENG-31), indexed so `events.list` reads
   * each stream on its own. Optional while rows written before it are
   * backfilled (derive.ts `recomputeEvents`); `events.list` classifies an
   * unset row in memory. */
  stream: v.optional(literalUnion(EVENT_STREAMS)),
  /** Derived: the recurring series it is an edition of (lib/eventSeries.ts
   * `eventSeriesOf`, ENG-282), e.g. "The Cambridge Greek Play 2026" → the
   * Greek Play's; absent for a one-off. Indexed for `/events/series/<slug>`. */
  seriesKey: v.optional(v.string()),
  /** Derived: the lower of `title` and `startsAt` confidence. */
  confidence: v.number(),
  meta: metaValidator,
  ...stamps,
}

/**
 * An event's list card (ENG-280): every field of `events` but `meta` and
 * `description`, which are three quarters of an event's bytes and which no
 * list reads, plus the two answers a list needs from them, computed when the
 * event is written. `events.list`, `events.feed`, `events.restrictedCount`
 * and the map read the window from these cards (lib/eventWindow.ts
 * `matchingEvents`) once `projectionBackfills` says every event has one.
 * Kept by lib/entityStore.ts `writeEventCard` on every write to `events`.
 */
const { meta: _cardMeta, description: _cardDescription, ...eventCardBase } = eventFields
export const eventCardFields = {
  ...eventCardBase,
  /** The talks boundary's verdict over the full event (G1,
   * lib/talks-boundary.ts `isTalksDerivedEvent`, which reads `description`
   * and every field's provenance). */
  talksDerived: v.boolean(),
  /** `meta.startsAt`'s status, method and source type, as a list item
   * carries them (lib/projections.ts `eventListItem`). */
  startsAtMeta: v.optional(
    v.object({
      status: literalUnion(FIELD_STATUSES),
      method: v.optional(literalUnion(CLAIM_METHODS)),
      sourceType: v.optional(literalUnion(SOURCE_TYPES)),
    }),
  ),
}

export const venueFields = {
  key: v.string(),
  name: v.string(),
  aliases: v.array(v.string()),
  address: v.optional(v.string()),
  collegeKey: v.optional(v.string()),
  lat: v.optional(v.number()),
  lng: v.optional(v.number()),
  /** A Google place id from Places Text Search (`google_places` claims,
   * docs/locations-and-map.md §1a): kept indefinitely, used only for links. */
  googlePlaceId: v.optional(v.string()),
  meta: metaValidator,
  ...stamps,
}

/** One sighting of an edge, as the pipeline posts it. */
export const relationshipEvidenceValidator = v.object({
  sourceUrl: v.string(),
  eventKey: v.optional(v.string()),
  note: v.optional(v.string()),
  seenAt: v.number(),
})

/** A stored sighting: plus the rule-based confidence of that one sighting
 * (data-model §1.1), from which the edge's confidence is computed. */
export const storedRelationshipEvidenceValidator = v.object({
  sourceUrl: v.string(),
  eventKey: v.optional(v.string()),
  note: v.optional(v.string()),
  seenAt: v.number(),
  confidence: v.optional(v.number()),
})

export const relationshipFields = {
  /** `rel-<sha1(from:type:to)>`, minted by the server. */
  key: v.string(),
  fromKey: v.string(),
  toKey: v.string(),
  type: literalUnion(RELATIONSHIP_TYPES),
  /** Newest first, at most 50. */
  evidence: v.array(storedRelationshipEvidenceValidator),
  firstSeenAt: v.number(),
  lastSeenAt: v.number(),
  confidence: v.number(),
  /** Default `internal`; only `sponsors` / `co_hosted` with primary evidence go public. */
  visibility: literalUnion(RELATIONSHIP_VISIBILITIES),
  ...stamps,
}

/** How a college's register figures stand (convex/ingest/collegeFinances.ts). */
export const COLLEGE_FINANCE_STATUSES = ["register", "override", "needs_review"] as const

/**
 * One college's financial period from the Charity Commission register's Part B
 * annual-return extract (source-research §22), upserted by (charityNumber,
 * periodEnd). A figure the return did not state is absent, never null.
 * `needs_review` rows failed a check (`checks`) and stay out of the figures.
 */
export const collegeFinanceFields = {
  charityNumber: v.string(),
  /** The college's organisation key, `org-<slug>`. */
  collegeKey: v.string(),
  /** `YYYY-MM-DD`, the financial year's last day. */
  periodEnd: v.string(),
  /** Non-current investments at market value (the wealth page's endowment). */
  endowmentGbp: v.optional(v.number()),
  netAssetsGbp: v.optional(v.number()),
  incomeGbp: v.optional(v.number()),
  status: literalUnion(COLLEGE_FINANCE_STATUSES),
  /** The checks the register's row failed: `year_change:+31.2%`, `lines_swapped`… */
  checks: v.array(v.string()),
  source: v.object({
    extractUrl: v.string(),
    /** The extract's `Last-Modified`, epoch ms. */
    extractModified: v.optional(v.number()),
    /** The charity's page on the register. */
    registerUrl: v.string(),
    /** The accounts page behind an override. */
    overrideCitation: v.optional(
      v.object({ url: v.string(), page: v.string(), reason: v.string() }),
    ),
  }),
  /** When the pipeline last read the extract (epoch ms). */
  retrievedAt: v.number(),
  ...stamps,
}

export const termDateFields = {
  academicYear: v.string(),
  term: literalUnion(TERMS),
  fullTermStart: v.string(),
  fullTermEnd: v.string(),
  /** The official page the dates were taken from. */
  sourceUrl: v.string(),
  ...stamps,
}

// --- talks pillar (talks-redesign-spec §4, decision D7) ----------------------------------
//
// Not claims: one talk listing is one provenance unit (`sourceUrl`,
// `retrievedAt`), written whole by convex/ingest/talks.ts.

/** A University department or institution that lists talks (the pipeline's
 * `talks/departments.json` registry). Never deleted: keys and slugs are
 * stable and never reused. */
export const departmentFields = {
  /** `dept-<slug>`. */
  key: v.string(),
  slug: v.string(),
  name: v.string(),
  shortName: v.string(),
  school: literalUnion(TALK_SCHOOLS),
  website: v.string(),
  aliases: v.array(v.string()),
  ...stamps,
}

/** One talk, kept light (about 1 KB): the abstract lives in `talkDetails`. */
export const talkFields = {
  /** `talk-` + sha1(`sourceType:externalId`)[:20] (pipeline talks/model.py). */
  key: v.string(),
  sourceType: literalUnion(TALK_SOURCE_TYPES),
  /** The sweep scope: `talks_cam` or `<departmentKey>#<sourceIndex>`. */
  source: v.string(),
  externalId: v.string(),
  /** The talk's public page. */
  url: v.string(),
  /** Where it was read (API page or feed). */
  sourceUrl: v.string(),
  retrievedAt: v.number(),
  title: v.string(),
  speakers: v.array(speakerValidator),
  series: v.optional(v.string()),
  /** First entry = primary; empty for an unmapped talks.cam series. */
  departmentKeys: v.array(v.string()),
  /** Derived: `departmentKeys[0]`, or null ("Other series"). */
  primaryDepartmentKey: v.union(v.string(), v.null()),
  /** Derived: the primary department's School. */
  school: v.union(literalUnion(TALK_SCHOOLS), v.null()),
  startsAt: v.number(),
  endsAt: v.union(v.number(), v.null()),
  allDay: v.boolean(),
  venue: v.union(v.string(), v.null()),
  online: v.boolean(),
  kind: literalUnion(TALK_KINDS),
  cancelled: v.boolean(),
  listing: literalUnion(TALK_LISTINGS),
  firstSeenAt: v.number(),
  lastSeenAt: v.number(),
  lastRunId: v.string(),
  /** Stamped when what the talk says changed (not on a re-sighting). */
  updatedAt: v.number(),
  /** Derived, lower case: title, speakers and affiliations, series, venue and
   * department short names. */
  searchText: v.string(),
}

/**
 * The resolved place of one event or talk (docs/locations-and-map.md §1b).
 * Not a claims entity: the pipeline's `locate` stage writes each row whole
 * over `locations/batch` (convex/ingest/locations.ts), keyed by (kind,
 * itemKey). Rows whose item is gone, or that started over 60 days ago, are
 * pruned daily (`locations-prune-daily`).
 */
export const itemLocationFields = {
  kind: literalUnion(ITEM_LOCATION_KINDS),
  /** `evt-…` or the talk key. */
  itemKey: v.string(),
  /** Copied from the item, for coverage windows and pruning. */
  startsAt: v.number(),
  precision: literalUnion(ITEM_LOCATION_PRECISIONS),
  /** `ven-…`; present unless `precision` is online, unknown or film. */
  venueKey: v.optional(v.string()),
  /** ≤ 120, e.g. "Seminar Room 1"; never a person's name. */
  room: v.optional(v.string()),
  /** ≤ 120, for `area`: e.g. "Central Cambridge (exact place sent to attendees)". */
  areaLabel: v.optional(v.string()),
  /** ≤ 200, internal: why a row is unknown (shown on the dashboard only). */
  note: v.optional(v.string()),
  method: literalUnion(ITEM_LOCATION_METHODS),
  model: v.optional(v.string()),
  promptVersion: v.optional(v.string()),
  /** The pipeline's hash of what it read; it re-resolves when this changes. */
  inputHash: v.string(),
  resolvedAt: v.number(),
}

export const talkDetailFields = {
  talkKey: v.string(),
  /** Plain text, at most 4000 characters. */
  abstract: v.optional(v.string()),
  specialMessage: v.optional(v.string()),
}

/** One talks harvest, as the pipeline summarises it (`talks/runs`). */
export const talkRunFields = {
  runId: v.string(),
  status: literalUnion(TALK_RUN_STATUSES),
  startedAt: v.number(),
  finishedAt: v.number(),
  sourcesOk: v.number(),
  sourcesFailed: v.number(),
  talksReceived: v.number(),
  inserted: v.number(),
  updated: v.number(),
  unchanged: v.number(),
  missing: v.number(),
  /** At most 50, each at most 500 characters (aggregates, never page text). */
  errors: v.array(v.string()),
  ...stamps,
}

/** Upcoming talks of one department (or of no department). */
export const talkDepartmentCountValidator = v.object({
  upcomingCount: v.number(),
  nextStartsAt: v.union(v.number(), v.null()),
})

/** The one precomputed counts row the talks index and the home page read, so
 * no public query scans the talks (convex/ingest/talks.ts `refreshStats`). */
export const talkStatsFields = {
  scope: v.literal("talks"),
  /** Listed, not cancelled, starting in the London week of `computedAt`. */
  thisWeek: v.number(),
  /** Listed, not cancelled, starting in the 28 days after `computedAt`. */
  next28Days: v.number(),
  /** Per department key, over the same 28 days; departments with none are absent. */
  byDepartment: v.record(v.string(), talkDepartmentCountValidator),
  /** Talks with no department. */
  otherSeries: talkDepartmentCountValidator,
  /** Rows in `departments`. */
  departmentsTotal: v.number(),
  startedAt: v.number(),
  computedAt: v.number(),
}

// --- pipeline-owned internal tables (data-model §3) --------------------------------------

export const fieldClaimFields = {
  entityType: literalUnion(ENTITY_TYPES),
  entityKey: v.string(),
  field: v.string(),
  /** Absent for a negative claim (`missing` / `not_applicable`). Never null. */
  value: v.optional(v.any()),
  valueRaw: v.optional(v.string()),
  sourceKey: v.string(),
  sourceUrl: v.string(),
  sourceType: literalUnion(SOURCE_TYPES),
  retrievedAt: v.number(),
  /** Bumped (at most daily) when the same observation is posted again. */
  lastSeenAt: v.number(),
  contentSha256: v.optional(v.string()),
  method: literalUnion(CLAIM_METHODS),
  /** Rule id or model id. */
  extractor: v.string(),
  promptVersion: v.optional(v.string()),
  evidenceQuote: v.optional(v.string()),
  quoteCheck: v.optional(literalUnion(QUOTE_CHECKS)),
  /** Normalised on the server (resolve.ts storedStatus). */
  status: literalUnion(FIELD_STATUSES),
  missingReason: v.optional(literalUnion(MISSING_REASONS)),
  evidence: literalUnion(EVIDENCE_KINDS),
  /** Computed by rule on the server. */
  confidence: v.number(),
  reviewStatus: literalUnion(REVIEW_STATUSES),
  runKey: v.optional(v.string()),
  /** lib/keys.ts claimFingerprint — idempotency. */
  fingerprint: v.string(),
  /** The suppression that set this claim aside (`reviewStatus: rejected`).
   * Its value, original and quote are then cleared — only the minimal record
   * stays — and lifting the suppression deletes it, so the next harvest
   * records the reading afresh (lib/suppressionEffects.ts). */
  setAsideBy: v.optional(v.string()),
  createdAt: v.number(),
}

export const sourceFields = {
  /** `src-<sha1(url)>`. */
  key: v.string(),
  url: v.string(),
  host: v.string(),
  sourceType: literalUnion(SOURCE_TYPES),
  orgKey: v.optional(v.string()),
  httpStatus: v.optional(v.number()),
  accessNote: v.optional(v.string()),
  contentSha256: v.optional(v.string()),
  lastFetchedAt: v.number(),
  /** What the fetch yielded, e.g. claim fields or event keys. */
  yielded: v.array(v.string()),
  robotsVerdict: literalUnion(ROBOTS_VERDICTS),
  robotsCheckedAt: v.number(),
  ...stamps,
}

export const orgInternalFields = {
  orgKey: v.string(),
  suOrgId: v.optional(v.string()),
  suSlug: v.optional(v.string()),
  proctorsName: v.optional(v.string()),
  sportSlug: v.optional(v.string()),
  camdramSlug: v.optional(v.string()),
  camdramId: v.optional(v.number()),
  talksListIds: v.array(v.string()),
  icsUrls: v.array(v.string()),
  lumaCalendarIds: v.array(v.string()),
  googleCalendarIds: v.array(v.string()),
  playwaze: v.optional(
    v.object({
      communityId: v.optional(v.string()),
      leagueIds: v.array(v.string()),
      teamIds: v.array(v.string()),
    }),
  ),
  cucbcClub: v.optional(v.string()),
  sympaList: v.optional(v.string()),
  ticketingUrls: v.array(v.string()),
  instagramHandle: v.optional(v.string()),
  instagramBusiness: v.optional(v.boolean()),
  instagramUserId: v.optional(v.string()),
  websiteDomain: v.optional(v.string()),
  seniorTreasurer: v.optional(
    v.object({ name: v.optional(v.string()), department: v.optional(v.string()) }),
  ),
  legalForm: v.optional(v.string()),
  emailHealth: v.optional(
    v.object({ mxOk: v.boolean(), lastBounceAt: v.optional(v.number()), checkedAt: v.number() }),
  ),
  websiteHealth: v.optional(
    v.object({ lastStatus: v.number(), checkedAt: v.number(), platform: v.optional(v.string()) }),
  ),
  ...stamps,
}

export const inboundAttachmentValidator = v.object({
  storageId: v.id("_storage"),
  filename: v.string(),
  contentType: v.string(),
})

export const inboundEmailFields = {
  messageId: v.string(),
  receivedAt: v.number(),
  from: v.string(),
  listId: v.optional(v.string()),
  listName: v.optional(v.string()),
  subject: v.string(),
  text: v.string(),
  htmlStorageId: v.optional(v.id("_storage")),
  attachments: v.array(inboundAttachmentValidator),
  /** Resolved organiser, when the pipeline identified one. */
  orgKey: v.optional(v.string()),
  /** A trusted receiver verified the sender's domain (DKIM / DMARC, read from
   * `ARC-Authentication-Results` / `Authentication-Results`; lib/inbound-email.ts
   * `senderAuthenticated`). Unverified mail is never attributed. */
  senderVerified: v.optional(v.boolean()),
  /** `Auto-Submitted` / `Precedence` keywords (lib/inbound-email.ts
   * `robotHeader`), so the pipeline can skip list-robot mail without reading
   * its body. Absent on mail stored before ENG-284 and when the header is. */
  autoSubmitted: v.optional(v.string()),
  precedence: v.optional(v.string()),
  extraction: literalUnion(INBOUND_EXTRACTION_STATUSES),
  extractedEventKeys: v.array(v.string()),
  extractionNote: v.optional(v.string()),
  /** Extraction attempts that failed in transport (`inbound/mark` outcome
   * `retry`, ENG-284). The third makes the mail `failed`. Absent = none. */
  attempts: v.optional(v.number()),
  /** When the last such attempt was recorded: `inbound/pending` passes over a
   * mail retried in the last six hours, so it cannot block the queue. */
  lastAttemptAt: v.optional(v.number()),
  /** When the retention job removed the body (`text`, the stored HTML and the
   * attachments) of this processed mail (retention.md R4); the row itself
   * goes later. */
  bodyDeletedAt: v.optional(v.number()),
  /** When the retention job reduced a mail its events cite (`inbound:<id>`)
   * to a stub: message id, list, receipt time, organisation and event keys
   * stay; sender, subject and text are gone (R4). */
  purgedAt: v.optional(v.number()),
  ...stamps,
}

/** What accepting a listing request did (broker.listingRequests). */
export const listingRequestOutcomeValidator = v.object({
  /** Fields written as `owner_submitted` claims (an accepted correction). */
  appliedFields: v.optional(v.array(v.string())),
  /** Suppressions created (an accepted removal or objection). */
  suppressionKeys: v.optional(v.array(v.string())),
  /** The website the scraper now reads for this listing (ENG-158). */
  eventsWebsite: v.optional(v.string()),
  acceptedAt: v.number(),
})

/** Where a request's notification went (convex/notifications.ts, ENG-104):
 * each configured channel's last outcome. No message text, no address. */
export const requestNotificationValidator = v.object({
  channel: v.union(v.literal("slack"), v.literal("email"), v.literal("whatsapp")),
  ok: v.boolean(),
  error: v.optional(v.string()),
  at: v.number(),
  /** Tries so far (a failed channel is retried up to three times). */
  attempts: v.optional(v.number()),
})

/**
 * What the request agent found when it read the site a request points to
 * (ENG-158): by code and the website reader, on the VPS. Public facts of a
 * public page only (titles, dates, venues).
 */
export const requestSiteCheckValidator = v.object({
  state: v.union(v.literal("ok"), v.literal("failed")),
  at: v.number(),
  /** Tries so far (a failed check is tried again, three times at most). */
  attempts: v.number(),
  /** A failed check's reason (`robots`, `unreachable`, an error class). */
  error: v.optional(v.string()),
  /** The site is shown to be this listing's own, and by what. */
  ownSite: v.optional(v.boolean()),
  tiedBy: v.optional(v.string()),
  /** Pages the events reader read, and the upcoming events it found. */
  pages: v.optional(v.number()),
  eventCount: v.optional(v.number()),
  events: v.optional(
    v.array(v.object({ title: v.string(), startsAt: v.number(), venue: v.optional(v.string()) })),
  ),
  notes: v.optional(v.array(v.string())),
})

/**
 * The events page a request points to (ENG-158): the link as the request
 * gives it, and the site's home page, which the code derives from it (never
 * the model). Confirmed, the home page becomes a `websiteSources` row, which
 * the scraper reads daily.
 */
export const requestEventsSourceValidator = v.object({
  url: v.string(),
  website: v.string(),
  check: v.optional(requestSiteCheckValidator),
})

/**
 * The work a confirmed plan started on the VPS (ENG-158, pipeline
 * `request_jobs.py`): read the listing's site for events and load them.
 * `queued` until the job runner takes it, `done` with what the read found.
 */
export const requestJobValidator = v.object({
  state: v.union(v.literal("queued"), v.literal("running"), v.literal("done"), v.literal("failed")),
  website: v.string(),
  queuedAt: v.number(),
  startedAt: v.optional(v.number()),
  finishedAt: v.optional(v.number()),
  attempts: v.number(),
  /** A failed run's reason: a stage name or an error class, never a log line. */
  error: v.optional(v.string()),
  /** The listing's upcoming public events after the load (all its sources). */
  eventCount: v.optional(v.number()),
  events: v.optional(v.array(v.object({ title: v.string(), startsAt: v.number() }))),
  /** Upcoming events the run staged from the site itself, before the load's
   * filters (redaction, notices, events another source already has). */
  readCount: v.optional(v.number()),
})

/**
 * A society website the broker confirmed (ENG-158): an accepted request's
 * website, which no register may state. The scraper reads these next to the
 * register-stated ones (`POST /api/pipeline/requests/websites`): enrichment
 * weekly, the events pages daily. One row per listing; a later confirmation
 * replaces it.
 */
export const websiteSourceFields = {
  orgKey: v.string(),
  url: v.string(),
  /** The page on that site where the society lists its events, as the
   * request gave it: read every day whether or not the home page links it. */
  eventsUrl: v.optional(v.string()),
  /** The request that confirmed it. */
  requestKey: v.optional(v.string()),
  createdAt: v.number(),
}

/**
 * The request agent's draft of what to apply (ENG-126, convex/lib/requestDraft.ts):
 * written by the agent on the VPS through `/api/pipeline/requests/draft`,
 * read by the accept dialogs, which it pre-fills. Values are the dialog's
 * editor text, already checked; the broker confirms. Cleared by "Redraft"
 * and by the retention job with the request's contents.
 */
export const requestDraftValidator = v.object({
  state: v.union(v.literal("ready"), v.literal("failed")),
  at: v.number(),
  /** Tries so far (a failed draft is tried again, three times at most). */
  attempts: v.number(),
  model: v.optional(v.string()),
  promptVersion: v.optional(v.string()),
  /** A failed try's error class, never its text. */
  error: v.optional(v.string()),
  summary: v.optional(v.string()),
  concerns: v.optional(v.array(v.string())),
  checks: v.optional(
    v.object({
      domain: v.string(),
      cam: v.boolean(),
      listed: v.boolean(),
      siteDomain: v.boolean(),
    }),
  ),
  corrections: v.optional(
    v.array(
      v.object({
        field: v.string(),
        text: v.string(),
        current: v.optional(v.string()),
        reason: v.optional(v.string()),
      }),
    ),
  ),
  removal: v.optional(
    v.object({
      scope: literalUnion(SUPPRESSION_SCOPES),
      fields: v.optional(v.array(v.string())),
      address: v.optional(v.string()),
      name: v.optional(v.string()),
      eventKeys: v.optional(v.array(v.string())),
    }),
  ),
  dropped: v.optional(v.array(v.object({ field: v.string(), reason: v.string() }))),
  reply: v.optional(v.string()),
  /** The society's own events page, when the request points to one (ENG-158). */
  eventsSource: v.optional(requestEventsSourceValidator),
})

/** A broker's "Send test notification" (convex/notifications.ts): a synthetic
 * request the relay and the email sender deliver like a real one. */
export const notificationTestFields = {
  /** `nt-<hex>`. */
  key: v.string(),
  createdAt: v.number(),
  notifications: v.array(requestNotificationValidator),
}

/** A VPS process that calls in (its heartbeat): the notification relay
 * (`vps`, with the channels it serves) and the request agent
 * (`request-agent`, no channels). */
export const notifyRelayFields = {
  name: v.string(),
  channels: v.array(v.union(v.literal("slack"), v.literal("whatsapp"))),
  lastSeenAt: v.number(),
}

export const listingRequestFields = {
  key: v.string(),
  orgKey: v.optional(v.string()),
  kind: literalUnion(LISTING_REQUEST_KINDS),
  submitterEmail: v.string(),
  role: v.optional(v.string()),
  message: v.string(),
  /** Proposed corrections, field name → proposed value (text). */
  fields: v.optional(v.record(v.string(), v.string())),
  /** The event the request is about (`evt-…`), when sent from an event
   * page's "Report or correct this event" link (SEO audit 2026-11-02,
   * event-correction-link). */
  eventKey: v.optional(v.string()),
  status: literalUnion(LISTING_REQUEST_STATUSES),
  createdAt: v.number(),
  resolvedAt: v.optional(v.number()),
  outcome: v.optional(listingRequestOutcomeValidator),
  /** What an `answered` request was closed as before its sender was told
   * (`accepted`, `rejected` or `done`); retention keeps its period by it. */
  closedAs: v.optional(v.union(v.literal("accepted"), v.literal("rejected"), v.literal("done"))),
  /** The new-request notification's delivery, per channel (ENG-104). */
  notifications: v.optional(v.array(requestNotificationValidator)),
  /** The request agent's draft (ENG-126). */
  draft: v.optional(requestDraftValidator),
  /** The work a confirmed plan started on the VPS (ENG-158). */
  job: v.optional(requestJobValidator),
  /** When the retention job reduced an accepted correction its owner claims
   * cite (`request:<key>`) to a stub: key, kind, listing, role, outcome and
   * dates stay; the submitter's address, message and fields are gone (R8). */
  purgedAt: v.optional(v.number()),
}

/**
 * One suppression: something an accepted removal or objection took off the
 * site, which no later harvest may bring back (retention.md R8; kept
 * indefinitely). The pipeline reads the list (`POST /api/pipeline/suppressions`)
 * and filters before it loads; the ingestion mutations refuse what slips
 * through. Holds no personal data: a contact address is stored only as the
 * sha256 of its normalised form, a person only by their minted key.
 */
export const suppressionFields = {
  /** `sup-<sha1(scope:orgKey:field:valueHash:personKey)>`. */
  key: v.string(),
  scope: literalUnion(SUPPRESSION_SCOPES),
  /** The listing (scope organisation / field; the listing a contact or person
   * was found on). */
  orgKey: v.optional(v.string()),
  /** Scope field: an organisation field name (`ORGANISATION_FIELDS`). */
  field: v.optional(v.string()),
  /** Scope contact: sha256 of the trimmed, lower-cased address. */
  valueHash: v.optional(v.string()),
  /** Scope person: the broker `people` key (`per-<sha1>`). */
  personKey: v.optional(v.string()),
  /** Scope event: the event's key (`evt-<sha1>`). Scope name uses `valueHash`
   * (sha256 of the normalised name, lib/suppressions.ts `nameHash`). */
  eventKey: v.optional(v.string()),
  /** The request that asked for it, when one did. */
  requestKey: v.optional(v.string()),
  requestKind: v.optional(literalUnion(LISTING_REQUEST_KINDS)),
  /** Scope organisation: enforcing it took the listing out of outreach (the
   * broker profile's `suppressed`), so lifting it puts it back. */
  outreachSuppressed: v.optional(v.boolean()),
  createdAt: v.number(),
}

/** Files the pipeline uploaded (logos, event images), de-duplicated by content. */
export const storedFileFields = {
  sha256: v.string(),
  storageId: v.id("_storage"),
  contentType: v.string(),
  size: v.number(),
  createdAt: v.number(),
}

// --- broker tables (data-model §4) ------------------------------------------------------

export const personFields = {
  /** `per-<sha1(orgKey:nameSlug)>`. */
  key: v.string(),
  name: v.string(),
  orgKey: v.string(),
  role: v.string(),
  academicYear: v.string(),
  startDate: v.optional(v.string()),
  /** ISO date of the next handover; default the next 30 June. */
  staleAfter: v.string(),
  /** Derived daily: `staleAfter` has passed — needs reconfirming. */
  stale: v.boolean(),
  sourceUrl: v.string(),
  seenAt: v.number(),
  publicLinks: v.array(v.object({ platform: v.string(), url: v.string() })),
  consentBasis: literalUnion(CONSENT_BASES),
  /**
   * How the person's explicit consent was recorded, for `consentBasis:
   * consent`: the date and where the record is kept ("their email of 4 Nov
   * 2026, admin@ inbox"). Required before an officer of a sensitive society
   * (lib/broker/sensitive.ts) is held on consent, which R5 never deletes
   * (DPIA-lite §5, ENG-42). Set only in the dashboard.
   */
  consentRecord: v.optional(v.object({ recordedOn: v.string(), evidence: v.string() })),
  /** `parser` / `llm` rows are pipeline-owned; `manual` rows are never overwritten by it. */
  method: literalUnion(CLAIM_METHODS),
  notes: v.optional(v.string()),
  archived: v.boolean(),
  ...stamps,
}

/**
 * A person retention deleted at handover (R5): only the person key (a hash
 * of organisation and name) and the academic year they were listed for. The
 * pipeline does not add them again from a page that still lists last year's
 * committee — only a reading that states a later academic year does.
 */
export const expiredPersonFields = {
  key: v.string(),
  academicYear: v.string(),
  deletedAt: v.number(),
}

export const needOfferValidator = v.object({
  item: literalUnion(NEED_OFFER_ITEMS),
  status: literalUnion(NEED_OFFER_STATUSES),
  evidenceQuote: v.optional(v.string()),
  sourceUrl: v.optional(v.string()),
  method: v.optional(literalUnion(CLAIM_METHODS)),
  updatedAt: v.number(),
})

export const orgBrokerProfileFields = {
  orgKey: v.string(),
  needs: v.array(needOfferValidator),
  offers: v.array(needOfferValidator),
  optIns: v.object({
    openToSponsors: v.optional(v.boolean()),
    openToCollaborations: v.optional(v.boolean()),
    careersEvents: v.optional(v.boolean()),
  }),
  pecrSubscriberType: literalUnion(PECR_SUBSCRIBER_TYPES),
  suppressed: v.boolean(),
  ethicsFlags: v.array(v.string()),
  sponsorNotes: v.optional(v.string()),
  pastSponsorKeys: v.array(v.string()),
  notes: v.optional(v.string()),
  ...stamps,
}

/**
 * A recorded absence (`/dashboard/coverage`, lib/broker/society-coverage.ts):
 * the broker, or the society itself, confirmed that a society has no such
 * item (no Instagram, no website, no mailing list). It turns a gap into a
 * known "none" until `reviewAfter` (the next handover, 30 June), when it is
 * due to be checked again. A value found later wins over it. Broker-only.
 */
export const coverageConfirmationFields = {
  orgKey: v.string(),
  /** A confirmable item id (`CONFIRMABLE_ITEMS`). */
  item: v.string(),
  method: v.union(v.literal("manual"), v.literal("owner_submitted")),
  note: v.optional(v.string()),
  evidenceUrl: v.optional(v.string()),
  /** ISO date; after it the confirmation counts as stale. */
  reviewAfter: v.string(),
  ...stamps,
}

export const interactionFields = {
  key: v.string(),
  date: v.number(),
  orgKey: v.optional(v.string()),
  personKey: v.optional(v.string()),
  channel: literalUnion(INTERACTION_CHANNELS),
  summary: v.string(),
  nextStep: v.optional(v.string()),
  followUpOn: v.optional(v.string()),
  ...stamps,
}

const introductionParty = v.object({
  orgKey: v.optional(v.string()),
  personKey: v.optional(v.string()),
})

export const introductionFields = {
  key: v.string(),
  partyA: introductionParty,
  partyB: introductionParty,
  reason: v.string(),
  date: v.number(),
  status: literalUnion(INTRODUCTION_STATUSES),
  outcome: v.optional(v.string()),
  ...stamps,
}

/**
 * The directory coverage the broker overview shows, folded server-side over
 * every organisation a page at a time (convex/coverage.ts; lib/broker/coverage.ts
 * defines the counts). One row per `scope`; recomputed after each pipeline run
 * and daily.
 */
const counts = v.record(v.string(), v.number())
export const coverageCountsValidator = v.object({
  total: v.number(),
  hidden: v.number(),
  counterparts: v.number(),
  byLevel: counts,
  byStatus: counts,
  byLevelStatus: v.record(v.string(), counts),
  byOrgType: counts,
  headline: v.object({
    email: v.number(),
    website: v.number(),
    instagram: v.number(),
    description: v.number(),
  }),
  held: counts,
  missing: counts,
})
export const coverageStatsValidator = v.object({
  ...coverageCountsValidator.fields,
  share: v.object({
    email: v.number(),
    website: v.number(),
    instagram: v.number(),
    description: v.number(),
  }),
  missingTop: v.array(v.object({ field: v.string(), count: v.number() })),
})

export const coverageSnapshotFields = {
  scope: v.literal("directory"),
  stats: coverageStatsValidator,
  /** Organisation rows read (listed + counterparts). */
  rows: v.number(),
  startedAt: v.number(),
  computedAt: v.number(),
}

/** Clicks, impressions, CTR (0..1) and average position in Google Search. */
const searchRowFields = {
  clicks: v.number(),
  impressions: v.number(),
  ctr: v.number(),
  position: v.number(),
}

export const posthogTrafficValidator = v.object({
  windowDays: v.number(),
  visitors: v.number(),
  visitors7d: v.number(),
  pageviews: v.number(),
  pageviews7d: v.number(),
  sessions: v.number(),
  daily: v.array(v.object({ day: v.string(), visitors: v.number(), pageviews: v.number() })),
  referrers: v.array(v.object({ domain: v.string(), sessions: v.number(), visitors: v.number() })),
  pages: v.array(v.object({ path: v.string(), pageviews: v.number(), visitors: v.number() })),
  /** The server's `page_visit` count (lib/visit-count.ts); absent in
   * snapshots read before it existed. */
  serverVisits: v.optional(
    v.object({
      visits: v.number(),
      visits7d: v.number(),
      daily: v.array(v.object({ day: v.string(), visits: v.number() })),
      sources: v.array(v.object({ source: v.string(), visits: v.number(), visits7d: v.number() })),
      pages: v.array(v.object({ page: v.string(), visits: v.number(), visits7d: v.number() })),
    }),
  ),
})

export const searchConsoleTrafficValidator = v.object({
  ...searchRowFields,
  siteUrl: v.string(),
  startDate: v.string(),
  endDate: v.string(),
  daily: v.array(v.object({ day: v.string(), ...searchRowFields })),
  queries: v.array(v.object({ query: v.string(), ...searchRowFields })),
  pages: v.array(v.object({ path: v.string(), ...searchRowFields })),
})

export const trafficSourceStatuses = ["ok", "not_configured", "failed"] as const

/** One traffic source in the snapshot: its latest outcome, and the data of
 * its latest success (kept when a later read fails). */
function trafficSource<T extends Validator<unknown, "required", string>>(data: T) {
  return v.object({
    status: literalUnion(trafficSourceStatuses),
    /** The last read, successful or not. */
    checkedAt: v.number(),
    /** A short reason for the last failure (an HTTP status, an OAuth code). */
    error: v.optional(v.string()),
    /** When `data` was read. */
    fetchedAt: v.optional(v.number()),
    data: v.optional(data),
  })
}

/**
 * The website traffic the broker overview shows (convex/traffic.ts,
 * convex/lib/traffic.ts): aggregate numbers read from PostHog and Google
 * Search Console, one row per deployment, replaced hourly. Paths, referring
 * domains and Google's search queries, no visitor-level data.
 */
/** The daily indexing check (convex/indexing.ts, convex/lib/indexing.ts):
 * one row per URL our sitemaps list, with Google's last verdict on it. */
const urlKind = v.union(
  v.literal("page"),
  v.literal("hub"),
  v.literal("society"),
  v.literal("event"),
)
const indexState = v.union(
  v.literal("indexed"),
  v.literal("waiting"),
  v.literal("not_indexed"),
  v.literal("problem"),
)
export const indexCheckFields = {
  url: v.string(),
  kind: urlKind,
  /** When the check first found it in a sitemap. */
  listedSince: v.number(),
  checkedAt: v.optional(v.number()),
  state: v.optional(indexState),
  /** Google's coverage state, as it words it. */
  coverage: v.optional(v.string()),
  problem: v.optional(v.string()),
  lastCrawlAt: v.optional(v.number()),
  /** Our own read of a key page (`ownProblem`); absent when it was fine. */
  ownProblem: v.optional(v.string()),
  ownCheckedAt: v.optional(v.number()),
}
const stateCounts = v.object({
  indexed: v.number(),
  waiting: v.number(),
  not_indexed: v.number(),
  problem: v.number(),
  unchecked: v.number(),
})
export const indexingSummaryFields = {
  scope: v.literal("site"),
  runAt: v.number(),
  inspected: v.number(),
  counts: v.object({
    page: stateCounts,
    hub: stateCounts,
    society: stateCounts,
    event: stateCounts,
  }),
  problems: v.array(v.object({ url: v.string(), kind: urlKind, problem: v.string() })),
  lagging: v.array(
    v.object({
      url: v.string(),
      kind: urlKind,
      listedSince: v.number(),
      state: v.union(indexState, v.literal("unchecked")),
    }),
  ),
  sitemaps: v.array(
    v.object({
      path: v.string(),
      issue: v.optional(v.string()),
      lastDownloaded: v.optional(v.number()),
    }),
  ),
  alerts: v.array(v.string()),
}

export const trafficSnapshotFields = {
  scope: v.literal("site"),
  posthog: trafficSource(posthogTrafficValidator),
  searchConsole: trafficSource(searchConsoleTrafficValidator),
  computedAt: v.number(),
}

/**
 * One accepted listing request, stamped for the form's rate limits
 * (convex/listingRequests.ts): which budget it used and the listing it was
 * about. No address and no text, so the counts never read a request's
 * contents; pruned after a day.
 */
export const listingRequestSubmitFields = {
  /** `removal` for remove / object, `other` for claim / correct / add. */
  budget: v.union(v.literal("removal"), v.literal("other")),
  /** The listing concerned; absent for an `add`. */
  orgKey: v.optional(v.string()),
  submittedAt: v.number(),
}

/** One `@cam.ac.uk` sign-in link sent (convex/authEmail.ts) — a throttle, not a
 * log: the address is stored only as a sha256, and rows are pruned after a day. */
export const signInLinkSendFields = {
  emailHash: v.string(),
  /** sha256 of the caller's IP, for the per-client limit (convex/authEmail.ts). */
  clientHash: v.optional(v.string()),
  sentAt: v.number(),
}

/**
 * One college in a member's formal tracker (/formals/tracker, ENG-272;
 * convex/formals.ts). Private to the account: never read by a public query,
 * and no third party's name is stored (unlike the Cambridge Tracker's hosts).
 * `attended` holds exactly when `visits` ≥ 1.
 */
export const formalEntryFields = {
  /** The Better Auth user id, from the session only. */
  userId: v.string(),
  /** A college's organisation key (lib/data/colleges.json `key`). */
  collegeKey: v.string(),
  attended: v.boolean(),
  /** Formals had there, 0–200. */
  visits: v.number(),
  /** `YYYY-MM-DD` of the (first) formal there, or null. */
  visitedOn: v.union(v.string(), v.null()),
  /** The member's own notes, at most 2,000 characters. */
  notes: v.string(),
  updatedAt: v.number(),
}

/**
 * A member's tracker profile: the leaderboard opt-in and the counts the
 * leaderboard sorts by, refreshed on every tracker write (convex/formals.ts).
 * `displayName` is chosen by the member and checked not to be an address,
 * URL or CRSid (convex/lib/formals.ts).
 */
export const formalProfileFields = {
  userId: v.string(),
  displayName: v.union(v.string(), v.null()),
  onLeaderboard: v.boolean(),
  homeCollegeKey: v.union(v.string(), v.null()),
  /** Colleges ticked. */
  colleges: v.number(),
  /** Formals across the ticked colleges. */
  visits: v.number(),
  /** When `colleges` last changed: the leaderboard's tie-break (earlier first). */
  reachedAt: v.number(),
  updatedAt: v.number(),
}

/**
 * A verified member's subscription to email alerts when a society lists a
 * formal at `collegeKey` (ENG-354; convex/formalAlerts.ts). Private to the
 * account; erased on opt-out or tracker erasure.
 */
export const formalAlertFields = {
  userId: v.string(),
  collegeKey: v.string(),
  createdAt: v.number(),
}

/**
 * Deduplication log for sent formal alerts (convex/formalAlerts.ts): keeps a
 * member from receiving two emails for the same society formal. Pruned after
 * 90 days (R15).
 */
export const formalAlertDeliveryFields = {
  userId: v.string(),
  collegeKey: v.string(),
  eventKey: v.string(),
  sentAt: v.number(),
}

/**
 * Verified @cam.ac.uk guest-spot and formal-swap listings (ENG-356,
 * convex/formalSwaps.ts). Zero payment handling on CAMsocs; face-value only;
 * visible only to signed-in verified @cam.ac.uk members; purged 30 days after
 * `formalDate` (P14, R17).
 */
export const formalListingFields = {
  authorUserId: v.string(),
  authorDisplayName: v.string(),
  kind: v.union(v.literal("hosting"), v.literal("seeking")),
  collegeKey: v.string(),
  offerCollegeKey: v.optional(v.string()),
  /** `YYYY-MM-DD` of the formal. */
  formalDate: v.string(),
  /** Seats offered or requested, 1–4. */
  seats: v.number(),
  /** Optional face-value price in GBP (0–120). */
  faceValueGbp: v.optional(v.number()),
  note: v.string(),
  status: v.union(v.literal("open"), v.literal("filled"), v.literal("closed")),
  hidden: v.boolean(),
  reportCount: v.number(),
  createdAt: v.number(),
  updatedAt: v.number(),
}

export const formalListingRequestFields = {
  listingId: v.id("formalListings"),
  requesterUserId: v.string(),
  requesterDisplayName: v.string(),
  seatsRequested: v.number(),
  message: v.string(),
  status: v.union(
    v.literal("pending"),
    v.literal("accepted"),
    v.literal("declined"),
    v.literal("withdrawn"),
  ),
  createdAt: v.number(),
  updatedAt: v.number(),
}

export const formalListingReportFields = {
  listingId: v.id("formalListings"),
  reporterUserId: v.string(),
  reason: v.string(),
  createdAt: v.number(),
}
export default defineSchema({
  // public, pipeline-owned
  organisations: defineTable(organisationFields)
    .index("by_key", ["key"])
    .index("by_slug", ["slug"])
    .index("by_level_status", ["level", "status"])
    .index("by_orgType", ["orgType"])
    .index("by_isCounterpart", ["isCounterpart"])
    // Retention (convex/retention.ts): is a stored file still someone's logo?
    .index("by_logoStorageId", ["logo.storageId"])
    .searchIndex("search_text", {
      searchField: "searchText",
      filterFields: ["level", "status", "orgType"],
    }),
  orgCards: defineTable(orgCardFields)
    .index("by_key", ["key"])
    .index("by_isCounterpart_nameSort", ["isCounterpart", "nameSort"])
    .index("by_orgType", ["orgType"])
    // `orgs.related` (ENG-279): the profile's card by slug, not the
    // organisation with its per-field meta.
    .index("by_slug", ["slug"])
    .searchIndex("search_text", {
      searchField: "searchText",
      filterFields: ["isCounterpart", "level", "status", "orgType"],
    }),
  /** Each listing's most related listings (`relatedCards`), precomputed by
   * convex/related.ts so a profile view reads one row and a few cards, not
   * the whole directory (ENG-279). Derived and public: keys only. */
  relatedOrgs: defineTable({
    orgKey: v.string(),
    relatedKeys: v.array(v.string()),
    updatedAt: v.number(),
  }).index("by_orgKey", ["orgKey"]),
  teams: defineTable(teamFields).index("by_key", ["key"]).index("by_orgKey", ["orgKey"]),
  sessions: defineTable(sessionFields).index("by_key", ["key"]).index("by_orgKey", ["orgKey"]),
  events: defineTable(eventFields)
    .index("by_key", ["key"])
    .index("by_startsAt", ["startsAt"])
    .index("by_visibility_startsAt", ["visibility", "startsAt"])
    .index("by_visibility_spanEndsAt", ["visibility", "spanEndsAt"])
    // events.list (ENG-31): one index range per stream, so neither stream's
    // rows count against the other's `.take`.
    .index("by_stream_visibility_startsAt", ["stream", "visibility", "startsAt"])
    .index("by_stream_visibility_spanEndsAt", ["stream", "visibility", "spanEndsAt"])
    .index("by_sweepGroup_lastSeenAt", ["sweepGroup", "lastSeenAt"])
    // Retention (convex/retention.ts): is a stored file still an event's image?
    .index("by_imageStorageId", ["image.storageId"])
    .index("by_seriesKey_startsAt", ["seriesKey", "startsAt"]),
  /** Recurring event series (ENG-282), derived by the daily walk
   * (derive.ts `recomputeEvents`) from public editions. A row outlives its
   * editions (events go a year after they end, retention R3), so the series
   * URL keeps answering between one year's edition and the next. It holds
   * only the series' name and organiser, never an edition's details. */
  eventSeries: defineTable({
    key: v.string(),
    /** The URL slug, minted once and never changed (`/events/series/<slug>`). */
    slug: v.string(),
    name: v.string(),
    /** The first organiser of its editions; absent for a curated series. */
    orgKey: v.optional(v.string()),
    /** The latest start of a public edition seen. */
    lastStartsAt: v.number(),
    updatedAt: v.number(),
  })
    .index("by_key", ["key"])
    .index("by_slug", ["slug"]),
  eventCards: defineTable(eventCardFields)
    .index("by_key", ["key"])
    .index("by_stream_visibility_startsAt", ["stream", "visibility", "startsAt"])
    .index("by_stream_visibility_spanEndsAt", ["stream", "visibility", "spanEndsAt"]),
  /** Which derived projections a complete walk has filled (one row each,
   * e.g. `eventCards`): reads switch to a projection only once its row
   * exists, so a page never shows fewer rows while it is backfilled. */
  projectionBackfills: defineTable({
    name: v.string(),
    completedAt: v.number(),
  }).index("by_name", ["name"]),
  /** Each sweep group's newest sighting (the greatest `events.lastSeenAt`
   * of its events), so `withdrawnCheck` reads this small row rather than the
   * group's newest event in full (ENG-279). Kept by ingest and the daily
   * derivation; a group without a row is read from the events. */
  sweepGroupSightings: defineTable({
    sweepGroup: v.string(),
    lastSeenAt: v.number(),
  }).index("by_sweepGroup", ["sweepGroup"]),
  eventOrganisers: defineTable({
    eventKey: v.string(),
    orgKey: v.string(),
    role: literalUnion(EVENT_ORGANISER_ROLES),
    /** Denormalised from the event, kept in step by convex/ingest/claims.ts. */
    startsAt: v.number(),
    spanEndsAt: v.optional(v.number()),
    visibility: literalUnion(EVENT_VISIBILITIES),
    /** The event's `hosting` (D6), so `lastActiveAt` skips someone else's
     * events without reading them; absent on rows written before it (read
     * from the event then; the daily re-derivation fills it in). */
    hosting: v.optional(literalUnion(EVENT_HOSTING)),
    /** A hash of the event's normalised title (lib/orgActivity.ts `runKeyOf`):
     * a show's nights share it, so a theatre run counts once a week, not per
     * night. Absent on rows written before it (counted per event then; the
     * daily re-derivation fills it in). */
    runKey: v.optional(v.string()),
    /** The event's `cancelled`, so activity counts skip cancelled events
     * without reading them; absent as above (counted then). */
    cancelled: v.optional(v.boolean()),
    /** True while the event is superseded (`events.supersededBy`, ENG-47), so
     * activity counts skip it without reading it; absent otherwise. */
    superseded: v.optional(v.boolean()),
  })
    .index("by_org_startsAt", ["orgKey", "startsAt"])
    .index("by_org_spanEndsAt", ["orgKey", "spanEndsAt"])
    .index("by_visibility_startsAt", ["visibility", "startsAt"])
    .index("by_event", ["eventKey"]),
  venues: defineTable(venueFields).index("by_key", ["key"]),
  relationships: defineTable(relationshipFields)
    .index("by_key", ["key"])
    .index("by_from", ["fromKey", "type"])
    .index("by_to", ["toKey", "type"]),
  termDates: defineTable(termDateFields).index("by_year_term", ["academicYear", "term"]),
  collegeFinances: defineTable(collegeFinanceFields)
    .index("by_charity_period", ["charityNumber", "periodEnd"])
    .index("by_periodEnd", ["periodEnd"]),

  // public, pipeline-owned: the talks pillar (D7)
  departments: defineTable(departmentFields)
    .index("by_key", ["key"])
    .index("by_slug", ["slug"])
    .index("by_school", ["school"]),
  talks: defineTable(talkFields)
    .index("by_key", ["key"])
    .index("by_listing_startsAt", ["listing", "startsAt"])
    .index("by_listing_school_startsAt", ["listing", "school", "startsAt"])
    .index("by_listing_dept_startsAt", ["listing", "primaryDepartmentKey", "startsAt"])
    .index("by_source_startsAt", ["source", "startsAt"])
    .searchIndex("search_text", {
      searchField: "searchText",
      filterFields: ["listing", "school", "primaryDepartmentKey"],
    }),
  talkDetails: defineTable(talkDetailFields).index("by_talkKey", ["talkKey"]),
  // public read (projected), pipeline-owned: where each event and talk is
  itemLocations: defineTable(itemLocationFields)
    .index("by_kind_item", ["kind", "itemKey"])
    .index("by_startsAt", ["startsAt"])
    .index("by_venue", ["venueKey"]),
  talkRuns: defineTable(talkRunFields)
    .index("by_runId", ["runId"])
    .index("by_finishedAt", ["finishedAt"]),
  talkStats: defineTable(talkStatsFields).index("by_scope", ["scope"]),

  // internal, pipeline-owned
  fieldClaims: defineTable(fieldClaimFields)
    .index("by_entity_field", ["entityType", "entityKey", "field", "reviewStatus"])
    .index("by_entity_review", ["entityType", "entityKey", "reviewStatus"])
    .index("by_run", ["runKey"])
    .index("by_fingerprint", ["fingerprint"])
    .index("by_setAsideBy", ["setAsideBy"]),
  sources: defineTable(sourceFields)
    .index("by_key", ["key"])
    .index("by_orgKey", ["orgKey"])
    .index("by_host", ["host"]),
  orgInternal: defineTable(orgInternalFields)
    .index("by_orgKey", ["orgKey"])
    .index("by_suOrgId", ["suOrgId"])
    .index("by_instagramHandle", ["instagramHandle"]),
  harvestRuns: defineTable(harvestRunFields)
    .index("by_runKey", ["runKey"])
    .index("by_startedAt", ["startedAt"]),
  storedFiles: defineTable(storedFileFields)
    .index("by_sha256", ["sha256"])
    .index("by_storageId", ["storageId"]),
  suppressions: defineTable(suppressionFields)
    .index("by_key", ["key"])
    .index("by_orgKey", ["orgKey"])
    .index("by_scope", ["scope"]),
  coverageSnapshots: defineTable(coverageSnapshotFields).index("by_scope", ["scope"]),
  trafficSnapshots: defineTable(trafficSnapshotFields).index("by_scope", ["scope"]),
  // The daily indexing check (convex/indexing.ts).
  indexChecks: defineTable(indexCheckFields).index("by_url", ["url"]),
  indexingSummaries: defineTable(indexingSummaryFields).index("by_scope", ["scope"]),
  // Request notifications (ENG-104): broker test sends and the VPS relay's heartbeat.
  notificationTests: defineTable(notificationTestFields)
    .index("by_key", ["key"])
    .index("by_createdAt", ["createdAt"]),
  notifyRelays: defineTable(notifyRelayFields).index("by_name", ["name"]),
  /** Personal calendar feeds from the Finder (ENG-129): a random id, the
   * hash of an edit token the browser keeps, and the followed listings. No
   * personal data. */
  calendarFeeds: defineTable({
    feedId: v.string(),
    editTokenHash: v.string(),
    orgKeys: v.array(v.string()),
    createdAt: v.number(),
    updatedAt: v.number(),
    lastFetchedAt: v.optional(v.number()),
  }).index("by_feedId", ["feedId"]),

  // internal, written by the inbound webhook and the public form
  inboundEmails: defineTable(inboundEmailFields)
    .index("by_messageId", ["messageId"])
    .index("by_extraction_receivedAt", ["extraction", "receivedAt"]),
  listingRequests: defineTable(listingRequestFields)
    .index("by_key", ["key"])
    .index("by_status_createdAt", ["status", "createdAt"])
    .index("by_submitter_createdAt", ["submitterEmail", "createdAt"])
    .index("by_kind_createdAt", ["kind", "createdAt"])
    .index("by_job_state", ["job.state"]),
  websiteSources: defineTable(websiteSourceFields).index("by_orgKey", ["orgKey"]),
  listingRequestSubmits: defineTable(listingRequestSubmitFields)
    .index("by_budget_submittedAt", ["budget", "submittedAt"])
    .index("by_orgKey_budget_submittedAt", ["orgKey", "budget", "submittedAt"])
    .index("by_submittedAt", ["submittedAt"]),

  // internal, auth
  signInLinkSends: defineTable(signInLinkSendFields)
    .index("by_emailHash_sentAt", ["emailHash", "sentAt"])
    .index("by_clientHash_sentAt", ["clientHash", "sentAt"])
    .index("by_sentAt", ["sentAt"]),

  // private to each member: the formal tracker & college alerts (convex/formals.ts, convex/formalAlerts.ts)
  formalEntries: defineTable(formalEntryFields).index("by_userId_and_collegeKey", [
    "userId",
    "collegeKey",
  ]),
  formalProfiles: defineTable(formalProfileFields)
    .index("by_userId", ["userId"])
    .index("by_onLeaderboard_and_colleges_and_visits", ["onLeaderboard", "colleges", "visits"]),
  formalAlerts: defineTable(formalAlertFields)
    .index("by_userId", ["userId"])
    .index("by_userId_and_collegeKey", ["userId", "collegeKey"])
    .index("by_collegeKey", ["collegeKey"]),
  formalAlertDeliveries: defineTable(formalAlertDeliveryFields)
    .index("by_userId_and_eventKey", ["userId", "eventKey"])
    .index("by_sentAt", ["sentAt"]),

  // verified @cam.ac.uk formal guest & swap board (convex/formalSwaps.ts, ENG-356)
  formalListings: defineTable(formalListingFields)
    .index("by_status_and_date", ["status", "formalDate"])
    .index("by_college_and_status", ["collegeKey", "status", "formalDate"])
    .index("by_author", ["authorUserId", "createdAt"])
    .index("by_date", ["formalDate"]),
  formalListingRequests: defineTable(formalListingRequestFields)
    .index("by_listing", ["listingId", "createdAt"])
    .index("by_requester", ["requesterUserId", "createdAt"])
    .index("by_listing_and_requester", ["listingId", "requesterUserId"]),
  formalListingReports: defineTable(formalListingReportFields)
    .index("by_listing", ["listingId", "createdAt"])
    .index("by_listing_and_reporter", ["listingId", "reporterUserId"]),

  // private broker CRM
  people: defineTable(personFields)
    .index("by_key", ["key"])
    .index("by_orgKey", ["orgKey"])
    .index("by_stale_staleAfter", ["stale", "staleAfter"]),
  expiredPeople: defineTable(expiredPersonFields).index("by_key", ["key"]),
  orgBrokerProfiles: defineTable(orgBrokerProfileFields).index("by_orgKey", ["orgKey"]),
  coverageConfirmations: defineTable(coverageConfirmationFields).index("by_orgKey_item", [
    "orgKey",
    "item",
  ]),
  interactions: defineTable(interactionFields)
    .index("by_key", ["key"])
    .index("by_orgKey_date", ["orgKey", "date"])
    .index("by_followUpOn", ["followUpOn"])
    .index("by_date", ["date"]),
  introductions: defineTable(introductionFields)
    .index("by_key", ["key"])
    .index("by_status_date", ["status", "date"])
    .index("by_date", ["date"]),
})
