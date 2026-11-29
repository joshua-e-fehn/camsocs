import { type Infer, v } from "convex/values"
import { addressesIn } from "../../lib/inbound-email"
import { INBOUND_EXTRACTION_STATUSES } from "../../lib/vocab"
import type { Doc } from "../_generated/dataModel"
import { internalMutation, internalQuery } from "../_generated/server"
import { assertBatchSize, MAX_BATCH, pageLimit } from "../lib/ingest"
import { literalUnion } from "../lib/validators"
import { inboundAttachmentValidator } from "../schema"
import { reresolveEntity } from "./claims"

/**
 * The mailing-list inbox (source-research §16). Raw mail is personal data:
 * every function here is internal, reached only through the inbound webhook's
 * secret or the pipeline key, and nothing public reads `inboundEmails`.
 *
 * The webhook's side (`POST /api/inbound/email`, convex/http.ts):
 *
 *  - `hasMessage` — dedupe before fetching a body from the provider;
 *  - `receive` — store one mail as `pending` (idempotent by `messageId`), with
 *    its `Auto-Submitted` / `Precedence` keywords.
 *
 * The pipeline's side:
 *
 *  - `POST /api/pipeline/inbound/pending` — the oldest `pending` mails, for
 *    extraction, passing over any retried in the last `RETRY_AFTER_MS`;
 *  - `POST /api/pipeline/inbound/file` — one stored attachment of a mail
 *    (`fileOf` checks it belongs to that mail);
 *  - `POST /api/pipeline/inbound/mark` — record each mail's outcome and the
 *    event keys extracted from it, or (`retry`) one failed attempt;
 *  - `POST /api/pipeline/inbound/summary` — counts only, a page of rows a
 *    call (`summaryPage`): the queue's state for `camsocs` and the VPS monitor.
 *
 * Internal only, no route (run from the Convex dashboard or `bunx convex run`):
 *
 *  - `requeueFailed` — put `failed` mail back to `pending`;
 *  - `correctRobotActivity` — set aside the `lastActiveAt` claims list-robot
 *    mail made (ENG-284), dry run unless `apply: true`.
 *
 * **Retries (ENG-284).** A mail whose extraction failed in transport (the LLM
 * or Convex did not answer) is marked `retry`: its `attempts` go up and
 * `lastAttemptAt` is stamped, and `pending` leaves it out for six hours, so a
 * mail that always fails cannot hold the oldest-first queue. The third attempt
 * makes it `failed` ("gave up after 3 attempts: <exception class>"). Failed
 * mail is never retried on its own; `requeueFailed` does that.
 */

/** How long `pending` passes over a mail after a failed attempt. */
export const RETRY_AFTER_MS = 6 * 60 * 60 * 1000
/** The attempt that gives up: the mail becomes `failed`. */
export const MAX_ATTEMPTS = 3
/** A second `retry` of the same mail within this window is the same attempt
 * posted twice (a transport retry of `inbound/mark`), so it is `unchanged`. */
export const RETRY_DEDUPE_MS = 10 * 60 * 1000
/** Pending rows `pending` reads at most to fill a page past retried ones
 * (whole rows: kept small, as `SUMMARY_PAGE`). */
const PENDING_SCAN = 150
/** A retry's note is an exception class name, nothing more. */
const MAX_RETRY_NOTE = 200

export const pendingMailValidator = v.object({
  messageId: v.string(),
  receivedAt: v.number(),
  from: v.string(),
  listId: v.optional(v.string()),
  listName: v.optional(v.string()),
  subject: v.string(),
  text: v.string(),
  htmlStorageId: v.optional(v.id("_storage")),
  attachments: v.array(inboundAttachmentValidator),
  orgKey: v.optional(v.string()),
  senderVerified: v.boolean(),
  autoSubmitted: v.optional(v.string()),
  precedence: v.optional(v.string()),
  attempts: v.optional(v.number()),
})

/** Whether `pending` should pass over this row now (retried recently). */
export function coolingDown(row: { lastAttemptAt?: number }, now: number): boolean {
  return row.lastAttemptAt !== undefined && now - row.lastAttemptAt < RETRY_AFTER_MS
}

export const pending = internalQuery({
  args: { limit: v.optional(v.number()) },
  returns: v.array(pendingMailValidator),
  handler: async (ctx, args) => {
    const limit = pageLimit(args.limit, 50)
    const now = Date.now()
    const rows: Doc<"inboundEmails">[] = []
    let scanned = 0
    for await (const row of ctx.db
      .query("inboundEmails")
      .withIndex("by_extraction_receivedAt", (q) => q.eq("extraction", "pending"))
      .order("asc")) {
      if (++scanned > PENDING_SCAN) break
      if (coolingDown(row, now)) continue
      rows.push(row)
      if (rows.length >= limit) break
    }
    return rows.map((row) => ({
      messageId: row.messageId,
      receivedAt: row.receivedAt,
      from: row.from,
      listId: row.listId,
      listName: row.listName,
      subject: row.subject,
      text: row.text,
      htmlStorageId: row.htmlStorageId,
      attachments: row.attachments,
      orgKey: row.orgKey,
      senderVerified: row.senderVerified === true,
      autoSubmitted: row.autoSubmitted,
      precedence: row.precedence,
      attempts: row.attempts,
    }))
  },
})

/** A retry's note reduced to what it may hold: the leading identifier (an
 * exception class such as `httpx.ReadTimeout`), at most 200 characters.
 * Anything else — a message that might quote the mail — becomes `error`. */
export function retryReason(note: string | undefined): string {
  const match = /^[A-Za-z_][A-Za-z0-9_.]*/.exec((note ?? "").trim())
  return match ? match[0].slice(0, MAX_RETRY_NOTE) : "error"
}

export const markOutcomeValidator = v.union(
  literalUnion(INBOUND_EXTRACTION_STATUSES),
  v.literal("retry"),
)

export const mark = internalMutation({
  args: {
    items: v.array(
      v.object({
        messageId: v.string(),
        extraction: markOutcomeValidator,
        extractedEventKeys: v.optional(v.array(v.string())),
        orgKey: v.optional(v.string()),
        note: v.optional(v.string()),
      }),
    ),
  },
  returns: v.object({
    inserted: v.number(),
    updated: v.number(),
    unchanged: v.number(),
    missing: v.array(v.string()),
  }),
  handler: async (ctx, args) => {
    assertBatchSize(args.items.length, "inbound marks")
    const now = Date.now()
    const result = { inserted: 0, updated: 0, unchanged: 0, missing: [] as string[] }
    for (const item of args.items) {
      const row = await ctx.db
        .query("inboundEmails")
        .withIndex("by_messageId", (q) => q.eq("messageId", item.messageId))
        .unique()
      if (!row) {
        result.missing.push(item.messageId)
        continue
      }
      if (item.extraction === "retry") {
        // Only a pending mail is retried; the same attempt posted twice
        // counts once.
        const repeated =
          row.lastAttemptAt !== undefined && now - row.lastAttemptAt < RETRY_DEDUPE_MS
        if (row.extraction !== "pending" || repeated) {
          result.unchanged++
          continue
        }
        const attempts = (row.attempts ?? 0) + 1
        const giveUp = attempts >= MAX_ATTEMPTS
        await ctx.db.patch("inboundEmails", row._id, {
          attempts,
          lastAttemptAt: now,
          ...(giveUp
            ? {
                extraction: "failed" as const,
                extractionNote: `gave up after ${MAX_ATTEMPTS} attempts: ${retryReason(item.note)}`,
              }
            : {}),
          updatedAt: now,
        })
        result.updated++
        continue
      }
      await ctx.db.patch("inboundEmails", row._id, {
        extraction: item.extraction,
        extractedEventKeys: item.extractedEventKeys ?? row.extractedEventKeys,
        orgKey: item.orgKey ?? row.orgKey,
        extractionNote: item.note?.slice(0, 2_000),
        updatedAt: now,
      })
      result.updated++
    }
    return result
  },
})

/**
 * Puts `failed` mail back in the queue: `pending`, attempts and note cleared.
 * With `messageIds`, those mails (at most `MAX_BATCH`; others are reported in
 * `notFailed` / `missing`); without, up to `MAX_BATCH` failed mails, oldest
 * first — run again while `requeued` equals the batch. Internal: no route.
 *
 *     bunx convex run ingest/inbound:requeueFailed '{}'
 *     bunx convex run ingest/inbound:requeueFailed '{"messageIds": ["<id@host>"]}'
 */
export const requeueFailed = internalMutation({
  args: { messageIds: v.optional(v.array(v.string())) },
  returns: v.object({
    requeued: v.number(),
    notFailed: v.number(),
    missing: v.number(),
  }),
  handler: async (ctx, args) => {
    const now = Date.now()
    const result = { requeued: 0, notFailed: 0, missing: 0 }
    let rows: Doc<"inboundEmails">[]
    if (args.messageIds) {
      assertBatchSize(args.messageIds.length, "message ids")
      rows = []
      for (const messageId of args.messageIds) {
        const row = await ctx.db
          .query("inboundEmails")
          .withIndex("by_messageId", (q) => q.eq("messageId", messageId))
          .unique()
        if (!row) result.missing++
        else if (row.extraction !== "failed") result.notFailed++
        else rows.push(row)
      }
    } else {
      rows = await ctx.db
        .query("inboundEmails")
        .withIndex("by_extraction_receivedAt", (q) => q.eq("extraction", "failed"))
        .order("asc")
        .take(MAX_BATCH)
    }
    for (const row of rows) {
      await ctx.db.patch("inboundEmails", row._id, {
        extraction: "pending",
        attempts: undefined,
        lastAttemptAt: undefined,
        extractionNote: undefined,
        updatedAt: now,
      })
      result.requeued++
    }
    return result
  },
})

// --- the queue's summary (counts only) -------------------------------------------------

/** Note categories, from the prefixes the pipeline's `inbox` stage and this
 * module write, in the order they are tried (a note joins several with "; ").
 * `none`: no note; `other`: none of these. */
export const NOTE_CATEGORIES = [
  "gave up",
  "robot mail",
  "not list mail",
  "talks.cam announcement",
  "sender not verified",
  "no known organisation",
  "no events",
  "other",
  "none",
] as const
export type NoteCategory = (typeof NOTE_CATEGORIES)[number]

export function noteCategory(note: string | undefined): NoteCategory {
  if (!note?.trim()) return "none"
  const lower = note.toLowerCase()
  for (const category of NOTE_CATEGORIES) {
    if (category === "other" || category === "none") continue
    if (lower.includes(category)) return category
  }
  return "other"
}

/** Days of receipt the summary counts per day. */
export const SUMMARY_DAYS = 14
const DAY_MS = 24 * 60 * 60 * 1000
/** Rows per summary page: whole rows are read (bodies included, up to
 * `INBOUND_LIMITS.maxTextChars` each), so a page stays far inside Convex's
 * per-function read limit. */
const SUMMARY_PAGE = 25

/** Whether a row carries a robot header as the pipeline judges it
 * (`sources/inbox.py` `robot_reason`): an `Auto-Submitted` other than `no`,
 * or a `Precedence` of `junk` / `auto_reply` — `bulk` and `list` are every
 * list mail's. */
export function robotHeaderSet(row: { autoSubmitted?: string; precedence?: string }): boolean {
  const auto = row.autoSubmitted?.trim().toLowerCase()
  if (auto && auto !== "no") return true
  const precedence = row.precedence?.trim().toLowerCase()
  return precedence === "junk" || precedence === "auto_reply"
}

const countPair = v.object({ yes: v.number(), no: v.number() })
const dayCounts = v.object({
  day: v.string(),
  received: v.number(),
  pending: v.number(),
  done: v.number(),
  failed: v.number(),
  skipped: v.number(),
})

/**
 * One page of the queue's counts (`POST /api/pipeline/inbound/summary`; the
 * pipeline's `ConvexLoader.inbound_summary` follows the cursor and adds the
 * pages up). Never a subject, sender, body, list name or message id: only
 * counts, the oldest pending mail's receipt time and UTC receipt days.
 */
export const summaryPage = internalQuery({
  args: { cursor: v.optional(v.union(v.string(), v.null())) },
  returns: v.object({
    rows: v.number(),
    byExtraction: v.object({
      pending: v.number(),
      done: v.number(),
      failed: v.number(),
      skipped: v.number(),
    }),
    byNote: v.array(v.object({ category: v.string(), count: v.number() })),
    senderVerified: countPair,
    hasListId: countPair,
    hasOrgKey: countPair,
    robotHeader: countPair,
    /** Pending mails with at least one failed attempt, and those of them
     * `pending` is passing over now. */
    retrying: v.number(),
    coolingDown: v.number(),
    oldestPendingReceivedAt: v.union(v.number(), v.null()),
    /** The oldest pending mail with no failed attempt: the monitor judges
     * the queue's age on it, and a retrying mail when it gives up. */
    oldestFreshPendingReceivedAt: v.union(v.number(), v.null()),
    days: v.array(dayCounts),
    isDone: v.boolean(),
    continueCursor: v.string(),
  }),
  handler: async (ctx, args) => {
    const now = Date.now()
    const since = now - SUMMARY_DAYS * DAY_MS
    const page = await ctx.db
      .query("inboundEmails")
      .paginate({ numItems: SUMMARY_PAGE, cursor: args.cursor ?? null })
    const byExtraction = { pending: 0, done: 0, failed: 0, skipped: 0 }
    const byNote = new Map<string, number>()
    const pair = () => ({ yes: 0, no: 0 })
    const senderVerified = pair()
    const hasListId = pair()
    const hasOrgKey = pair()
    const robotHeader = pair()
    let retrying = 0
    let cooling = 0
    let oldestPending: number | null = null
    let oldestFresh: number | null = null
    const days = new Map<string, Infer<typeof dayCounts>>()
    for (const row of page.page) {
      byExtraction[row.extraction]++
      const category = noteCategory(row.extractionNote)
      byNote.set(category, (byNote.get(category) ?? 0) + 1)
      senderVerified[row.senderVerified === true ? "yes" : "no"]++
      hasListId[row.listId ? "yes" : "no"]++
      hasOrgKey[row.orgKey ? "yes" : "no"]++
      robotHeader[robotHeaderSet(row) ? "yes" : "no"]++
      if (row.extraction === "pending") {
        if ((row.attempts ?? 0) > 0) retrying++
        if (coolingDown(row, now)) cooling++
        if (oldestPending === null || row.receivedAt < oldestPending) oldestPending = row.receivedAt
        if ((row.attempts ?? 0) === 0 && (oldestFresh === null || row.receivedAt < oldestFresh)) {
          oldestFresh = row.receivedAt
        }
      }
      if (row.receivedAt >= since) {
        const day = new Date(row.receivedAt).toISOString().slice(0, 10)
        const counts = days.get(day) ?? {
          day,
          received: 0,
          pending: 0,
          done: 0,
          failed: 0,
          skipped: 0,
        }
        counts.received++
        counts[row.extraction]++
        days.set(day, counts)
      }
    }
    return {
      rows: page.page.length,
      byExtraction,
      byNote: NOTE_CATEGORIES.filter((category) => byNote.has(category)).map((category) => ({
        category,
        count: byNote.get(category) ?? 0,
      })),
      senderVerified,
      hasListId,
      hasOrgKey,
      robotHeader,
      retrying,
      coolingDown: cooling,
      oldestPendingReceivedAt: oldestPending,
      oldestFreshPendingReceivedAt: oldestFresh,
      days: [...days.values()].sort((a, b) => a.day.localeCompare(b.day)),
      isDone: page.isDone,
      continueCursor: page.continueCursor,
    }
  },
})

// --- one-off: activity claimed by list-robot mail (ENG-284) ------------------------------

/** List-robot senders, kept equal to the pipeline's (`resolve/lookup.py`
 * `ROBOT_SUFFIXES`, `sources/inbox.py` `ROBOT_LOCAL_PARTS`,
 * `ROBOT_LIST_HOSTS`, `robot_sender`): Sympa's reserved robot suffixes of a
 * list's address and Sympa's VERP `bounce+…@`, on a list host only (a
 * society's `news-editor@society.org` is a person), and the list server's
 * own robots on any host. */
const ROBOT_SUFFIXES = [
  "-request",
  "-owner",
  "-editor",
  "-bounces",
  "-subscribe",
  "-unsubscribe",
] as const
const ROBOT_LOCAL_PARTS = ["sympa", "listmaster", "mailer-daemon"] as const
const ROBOT_LIST_HOSTS = ["lists.cam.ac.uk", "lists.srcf.net"] as const

/**
 * Whether a stored `From` names a list robot. Null when it cannot be told:
 * the retention job blanked the sender (R4), or no address is in it.
 */
export function robotSender(from: string): boolean | null {
  // The first address, as the pipeline's `parse_sender` reads it.
  const address = addressesIn(from)[0]
  if (!address) return null
  const at = address.lastIndexOf("@")
  const local = address.slice(0, at).toLowerCase()
  const host = address.slice(at + 1).toLowerCase()
  // A `+tag` (Sympa's VERP `bounce+soc-x==…@`, Mailman's `soc-x-bounces+…@`)
  // is not part of the robot's name.
  const name = local.split("+")[0]
  if ((ROBOT_LOCAL_PARTS as readonly string[]).includes(name)) return true
  if (!(ROBOT_LIST_HOSTS as readonly string[]).includes(host)) return false
  if (name === "bounce" && local.includes("+")) return true
  return ROBOT_SUFFIXES.some((suffix) => name.endsWith(suffix))
}

const LIVE = ["accepted", "proposed"] as const
/** Mails a correction call reads (whole rows, as `SUMMARY_PAGE`). */
const CORRECTION_PAGE = 25

/**
 * Sets aside the `lastActiveAt` claims that list-robot mail made: the `inbox`
 * stage claims a mail's receipt as its organisation's activity
 * (`stages/inbox.py` `_activity`, `sourceUrl: inbound:<messageId>`), and
 * Sympa's welcome and confirmation mail after the mass subscription counted
 * as activity of the listings it was attributed to.
 *
 * Narrow on purpose: a claim is touched only when the mail it cites still has
 * its row, the row names the organisation (`orgKey`, which `inbound/mark`
 * stores with the activity), and its stored `From` is a robot address
 * (`robotSender`). Mail the retention job reduced to a stub has no sender and
 * is counted under `unknownSender`, not judged.
 *
 * Dry run by default: counts only. With `apply: true` each such claim becomes
 * `rejected` (a re-post of the same observation keeps it rejected,
 * ingest/claims.ts `appendClaim`) and the organisation's `lastActiveAt` is
 * re-resolved from its remaining claims and events (`reresolveEntity`, the
 * same path a suppression takes). A page of mail a call; pass
 * `continueCursor` back until `isDone`.
 *
 *     bunx convex run ingest/inbound:correctRobotActivity '{}'
 *     bunx convex run ingest/inbound:correctRobotActivity '{"apply": true}'
 */
export const correctRobotActivity = internalMutation({
  args: {
    apply: v.optional(v.boolean()),
    cursor: v.optional(v.union(v.string(), v.null())),
  },
  returns: v.object({
    apply: v.boolean(),
    mailsScanned: v.number(),
    robotMails: v.number(),
    robotMailsWithoutOrg: v.number(),
    unknownSender: v.number(),
    claimsFound: v.number(),
    claimsRejected: v.number(),
    orgsRecomputed: v.number(),
    isDone: v.boolean(),
    continueCursor: v.string(),
  }),
  handler: async (ctx, args) => {
    const apply = args.apply === true
    const page = await ctx.db
      .query("inboundEmails")
      .paginate({ numItems: CORRECTION_PAGE, cursor: args.cursor ?? null })
    const out = {
      apply,
      mailsScanned: page.page.length,
      robotMails: 0,
      robotMailsWithoutOrg: 0,
      unknownSender: 0,
      claimsFound: 0,
      claimsRejected: 0,
      orgsRecomputed: 0,
    }
    const touched = new Set<string>()
    for (const mail of page.page) {
      const robot = robotSender(mail.from)
      if (robot === null) {
        out.unknownSender++
        continue
      }
      if (!robot) continue
      out.robotMails++
      if (!mail.orgKey) {
        out.robotMailsWithoutOrg++
        continue
      }
      const sourceUrl = `inbound:${mail.messageId}`
      for (const reviewStatus of LIVE) {
        const claims = await ctx.db
          .query("fieldClaims")
          .withIndex("by_entity_field", (q) =>
            q
              .eq("entityType", "organisation")
              .eq("entityKey", mail.orgKey as string)
              .eq("field", "lastActiveAt")
              .eq("reviewStatus", reviewStatus),
          )
          .take(500)
        for (const claim of claims) {
          if (claim.sourceUrl !== sourceUrl) continue
          out.claimsFound++
          if (!apply) continue
          await ctx.db.patch("fieldClaims", claim._id, { reviewStatus: "rejected" })
          out.claimsRejected++
          touched.add(mail.orgKey)
        }
      }
    }
    for (const orgKey of touched) {
      if (await reresolveEntity(ctx, "organisation", orgKey, ["lastActiveAt"])) {
        out.orgsRecomputed++
      }
    }
    return { ...out, isDone: page.isDone, continueCursor: page.continueCursor }
  },
})

// --- the webhook's side -------------------------------------------------------------

export const hasMessage = internalQuery({
  args: { messageId: v.string() },
  returns: v.boolean(),
  handler: async (ctx, args) => {
    const row = await ctx.db
      .query("inboundEmails")
      .withIndex("by_messageId", (q) => q.eq("messageId", args.messageId))
      .first()
    return row !== null
  },
})

/**
 * Stores one received mail as `pending`. Idempotent by `messageId`: a provider
 * retry, or the same list mail reaching us twice, is acknowledged and not
 * stored again (`stored: false`); the caller then deletes the files it
 * uploaded for the duplicate.
 */
export const receive = internalMutation({
  args: {
    messageId: v.string(),
    receivedAt: v.number(),
    from: v.string(),
    listId: v.optional(v.string()),
    listName: v.optional(v.string()),
    subject: v.string(),
    text: v.string(),
    htmlStorageId: v.optional(v.id("_storage")),
    attachments: v.array(inboundAttachmentValidator),
    senderVerified: v.optional(v.boolean()),
    autoSubmitted: v.optional(v.string()),
    precedence: v.optional(v.string()),
    note: v.optional(v.string()),
  },
  returns: v.object({ stored: v.boolean() }),
  handler: async (ctx, args) => {
    const existing = await ctx.db
      .query("inboundEmails")
      .withIndex("by_messageId", (q) => q.eq("messageId", args.messageId))
      .first()
    if (existing) return { stored: false }
    const now = Date.now()
    const { note, autoSubmitted, precedence, ...mail } = args
    await ctx.db.insert("inboundEmails", {
      ...mail,
      // Keywords only (lib/inbound-email.ts `robotHeader` normalises them).
      autoSubmitted: autoSubmitted?.slice(0, 40),
      precedence: precedence?.slice(0, 40),
      extraction: "pending",
      extractedEventKeys: [],
      extractionNote: note?.slice(0, 2_000),
      createdAt: now,
      updatedAt: now,
    })
    return { stored: true }
  },
})

// --- the pipeline's side: one stored file ---------------------------------------------

/**
 * The stored HTML body or attachment `storageId` of the mail `messageId`, or
 * null — so `/api/pipeline/inbound/file` serves only inbox files, never an
 * arbitrary storage id (logos and termcards have their own public URLs).
 */
export const fileOf = internalQuery({
  args: { messageId: v.string(), storageId: v.id("_storage") },
  returns: v.union(
    v.null(),
    v.object({ storageId: v.id("_storage"), filename: v.string(), contentType: v.string() }),
  ),
  handler: async (ctx, args) => {
    const row = await ctx.db
      .query("inboundEmails")
      .withIndex("by_messageId", (q) => q.eq("messageId", args.messageId))
      .first()
    if (!row) return null
    if (row.htmlStorageId === args.storageId) {
      return { storageId: args.storageId, filename: "body.html", contentType: "text/html" }
    }
    return row.attachments.find((item) => item.storageId === args.storageId) ?? null
  },
})
