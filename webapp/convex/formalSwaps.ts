import { ConvexError, v } from "convex/values"
import { addDays, londonIsoDate } from "../lib/calendar"
import { deploymentProfile } from "../lib/campus/deployment"
import { COLLEGE_INFO } from "../lib/colleges"
import { internal } from "./_generated/api"
import {
  internalAction,
  internalMutation,
  mutation,
  type QueryCtx,
  query,
} from "./_generated/server"
import { authComponent } from "./betterAuth/auth"
import { requireUserId } from "./lib/auth"
import { DAY_MS } from "./lib/derived"
import { validateCollegeKey, validateDisplayName } from "./lib/formals"
import { RESEND_ENDPOINT } from "./lib/signInEmail"
import { getViewer, type Viewer } from "./lib/viewer"

/**
 * Verified @cam.ac.uk formal guest-spot and swap board (ENG-356,
 * docs/formal-booking-rfc.md). Zero payment handling on CAMsocs; face-value
 * only; instant publish for verified @cam.ac.uk members with rate limits,
 * 2-report auto-hide, and 30-day post-date purge (P14, R17).
 */

const MAX_OPEN_LISTINGS = 3
const MAX_CREATED_24H = 5
const MAX_ADVANCE_DAYS = 60
const RETENTION_DAYS = 30
const REPORT_HIDE_THRESHOLD = 2
const MAX_NOTE_LENGTH = 400
const MAX_MESSAGE_LENGTH = 280
const MAX_FACE_VALUE_GBP = 120
const MAX_SEATS = 4
const EMAIL_TIMEOUT_MS = 10_000
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/

const COLLEGE_NAME_BY_KEY = new Map(COLLEGE_INFO.map((c) => [c.key, c.shortName]))

function isMember(viewer: Viewer): boolean {
  return viewer.isCamVerified || viewer.isBroker
}

function siteOrigin(): string {
  return (process.env.SITE_URL?.trim() || deploymentProfile().origin).replace(/\/+$/, "")
}

function requireValidDate(formalDate: string, now: number): string {
  const trimmed = formalDate.trim()
  if (!ISO_DATE_RE.test(trimmed)) {
    throw new ConvexError("Enter a valid date (YYYY-MM-DD).")
  }
  const today = londonIsoDate(now)
  const maxDate = addDays(today, MAX_ADVANCE_DAYS)
  if (trimmed < today) {
    throw new ConvexError("Formal date must be today or in the future.")
  }
  if (trimmed > maxDate) {
    throw new ConvexError(`Formal date must be within the next ${MAX_ADVANCE_DAYS} days.`)
  }
  return trimmed
}

function requireDisplayName(raw: string): string {
  const checked = validateDisplayName(raw)
  if (!checked) {
    throw new ConvexError("Enter a display name (2–24 characters, not an email, URL or CRSid).")
  }
  return checked
}

function requireSeats(seats: number, max = MAX_SEATS): number {
  if (!Number.isInteger(seats) || seats < 1 || seats > max) {
    throw new ConvexError(`Seats must be a whole number from 1 to ${max}.`)
  }
  return seats
}

function validateFaceValue(value: number | undefined): number | undefined {
  if (value === undefined) return undefined
  if (!Number.isFinite(value) || value < 0 || value > MAX_FACE_VALUE_GBP) {
    throw new ConvexError(`Face-value price must be between £0 and £${MAX_FACE_VALUE_GBP}.`)
  }
  return Math.round(value * 100) / 100
}

async function userEmail(ctx: QueryCtx, userId: string): Promise<string | null> {
  const user = await authComponent.getAnyUserById(ctx, userId)
  return user?.email ?? null
}

const requestViewValidator = v.object({
  id: v.id("formalListingRequests"),
  requesterDisplayName: v.string(),
  seatsRequested: v.number(),
  message: v.string(),
  status: v.union(
    v.literal("pending"),
    v.literal("accepted"),
    v.literal("declined"),
    v.literal("withdrawn"),
  ),
  /** Revealed only to the matched pair once accepted. */
  contactEmail: v.optional(v.string()),
  createdAt: v.number(),
})

const listingViewValidator = v.object({
  id: v.id("formalListings"),
  authorDisplayName: v.string(),
  kind: v.union(v.literal("hosting"), v.literal("seeking")),
  collegeKey: v.string(),
  offerCollegeKey: v.optional(v.string()),
  formalDate: v.string(),
  seats: v.number(),
  faceValueGbp: v.optional(v.number()),
  note: v.string(),
  status: v.union(v.literal("open"), v.literal("filled"), v.literal("closed")),
  createdAt: v.number(),
  isMine: v.boolean(),
  myRequest: v.union(v.null(), requestViewValidator),
  incomingRequests: v.array(requestViewValidator),
})

/**
 * Active listings for verified `@cam.ac.uk` members. Returns null when signed
 * out, and `{ canUse: false, listings: [] }` for non-Cambridge accounts.
 */
export const list = query({
  args: {
    collegeKey: v.optional(v.string()),
    kind: v.optional(v.union(v.literal("hosting"), v.literal("seeking"))),
  },
  returns: v.union(
    v.null(),
    v.object({
      canUse: v.boolean(),
      listings: v.array(listingViewValidator),
    }),
  ),
  handler: async (ctx, args) => {
    const viewer = await getViewer(ctx)
    if (!viewer.userId) return null
    if (!isMember(viewer)) return { canUse: false, listings: [] }

    const userId = viewer.userId
    const today = londonIsoDate(Date.now())

    const openRows = args.collegeKey
      ? await ctx.db
          .query("formalListings")
          .withIndex("by_college_and_status", (q) =>
            q
              .eq("collegeKey", args.collegeKey as string)
              .eq("status", "open")
              .gte("formalDate", today),
          )
          .take(100)
      : await ctx.db
          .query("formalListings")
          .withIndex("by_status_and_date", (q) => q.eq("status", "open").gte("formalDate", today))
          .take(100)

    // Also include the viewer's own recent filled/open listings so they can see accepted matches.
    const ownRows = await ctx.db
      .query("formalListings")
      .withIndex("by_author", (q) => q.eq("authorUserId", userId))
      .order("desc")
      .take(20)

    const merged = new Map<string, (typeof openRows)[number]>()
    for (const row of openRows) {
      if (row.hidden) continue
      if (args.kind && row.kind !== args.kind) continue
      merged.set(row._id, row)
    }
    for (const row of ownRows) {
      if (row.hidden || row.status === "closed" || row.formalDate < today) continue
      if (args.collegeKey && row.collegeKey !== args.collegeKey) continue
      if (args.kind && row.kind !== args.kind) continue
      merged.set(row._id, row)
    }

    // Preserve accepted matches for requesters even after the listing becomes filled.
    const viewerRequests = await ctx.db
      .query("formalListingRequests")
      .withIndex("by_requester", (q) => q.eq("requesterUserId", userId))
      .collect()
    for (const req of viewerRequests) {
      if (req.status !== "accepted") continue
      const row = await ctx.db.get("formalListings", req.listingId)
      if (!row || row.hidden || row.status === "closed" || row.formalDate < today) continue
      if (args.collegeKey && row.collegeKey !== args.collegeKey) continue
      if (args.kind && row.kind !== args.kind) continue
      merged.set(row._id, row)
    }

    const sorted = [...merged.values()].sort(
      (a, b) => a.formalDate.localeCompare(b.formalDate) || b.createdAt - a.createdAt,
    )

    const listings = []
    for (const row of sorted) {
      const isMine = row.authorUserId === userId
      let myRequest = null
      const incomingRequests = []

      if (isMine) {
        const reqs = await ctx.db
          .query("formalListingRequests")
          .withIndex("by_listing", (q) => q.eq("listingId", row._id))
          .collect()
        for (const req of reqs) {
          const email = req.status === "accepted" ? await userEmail(ctx, req.requesterUserId) : null
          incomingRequests.push({
            id: req._id,
            requesterDisplayName: req.requesterDisplayName,
            seatsRequested: req.seatsRequested,
            message: req.message,
            status: req.status,
            ...(email ? { contactEmail: email } : {}),
            createdAt: req.createdAt,
          })
        }
      } else {
        const req = await ctx.db
          .query("formalListingRequests")
          .withIndex("by_listing_and_requester", (q) =>
            q.eq("listingId", row._id).eq("requesterUserId", userId),
          )
          .unique()
        if (req) {
          const hostEmail =
            req.status === "accepted" ? await userEmail(ctx, row.authorUserId) : null
          myRequest = {
            id: req._id,
            requesterDisplayName: req.requesterDisplayName,
            seatsRequested: req.seatsRequested,
            message: req.message,
            status: req.status,
            ...(hostEmail ? { contactEmail: hostEmail } : {}),
            createdAt: req.createdAt,
          }
        }
      }

      listings.push({
        id: row._id,
        authorDisplayName: row.authorDisplayName,
        kind: row.kind,
        collegeKey: row.collegeKey,
        ...(row.offerCollegeKey ? { offerCollegeKey: row.offerCollegeKey } : {}),
        formalDate: row.formalDate,
        seats: row.seats,
        ...(row.faceValueGbp !== undefined ? { faceValueGbp: row.faceValueGbp } : {}),
        note: row.note,
        status: row.status,
        createdAt: row.createdAt,
        isMine,
        myRequest,
        incomingRequests,
      })
    }

    return { canUse: true, listings }
  },
})

/** Create a new guest-spot or swap listing (verified @cam.ac.uk only). */
export const create = mutation({
  args: {
    authorDisplayName: v.string(),
    kind: v.union(v.literal("hosting"), v.literal("seeking")),
    collegeKey: v.string(),
    offerCollegeKey: v.optional(v.string()),
    formalDate: v.string(),
    seats: v.number(),
    faceValueGbp: v.optional(v.number()),
    note: v.string(),
    faceValueConfirmed: v.boolean(),
  },
  returns: v.id("formalListings"),
  handler: async (ctx, args) => {
    const userId = await requireUserId(ctx)
    const viewer = await getViewer(ctx)
    if (!isMember(viewer)) {
      throw new ConvexError("Sign in with a verified @cam.ac.uk address to post a listing.")
    }
    if (!args.faceValueConfirmed) {
      throw new ConvexError("Confirm that this listing is face-value only (no markup).")
    }

    const now = Date.now()
    const authorDisplayName = requireDisplayName(args.authorDisplayName)
    const collegeKey = validateCollegeKey(args.collegeKey)
    const offerCollegeKey = args.offerCollegeKey
      ? validateCollegeKey(args.offerCollegeKey)
      : undefined
    const formalDate = requireValidDate(args.formalDate, now)
    const seats = requireSeats(args.seats)
    const faceValueGbp = validateFaceValue(args.faceValueGbp)
    const note = args.note.trim()
    if (note.length > MAX_NOTE_LENGTH) {
      throw new ConvexError(`Note must be at most ${MAX_NOTE_LENGTH} characters.`)
    }

    const today = londonIsoDate(now)
    const authored = await ctx.db
      .query("formalListings")
      .withIndex("by_author", (q) => q.eq("authorUserId", userId))
      .collect()

    const activeOpen = authored.filter(
      (row) => row.status === "open" && !row.hidden && row.formalDate >= today,
    )
    if (activeOpen.length >= MAX_OPEN_LISTINGS) {
      throw new ConvexError(
        `You can have at most ${MAX_OPEN_LISTINGS} open listings at once. Close an old one first.`,
      )
    }

    const recent = authored.filter((row) => row.createdAt >= now - DAY_MS)
    if (recent.length >= MAX_CREATED_24H) {
      throw new ConvexError("You have reached the 24-hour posting limit. Try again tomorrow.")
    }

    return await ctx.db.insert("formalListings", {
      authorUserId: userId,
      authorDisplayName,
      kind: args.kind,
      collegeKey,
      ...(offerCollegeKey ? { offerCollegeKey } : {}),
      formalDate,
      seats,
      ...(faceValueGbp !== undefined ? { faceValueGbp } : {}),
      note,
      status: "open",
      hidden: false,
      reportCount: 0,
      createdAt: now,
      updatedAt: now,
    })
  },
})

/** Close your own listing. */
export const close = mutation({
  args: { listingId: v.id("formalListings") },
  returns: v.null(),
  handler: async (ctx, args) => {
    const userId = await requireUserId(ctx)
    const row = await ctx.db.get("formalListings", args.listingId)
    if (!row || row.authorUserId !== userId) {
      throw new ConvexError("Listing not found.")
    }
    await ctx.db.patch("formalListings", row._id, {
      status: "closed",
      updatedAt: Date.now(),
    })
    return null
  },
})

/** Request a guest spot or offer to host on an open listing. */
export const requestSpot = mutation({
  args: {
    listingId: v.id("formalListings"),
    requesterDisplayName: v.string(),
    seatsRequested: v.number(),
    message: v.string(),
  },
  returns: v.id("formalListingRequests"),
  handler: async (ctx, args) => {
    const userId = await requireUserId(ctx)
    const viewer = await getViewer(ctx)
    if (!isMember(viewer)) {
      throw new ConvexError("Sign in with a verified @cam.ac.uk address to respond to a listing.")
    }

    const listing = await ctx.db.get("formalListings", args.listingId)
    if (!listing || listing.hidden || listing.status !== "open") {
      throw new ConvexError("This listing is no longer open.")
    }
    if (listing.authorUserId === userId) {
      throw new ConvexError("You cannot request a spot on your own listing.")
    }

    const requesterDisplayName = requireDisplayName(args.requesterDisplayName)
    const seatsRequested = requireSeats(args.seatsRequested, listing.seats)
    const message = args.message.trim()
    if (message.length > MAX_MESSAGE_LENGTH) {
      throw new ConvexError(`Message must be at most ${MAX_MESSAGE_LENGTH} characters.`)
    }

    const existing = await ctx.db
      .query("formalListingRequests")
      .withIndex("by_listing_and_requester", (q) =>
        q.eq("listingId", args.listingId).eq("requesterUserId", userId),
      )
      .unique()
    if (existing) {
      throw new ConvexError("You have already responded to this listing.")
    }

    const now = Date.now()
    return await ctx.db.insert("formalListingRequests", {
      listingId: args.listingId,
      requesterUserId: userId,
      requesterDisplayName,
      seatsRequested,
      message,
      status: "pending",
      createdAt: now,
      updatedAt: now,
    })
  },
})

/** Author accepts or declines a pending request. Accepting schedules a Resend intro email. */
export const respondRequest = mutation({
  args: {
    requestId: v.id("formalListingRequests"),
    decision: v.union(v.literal("accept"), v.literal("decline")),
  },
  returns: v.null(),
  handler: async (ctx, args) => {
    const userId = await requireUserId(ctx)
    const req = await ctx.db.get("formalListingRequests", args.requestId)
    if (!req) throw new ConvexError("Request not found.")
    const listing = await ctx.db.get("formalListings", req.listingId)
    if (!listing || listing.authorUserId !== userId) {
      throw new ConvexError("Only the listing author can respond to requests.")
    }
    if (req.status !== "pending") {
      throw new ConvexError("This request has already been handled.")
    }

    const now = Date.now()
    if (args.decision === "accept") {
      if (listing.status !== "open" || listing.hidden || listing.formalDate < londonIsoDate(now)) {
        throw new ConvexError("This listing is no longer open.")
      }
      const existingReqs = await ctx.db
        .query("formalListingRequests")
        .withIndex("by_listing", (q) => q.eq("listingId", listing._id))
        .collect()
      const alreadyAccepted = existingReqs
        .filter((r) => r.status === "accepted")
        .reduce((sum, r) => sum + r.seatsRequested, 0)
      if (alreadyAccepted + req.seatsRequested > listing.seats) {
        throw new ConvexError("There are not enough remaining seats for this request.")
      }
    }

    const nextStatus = args.decision === "accept" ? "accepted" : "declined"
    await ctx.db.patch("formalListingRequests", req._id, {
      status: nextStatus,
      updatedAt: now,
    })

    if (args.decision === "accept") {
      const allReqs = await ctx.db
        .query("formalListingRequests")
        .withIndex("by_listing", (q) => q.eq("listingId", listing._id))
        .collect()
      const acceptedSeats = allReqs
        .filter((r) => r.status === "accepted")
        .reduce((sum, r) => sum + r.seatsRequested, 0)
      if (acceptedSeats >= listing.seats && listing.status === "open") {
        await ctx.db.patch("formalListings", listing._id, {
          status: "filled",
          updatedAt: now,
        })
      }

      const [authorEmail, requesterEmail] = await Promise.all([
        userEmail(ctx, listing.authorUserId),
        userEmail(ctx, req.requesterUserId),
      ])
      if (authorEmail && requesterEmail) {
        await ctx.scheduler.runAfter(0, internal.formalSwaps.sendMatchEmail, {
          authorEmail,
          requesterEmail,
          authorDisplayName: listing.authorDisplayName,
          requesterDisplayName: req.requesterDisplayName,
          collegeShortName: COLLEGE_NAME_BY_KEY.get(listing.collegeKey) ?? listing.collegeKey,
          formalDate: listing.formalDate,
          kind: listing.kind,
        })
      }
    }
    return null
  },
})

/** Report a listing for scalping or misuse. Auto-hides at 2 distinct reports. */
export const report = mutation({
  args: {
    listingId: v.id("formalListings"),
    reason: v.string(),
  },
  returns: v.object({ hidden: v.boolean() }),
  handler: async (ctx, args) => {
    const userId = await requireUserId(ctx)
    const viewer = await getViewer(ctx)
    if (!isMember(viewer)) {
      throw new ConvexError("Sign in with a verified @cam.ac.uk address to report a listing.")
    }
    const listing = await ctx.db.get("formalListings", args.listingId)
    if (!listing) throw new ConvexError("Listing not found.")

    const reason = args.reason.trim()
    if (!reason || reason.length > MAX_MESSAGE_LENGTH) {
      throw new ConvexError(`Provide a short reason (1–${MAX_MESSAGE_LENGTH} characters).`)
    }

    const existing = await ctx.db
      .query("formalListingReports")
      .withIndex("by_listing_and_reporter", (q) =>
        q.eq("listingId", args.listingId).eq("reporterUserId", userId),
      )
      .unique()
    if (existing) {
      return { hidden: listing.hidden }
    }

    const now = Date.now()
    await ctx.db.insert("formalListingReports", {
      listingId: args.listingId,
      reporterUserId: userId,
      reason,
      createdAt: now,
    })
    const nextCount = listing.reportCount + 1
    const hidden = listing.hidden || nextCount >= REPORT_HIDE_THRESHOLD
    await ctx.db.patch("formalListings", listing._id, {
      reportCount: nextCount,
      hidden,
      updatedAt: now,
    })
    return { hidden }
  },
})

/** Sends an intro email to both matched @cam.ac.uk members via Resend (no-op if unset). */
export const sendMatchEmail = internalAction({
  args: {
    authorEmail: v.string(),
    requesterEmail: v.string(),
    authorDisplayName: v.string(),
    requesterDisplayName: v.string(),
    collegeShortName: v.string(),
    formalDate: v.string(),
    kind: v.union(v.literal("hosting"), v.literal("seeking")),
  },
  returns: v.object({ sent: v.boolean() }),
  handler: async (_ctx, args) => {
    const apiKey = process.env.RESEND_API_KEY?.trim()
    const from = process.env.RESEND_FROM?.trim()
    if (!apiKey || !from) return { sent: false }

    const origin = siteOrigin()
    const subject = `Formal match at ${args.collegeShortName} (${args.formalDate}) · CAMsocs`
    const text = [
      `Your formal ${args.kind === "hosting" ? "guest spot" : "swap"} at ${args.collegeShortName} on ${args.formalDate} has been matched on CAMsocs:`,
      "",
      `- ${args.authorDisplayName}: ${args.authorEmail}`,
      `- ${args.requesterDisplayName}: ${args.requesterEmail}`,
      "",
      "Reply to each other directly to confirm dietary needs, dress code, face-value cost, and booking through the college's official portal.",
      `Manage your listings at ${origin}/formals/swaps.`,
      "CAMsocs is unofficial and does not handle payments or college bookings.",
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
          to: [args.authorEmail, args.requesterEmail],
          subject,
          text,
        }),
        signal: AbortSignal.timeout(EMAIL_TIMEOUT_MS),
      })
      if (!response.ok) {
        console.error(`formalSwaps.sendMatchEmail: Resend HTTP ${response.status}`)
        return { sent: false }
      }
      return { sent: true }
    } catch (error) {
      console.error(
        `formalSwaps.sendMatchEmail: failed (${error instanceof Error ? error.name : "unknown"})`,
      )
      return { sent: false }
    }
  },
})

/** Daily retention purge (R17): deletes listings >30 days past `formalDate` and their child rows. */
export const purgeExpired = internalMutation({
  args: { now: v.optional(v.number()) },
  returns: v.object({ deletedListings: v.number() }),
  handler: async (ctx, args) => {
    const cutoff = addDays(londonIsoDate(args.now ?? Date.now()), -RETENTION_DAYS)
    const stale = await ctx.db
      .query("formalListings")
      .withIndex("by_date", (q) => q.lt("formalDate", cutoff))
      .take(200)

    for (const listing of stale) {
      const [reqs, reports] = await Promise.all([
        ctx.db
          .query("formalListingRequests")
          .withIndex("by_listing", (q) => q.eq("listingId", listing._id))
          .collect(),
        ctx.db
          .query("formalListingReports")
          .withIndex("by_listing", (q) => q.eq("listingId", listing._id))
          .collect(),
      ])
      for (const req of reqs) await ctx.db.delete("formalListingRequests", req._id)
      for (const rep of reports) await ctx.db.delete("formalListingReports", rep._id)
      await ctx.db.delete("formalListings", listing._id)
    }

    return { deletedListings: stale.length }
  },
})
