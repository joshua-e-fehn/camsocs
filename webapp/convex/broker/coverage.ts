import { paginationOptsValidator, paginationResultValidator } from "convex/server"
import { type Infer, v } from "convex/values"
import {
  CALENDAR_SOURCES,
  COVERAGE_ITEM_IDS,
  COVERAGE_STATES,
  calendarWindow,
  coverageVerdicts,
  fromOwnFeed,
  isQuietCamdramOnly,
  itemLabel,
  type SearchedReason,
} from "../../lib/broker/society-coverage"
import { ORG_LEVELS, ORG_STATUSES, ORG_TYPES } from "../../lib/vocab"
import type { Doc } from "../_generated/dataModel"
import { mutation, type QueryCtx, query } from "../_generated/server"
import { requireBrokerUser } from "../lib/auth"
import { checkIsoDate, hasPublishedAddress } from "../lib/brokerRows"
import { recordAbsence } from "../lib/coverageConfirmations"
import { isCollegeLevel, isSporty, ORGANISATION_SPECS } from "../lib/fields"
import { literalUnion } from "../lib/validators"

/**
 * Society coverage for `/dashboard/coverage` (lib/broker/society-coverage.ts
 * defines the items and states): one slim row per organisation, item by
 * item, with the broker's recorded absences ("no Instagram, confirmed")
 * folded in; and the mutations that record or withdraw such an absence.
 *
 * ⚠ Every function here calls `requireBrokerUser` first
 * (convex/broker/gating.test.ts enumerates them).
 */

/** Organisation rows per page (~1 MB read, like `broker.orgs.page`). */
export const MAX_PAGE = 100

const stateValidator = literalUnion(COVERAGE_STATES)
const reasonValidator = v.union(
  v.literal("not_found"),
  v.literal("not_published"),
  v.literal("access_restricted"),
  v.literal("unreachable"),
  v.literal("not_listed"),
  v.literal("personal_only"),
  v.literal("none_upcoming"),
)

const confirmationValidator = v.object({
  item: v.string(),
  method: v.union(v.literal("manual"), v.literal("owner_submitted")),
  note: v.optional(v.string()),
  evidenceUrl: v.optional(v.string()),
  reviewAfter: v.string(),
  updatedAt: v.number(),
})

export const societyCoverageRowValidator = v.object({
  key: v.string(),
  slug: v.string(),
  name: v.string(),
  orgType: v.optional(literalUnion(ORG_TYPES)),
  level: v.optional(literalUnion(ORG_LEVELS)),
  collegeKeys: v.array(v.string()),
  status: literalUnion(ORG_STATUSES),
  isCounterpart: v.boolean(),
  hidden: v.boolean(),
  quietCamdramOnly: v.boolean(),
  sporty: v.boolean(),
  collegeLevel: v.boolean(),
  items: v.record(v.string(), stateValidator),
  reasons: v.record(v.string(), reasonValidator),
  contradicted: v.array(v.string()),
  confirmations: v.array(confirmationValidator),
})
export type SocietyCoverageServerRow = Infer<typeof societyCoverageRowValidator>

async function confirmationsOf(
  ctx: QueryCtx,
  orgKey: string,
): Promise<Doc<"coverageConfirmations">[]> {
  return await ctx.db
    .query("coverageConfirmations")
    .withIndex("by_orgKey_item", (q) => q.eq("orgKey", orgKey))
    .take(COVERAGE_ITEM_IDS.length)
}

/** Sessions counted per organisation at most (a "has any" item). */
const SESSION_CAP = 5
/** Upcoming organiser links read per organisation at most. */
const EVENT_CAP = 20

/** Events of this and next term read per organisation at most, looking for
 * one from its calendar feed (the term card item), and only while it has no
 * `termcardUrl`. */
const CALENDAR_CAP = 5

/** What the coverage row needs beyond the organisation document. */
export type CoverageExtras = {
  confirmations: readonly Doc<"coverageConfirmations">[]
  sessionCount: number
  upcomingEvents: number
  /** 1 when an event of this or next term comes from its calendar feed. */
  calendarEvents: number
}

type OrganiserLink = Doc<"eventOrganisers">

/** An event the organisation hosts that a reader may see. */
const hostsVisibly = (link: OrganiserLink) =>
  link.role !== "sponsor" &&
  link.hosting !== "takes_part" &&
  link.visibility !== "members_only" &&
  !link.cancelled &&
  !link.superseded

/** 1 when one of the organisation's events this or next term (`calendarWindow`)
 * was read from a public calendar feed (`CALENDAR_SOURCES`) that is one of
 * its own captured feeds (`orgInternal`, `fromOwnFeed`), else 0. */
async function calendarEventsOf(ctx: QueryCtx, orgKey: string, now: number): Promise<number> {
  const feeds = await ctx.db
    .query("orgInternal")
    .withIndex("by_orgKey", (q) => q.eq("orgKey", orgKey))
    .first()
  if (
    !feeds ||
    feeds.icsUrls.length + feeds.lumaCalendarIds.length + feeds.googleCalendarIds.length === 0
  ) {
    return 0
  }
  const [start, end] = calendarWindow(now)
  const links = await ctx.db
    .query("eventOrganisers")
    .withIndex("by_org_startsAt", (q) =>
      q.eq("orgKey", orgKey).gte("startsAt", start).lte("startsAt", end),
    )
    .take(CALENDAR_CAP)
  for (const link of links.filter(hostsVisibly)) {
    const event = await ctx.db
      .query("events")
      .withIndex("by_key", (q) => q.eq("key", link.eventKey))
      .first()
    if (event && CALENDAR_SOURCES.has(event.source) && fromOwnFeed(event.sourceUrl, feeds)) {
      return 1
    }
  }
  return 0
}

async function extrasOf(
  ctx: QueryCtx,
  org: Doc<"organisations">,
  now: number,
): Promise<CoverageExtras> {
  const orgKey = org.key
  const sessions = await ctx.db
    .query("sessions")
    .withIndex("by_orgKey", (q) => q.eq("orgKey", orgKey))
    .take(SESSION_CAP)
  const links = await ctx.db
    .query("eventOrganisers")
    .withIndex("by_org_startsAt", (q) => q.eq("orgKey", orgKey).gte("startsAt", now))
    .take(EVENT_CAP)
  const upcoming = links.filter(hostsVisibly)
  return {
    confirmations: await confirmationsOf(ctx, orgKey),
    sessionCount: sessions.length,
    upcomingEvents: new Set(upcoming.map((link) => link.eventKey)).size,
    calendarEvents: org.termcardUrl === undefined ? await calendarEventsOf(ctx, orgKey, now) : 0,
  }
}

/** Registry fields whose `applies` is false for this organisation. */
function inapplicableFields(org: Doc<"organisations">): Set<string> {
  const context = {
    orgType: org.orgType,
    level: org.level,
    categories: org.categories,
    isCounterpart: org.isCounterpart,
  }
  const out = new Set<string>()
  for (const [field, spec] of Object.entries(ORGANISATION_SPECS)) {
    if (spec.applies && !spec.applies(context)) out.add(field)
  }
  return out
}

/** One organisation's coverage row. */
export function coverageRow(
  org: Doc<"organisations">,
  extras: CoverageExtras,
  today: string,
): SocietyCoverageServerRow {
  const confirmations = extras.confirmations
  const context = { orgType: org.orgType, level: org.level, categories: org.categories }
  const verdicts = coverageVerdicts(
    {
      meta: org.meta,
      socialPlatforms: org.socials.map((social) => social.platform),
      hasPublishedAddress: hasPublishedAddress(org),
      hasWebsite: org.website !== undefined,
      notApplicable: inapplicableFields(org),
      sessionCount: extras.sessionCount,
      upcomingEvents: extras.upcomingEvents,
      calendarEvents: extras.calendarEvents,
    },
    confirmations,
    today,
  )
  return {
    key: org.key,
    slug: org.slug,
    name: org.name,
    orgType: org.orgType,
    level: org.level,
    collegeKeys: org.collegeKeys,
    status: org.status,
    isCounterpart: org.isCounterpart,
    hidden: org.hidden === true,
    quietCamdramOnly: isQuietCamdramOnly(org),
    sporty: isSporty(context),
    collegeLevel: isCollegeLevel(context),
    items: verdicts.items as Record<string, (typeof COVERAGE_STATES)[number]>,
    reasons: verdicts.reasons as Record<string, SearchedReason>,
    contradicted: verdicts.contradicted,
    confirmations: confirmations.map((c) => ({
      item: c.item,
      method: c.method,
      note: c.note,
      evidenceUrl: c.evidenceUrl,
      reviewAfter: c.reviewAfter,
      updatedAt: c.updatedAt,
    })),
  }
}

/**
 * Every organisation (counterparts too: the page leaves them out of the
 * counts, and reads college names from the college list), as coverage rows.
 * The page loads every page. `today` (the London date, from the page) decides
 * which recorded absences are past their handover: an argument, not the
 * clock, so a cached result never outlives its day.
 */
export const page = query({
  args: { paginationOpts: paginationOptsValidator, today: v.string() },
  returns: paginationResultValidator(societyCoverageRowValidator),
  handler: async (ctx, args) => {
    await requireBrokerUser(ctx)
    const numItems = Math.max(1, Math.min(MAX_PAGE, Math.floor(args.paginationOpts.numItems)))
    const result = await ctx.db
      .query("organisations")
      .withIndex("by_key")
      .paginate({ ...args.paginationOpts, numItems })
    const today = checkIsoDate(args.today, "date")
    // Upcoming = starting from the start of `today`, so the cached result
    // is the same all day.
    const from = Date.parse(`${today}T00:00:00Z`)
    const page = []
    for (const org of result.page) {
      page.push(coverageRow(org, await extrasOf(ctx, org, from), today))
    }
    return { ...result, page }
  },
})

/**
 * Records that a society has no such item (or updates the record): the
 * broker checked its channels, or the society said so. Good until the next
 * handover (30 June), when the page asks for it to be checked again.
 */
export const confirmNone = mutation({
  args: {
    orgKey: v.string(),
    item: v.string(),
    method: v.optional(v.union(v.literal("manual"), v.literal("owner_submitted"))),
    note: v.optional(v.string()),
    evidenceUrl: v.optional(v.string()),
  },
  returns: v.null(),
  handler: async (ctx, args) => {
    await requireBrokerUser(ctx)
    await recordAbsence(ctx, args, Date.now())
    return null
  },
})

/** Withdraws a recorded absence: the item is a gap (or a value) again. */
export const clearConfirmation = mutation({
  args: { orgKey: v.string(), item: v.string() },
  returns: v.null(),
  handler: async (ctx, args) => {
    await requireBrokerUser(ctx)
    const existing = await ctx.db
      .query("coverageConfirmations")
      .withIndex("by_orgKey_item", (q) => q.eq("orgKey", args.orgKey).eq("item", args.item))
      .unique()
    if (!existing) throw new Error(`No recorded absence of ${itemLabel(args.item)} to withdraw`)
    await ctx.db.delete("coverageConfirmations", existing._id)
    return null
  },
})
