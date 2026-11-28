import { paginationOptsValidator, paginationResultValidator } from "convex/server"
import { type Infer, v } from "convex/values"
import {
  CONFIRMABLE_ITEMS,
  COVERAGE_ITEM_IDS,
  COVERAGE_STATES,
  type CoverageItemId,
  coverageVerdicts,
  isCoverageItem,
  itemLabel,
  type SearchedReason,
} from "../../lib/broker/society-coverage"
import { ORG_LEVELS, ORG_STATUSES, ORG_TYPES } from "../../lib/vocab"
import type { Doc } from "../_generated/dataModel"
import { mutation, type QueryCtx, query } from "../_generated/server"
import { requireBrokerUser } from "../lib/auth"
import { checkIsoDate, cleanText, hasPublishedAddress } from "../lib/brokerRows"
import { DAY_MS, nextHandoverDate } from "../lib/derived"
import { findOrganisation } from "../lib/entityStore"
import { isCollegeLevel, isHttpUrl, isSporty, ORGANISATION_SPECS } from "../lib/fields"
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

const LIMITS = { note: 500, url: 2_000 }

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

/** What the coverage row needs beyond the organisation document. */
export type CoverageExtras = {
  confirmations: readonly Doc<"coverageConfirmations">[]
  sessionCount: number
  upcomingEvents: number
}

async function extrasOf(ctx: QueryCtx, orgKey: string, now: number): Promise<CoverageExtras> {
  const sessions = await ctx.db
    .query("sessions")
    .withIndex("by_orgKey", (q) => q.eq("orgKey", orgKey))
    .take(SESSION_CAP)
  const links = await ctx.db
    .query("eventOrganisers")
    .withIndex("by_org_startsAt", (q) => q.eq("orgKey", orgKey).gte("startsAt", now))
    .take(EVENT_CAP)
  const upcoming = links.filter(
    (link) =>
      link.role !== "sponsor" &&
      link.hosting !== "takes_part" &&
      link.visibility !== "members_only" &&
      !link.cancelled &&
      !link.superseded,
  )
  return {
    confirmations: await confirmationsOf(ctx, orgKey),
    sessionCount: sessions.length,
    upcomingEvents: new Set(upcoming.map((link) => link.eventKey)).size,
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
      page.push(coverageRow(org, await extrasOf(ctx, org.key, from), today))
    }
    return { ...result, page }
  },
})

function checkItem(item: string): CoverageItemId {
  if (!isCoverageItem(item) || !CONFIRMABLE_ITEMS.has(item)) {
    throw new Error(`An absence cannot be recorded for “${item}”`)
  }
  return item
}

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
    const item = checkItem(args.item)
    const org = await findOrganisation(ctx, args.orgKey)
    if (!org) throw new Error("That organisation was not found")
    const note = cleanText(args.note, LIMITS.note, "note")
    const evidenceUrl = cleanText(args.evidenceUrl, LIMITS.url, "evidence link")
    if (evidenceUrl !== undefined && !isHttpUrl(evidenceUrl)) {
      throw new Error("The evidence link must be an http(s) URL")
    }
    const now = Date.now()
    const fields = {
      method: args.method ?? ("manual" as const),
      note,
      evidenceUrl,
      // From the day after, so a record made on 30 June is good for a year.
      reviewAfter: nextHandoverDate(now + DAY_MS),
      updatedAt: now,
    }
    const existing = await ctx.db
      .query("coverageConfirmations")
      .withIndex("by_orgKey_item", (q) => q.eq("orgKey", org.key).eq("item", item))
      .unique()
    if (existing) await ctx.db.patch("coverageConfirmations", existing._id, fields)
    else {
      await ctx.db.insert("coverageConfirmations", {
        orgKey: org.key,
        item,
        ...fields,
        createdAt: now,
      })
    }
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
