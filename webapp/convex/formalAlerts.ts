import { ConvexError, v } from "convex/values"
import { isBrokerEmail } from "../lib/broker-access"
import { addDays, formatEventWhen, londonIsoDate, londonMidnight } from "../lib/calendar"
import { deploymentProfile } from "../lib/campus/deployment"
import { isMemberEmail } from "../lib/campus/member-email"
import { annotateSocietyFormals, SOCIETY_FORMALS_WINDOW_DAYS } from "../lib/formal-events"
import { FORMAL_TRACKER_PATH, formalCollegePath } from "../lib/formal-paths"
import { internal } from "./_generated/api"
import {
  internalAction,
  internalMutation,
  internalQuery,
  mutation,
  query,
} from "./_generated/server"
import { authComponent } from "./betterAuth/auth"
import { requireUserId } from "./lib/auth"
import { DAY_MS } from "./lib/derived"
import { matchingEvents } from "./lib/eventWindow"
import { isHttpUrl } from "./lib/fields"
import { validateCollegeKey } from "./lib/formals"
import { orgRefCache } from "./lib/projections"
import { RESEND_ENDPOINT } from "./lib/signInEmail"
import { loadSuppressedEvents } from "./lib/suppressions"
import { getViewer, type Viewer } from "./lib/viewer"

/**
 * Email alerts when a society lists a formal at a watched college (ENG-354).
 * Verified `@cam.ac.uk` members (and the broker) only; one digest per day
 * after the morning events harvest, deduplicated via `formalAlertDeliveries`.
 */

const DELIVERY_RETENTION_MS = 90 * DAY_MS
const EMAIL_TIMEOUT_MS = 10_000
const MAX_ALERTS_READ = 5_000
const MAX_DELIVERIES_PRUNE = 500

function isMember(viewer: Viewer): boolean {
  return viewer.isCamVerified || viewer.isBroker
}

function siteOrigin(): string {
  return (process.env.SITE_URL?.trim() || deploymentProfile().origin).replace(/\/+$/, "")
}

/** The signed-in user's college alert subscriptions, or null when signed out. */
export const mine = query({
  args: {},
  returns: v.union(
    v.null(),
    v.object({
      canSubscribe: v.boolean(),
      collegeKeys: v.array(v.string()),
    }),
  ),
  handler: async (ctx) => {
    const viewer = await getViewer(ctx)
    if (!viewer.userId) return null
    const userId = viewer.userId
    const rows = await ctx.db
      .query("formalAlerts")
      .withIndex("by_userId", (q) => q.eq("userId", userId))
      .collect()
    return {
      canSubscribe: isMember(viewer),
      collegeKeys: rows.map((row) => row.collegeKey),
    }
  },
})

/** Subscribe to or unsubscribe from society formal alerts for one college. */
export const toggle = mutation({
  args: {
    collegeKey: v.string(),
    enabled: v.boolean(),
  },
  returns: v.object({
    collegeKey: v.string(),
    enabled: v.boolean(),
  }),
  handler: async (ctx, args) => {
    const userId = await requireUserId(ctx)
    const viewer = await getViewer(ctx)
    if (!isMember(viewer)) {
      throw new ConvexError("Sign in with a verified @cam.ac.uk address to enable formal alerts.")
    }
    const collegeKey = validateCollegeKey(args.collegeKey)
    const existing = await ctx.db
      .query("formalAlerts")
      .withIndex("by_userId_and_collegeKey", (q) =>
        q.eq("userId", userId).eq("collegeKey", collegeKey),
      )
      .unique()

    if (args.enabled) {
      if (!existing) {
        await ctx.db.insert("formalAlerts", {
          userId,
          collegeKey,
          createdAt: Date.now(),
        })
      }
      return { collegeKey, enabled: true }
    }

    if (existing) {
      await ctx.db.delete("formalAlerts", existing._id)
    }
    return { collegeKey, enabled: false }
  },
})

/** Erase every formal alert subscription and delivery record for the caller. */
export const eraseMine = mutation({
  args: {},
  returns: v.object({ alertsRemoved: v.number() }),
  handler: async (ctx) => {
    const userId = await requireUserId(ctx)
    const [alerts, deliveries] = await Promise.all([
      ctx.db
        .query("formalAlerts")
        .withIndex("by_userId", (q) => q.eq("userId", userId))
        .collect(),
      ctx.db
        .query("formalAlertDeliveries")
        .withIndex("by_userId_and_eventKey", (q) => q.eq("userId", userId))
        .collect(),
    ])
    for (const row of alerts) await ctx.db.delete("formalAlerts", row._id)
    for (const row of deliveries) await ctx.db.delete("formalAlertDeliveries", row._id)
    return { alertsRemoved: alerts.length }
  },
})

const digestItemValidator = v.object({
  collegeKey: v.string(),
  collegeShortName: v.string(),
  collegeSlug: v.string(),
  eventKey: v.string(),
  title: v.string(),
  startsAt: v.number(),
  endsAt: v.optional(v.number()),
  allDay: v.boolean(),
  bookingUrl: v.optional(v.string()),
})

const pendingDigestValidator = v.object({
  userId: v.string(),
  email: v.string(),
  items: v.array(digestItemValidator),
})

/**
 * Computes unsent society-formal digests across all active subscriptions.
 * Checks each subscriber is still a verified campus member before returning
 * their address.
 */
export const pendingDigests = internalQuery({
  args: { now: v.optional(v.number()) },
  returns: v.array(pendingDigestValidator),
  handler: async (ctx, args) => {
    const now = args.now ?? Date.now()
    const alerts = await ctx.db.query("formalAlerts").take(MAX_ALERTS_READ)
    if (alerts.length === 0) return []

    const today = londonIsoDate(now)
    const lookup = orgRefCache(ctx)
    const [events, venues, removed] = await Promise.all([
      matchingEvents(
        ctx,
        {
          from: londonMidnight(today),
          to: londonMidnight(addDays(today, SOCIETY_FORMALS_WINDOW_DAYS)),
          eventTypes: ["formal"],
          includeTakingPart: false,
          university: "hide",
        },
        ["public", "cam_only"],
        lookup,
      ),
      ctx.db.query("venues").take(2_000),
      loadSuppressedEvents(ctx),
    ])

    const visibleEvents = events
      .filter((event) => !removed.has(event.key) && !event.cancelled)
      .map((event) => ({
        key: event.key,
        title: event.title,
        startsAt: event.startsAt,
        endsAt: event.endsAt,
        allDay: event.allDay,
        venueKey: event.venueKey,
        venueText: event.venueText,
        bookingUrl: event.bookingUrl && isHttpUrl(event.bookingUrl) ? event.bookingUrl : undefined,
        organisers: [] as const,
        cancelled: event.cancelled,
      }))

    const matched = annotateSocietyFormals(visibleEvents, venues)
    const byCollege = new Map<string, typeof matched>()
    for (const item of matched) {
      if (!item.college) continue
      const list = byCollege.get(item.college.key)
      if (list) list.push(item)
      else byCollege.set(item.college.key, [item])
    }
    if (byCollege.size === 0) return []

    const byUser = new Map<string, Set<string>>()
    for (const alert of alerts) {
      if (!byCollege.has(alert.collegeKey)) continue
      const set = byUser.get(alert.userId)
      if (set) set.add(alert.collegeKey)
      else byUser.set(alert.userId, new Set([alert.collegeKey]))
    }

    const profile = deploymentProfile()
    const out: {
      userId: string
      email: string
      items: {
        collegeKey: string
        collegeShortName: string
        collegeSlug: string
        eventKey: string
        title: string
        startsAt: number
        endsAt?: number
        allDay: boolean
        bookingUrl?: string
      }[]
    }[] = []

    for (const [userId, collegeKeys] of byUser) {
      const user = await authComponent.getAnyUserById(ctx, userId)
      if (!user || user.emailVerified !== true || !user.email) continue
      if (
        !isMemberEmail(user.email, profile) &&
        !isBrokerEmail(user.email, process.env.BROKER_EMAILS)
      ) {
        continue
      }

      const items: (typeof out)[number]["items"] = []
      const seenEventKeys = new Set<string>()
      for (const collegeKey of collegeKeys) {
        const matches = byCollege.get(collegeKey) ?? []
        for (const match of matches) {
          if (!match.college || seenEventKeys.has(match.event.key)) continue
          const prior = await ctx.db
            .query("formalAlertDeliveries")
            .withIndex("by_userId_and_eventKey", (q) =>
              q.eq("userId", userId).eq("eventKey", match.event.key),
            )
            .unique()
          if (prior) continue
          seenEventKeys.add(match.event.key)
          items.push({
            collegeKey: match.college.key,
            collegeShortName: match.college.shortName,
            collegeSlug: match.college.slug,
            eventKey: match.event.key,
            title: match.event.title,
            startsAt: match.event.startsAt,
            ...(match.event.endsAt !== undefined ? { endsAt: match.event.endsAt } : {}),
            allDay: match.event.allDay,
            ...(match.event.bookingUrl ? { bookingUrl: match.event.bookingUrl } : {}),
          })
        }
      }

      if (items.length > 0) {
        items.sort((a, b) => a.startsAt - b.startsAt)
        out.push({ userId, email: user.email, items })
      }
    }

    return out
  },
})

/** Prune delivery deduplication logs older than 90 days (R15), independently of sends. */
export const pruneDeliveries = internalMutation({
  args: { now: v.optional(v.number()) },
  returns: v.object({ pruned: v.number() }),
  handler: async (ctx, args) => {
    const cutoff = (args.now ?? Date.now()) - DELIVERY_RETENTION_MS
    const stale = await ctx.db
      .query("formalAlertDeliveries")
      .withIndex("by_sentAt", (q) => q.lt("sentAt", cutoff))
      .take(MAX_DELIVERIES_PRUNE)
    for (const row of stale) {
      await ctx.db.delete("formalAlertDeliveries", row._id)
    }
    if (stale.length === MAX_DELIVERIES_PRUNE) {
      await ctx.scheduler.runAfter(0, internal.formalAlerts.pruneDeliveries, {})
    }
    return { pruned: stale.length }
  },
})

/** Records sent alert deliveries. */
export const recordDeliveries = internalMutation({
  args: {
    userId: v.string(),
    deliveries: v.array(v.object({ collegeKey: v.string(), eventKey: v.string() })),
    now: v.optional(v.number()),
  },
  returns: v.null(),
  handler: async (ctx, args) => {
    const now = args.now ?? Date.now()
    for (const item of args.deliveries) {
      const existing = await ctx.db
        .query("formalAlertDeliveries")
        .withIndex("by_userId_and_eventKey", (q) =>
          q.eq("userId", args.userId).eq("eventKey", item.eventKey),
        )
        .unique()
      if (!existing) {
        await ctx.db.insert("formalAlertDeliveries", {
          userId: args.userId,
          collegeKey: item.collegeKey,
          eventKey: item.eventKey,
          sentAt: now,
        })
      }
    }
    return null
  },
})

/** Daily Resend digest for verified members watching colleges for society formals. */
export const sendDaily = internalAction({
  args: {},
  returns: v.object({ sent: v.number(), skipped: v.boolean() }),
  handler: async (ctx) => {
    await ctx.runMutation(internal.formalAlerts.pruneDeliveries, {})

    const apiKey = process.env.RESEND_API_KEY?.trim()
    const from = process.env.RESEND_FROM?.trim()
    if (!apiKey || !from) return { sent: 0, skipped: true }

    const digests = await ctx.runQuery(internal.formalAlerts.pendingDigests, {})
    if (digests.length === 0) return { sent: 0, skipped: false }

    const origin = siteOrigin()
    let sent = 0

    for (const digest of digests) {
      const colleges = [...new Set(digest.items.map((item) => item.collegeShortName))]
      const subject =
        colleges.length === 1
          ? `Society formal listed at ${colleges[0]} · CAMsocs`
          : `New society formals at ${colleges.slice(0, 2).join(" & ")} · CAMsocs`

      const lines = digest.items.map((item) => {
        const when = formatEventWhen(item)
        const eventUrl = `${origin}/events/${item.eventKey}`
        const collegeUrl = `${origin}${formalCollegePath(item.collegeSlug)}`
        const bookingLine = item.bookingUrl ? `\n  Book / Sign up: ${item.bookingUrl}` : ""
        return `- ${item.title} (at ${item.collegeShortName})\n  When: ${when}\n  Details: ${eventUrl}${bookingLine}\n  College formal guide: ${collegeUrl}`
      })

      const text = [
        "New society-organised formals have been listed at colleges you are watching on CAMsocs:",
        "",
        ...lines,
        "",
        `Manage your college alerts on ${origin}${FORMAL_TRACKER_PATH} or any college's formal page.`,
        "CAMsocs is unofficial; eligibility and tickets are handled by the hosting society.",
      ].join("\n")

      try {
        const response = await fetch(RESEND_ENDPOINT, {
          method: "POST",
          headers: {
            Authorization: `Bearer ${apiKey}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            from,
            to: [digest.email],
            subject,
            text,
          }),
          signal: AbortSignal.timeout(EMAIL_TIMEOUT_MS),
        })
        if (!response.ok) {
          console.error(`formalAlerts.sendDaily: Resend HTTP ${response.status}`)
          continue
        }
        await ctx.runMutation(internal.formalAlerts.recordDeliveries, {
          userId: digest.userId,
          deliveries: digest.items.map((item) => ({
            collegeKey: item.collegeKey,
            eventKey: item.eventKey,
          })),
        })
        sent++
      } catch (error) {
        console.error(
          `formalAlerts.sendDaily: send failed (${error instanceof Error ? error.name : "unknown"})`,
        )
      }
    }

    return { sent, skipped: false }
  },
})
