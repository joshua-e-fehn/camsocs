import { describe, expect, test } from "bun:test"
import type { FunctionReturnType } from "convex/server"
import { internal } from "../_generated/api"
import type { Doc } from "../_generated/dataModel"
import { newTest, type TestConvex, withEnv } from "../lib/harness.testing"
import type { ClaimInput } from "./claims"
import {
  MAX_ATTEMPTS,
  noteCategory,
  RETRY_AFTER_MS,
  RETRY_DEDUPE_MS,
  retryReason,
  robotHeaderSet,
  robotSender,
} from "./inbound"

/**
 * The inbox queue (ENG-284): retries that cannot block the queue, requeueing
 * failed mail, the counts-only summary, robot headers on `pending`, and the
 * one-off correction of activity claimed by list-robot mail. Synthetic mail
 * only (campus `zz`-style names).
 */

const NOW = Date.now()
const HOUR = 60 * 60 * 1000
const DAY = 24 * HOUR
const ORG = "org-zz-test-society"

type MailRow = Omit<Doc<"inboundEmails">, "_id" | "_creationTime">

function mail(messageId: string, overrides: Partial<MailRow> = {}): MailRow {
  return {
    messageId,
    receivedAt: NOW - DAY,
    from: '"ZZ Test" <events@zz-test.example.org>',
    subject: "This week at ZZ",
    text: "Quiz on Wednesday.",
    attachments: [],
    extraction: "pending",
    extractedEventKeys: [],
    createdAt: NOW,
    updatedAt: NOW,
    ...overrides,
  }
}

async function insert(t: TestConvex, ...rows: MailRow[]) {
  await t.run(async (ctx) => {
    for (const row of rows) await ctx.db.insert("inboundEmails", row)
  })
}

async function row(t: TestConvex, messageId: string) {
  return await t.run(
    async (ctx) =>
      await ctx.db
        .query("inboundEmails")
        .withIndex("by_messageId", (q) => q.eq("messageId", messageId))
        .unique(),
  )
}

async function setLastAttempt(t: TestConvex, messageId: string, at: number) {
  await t.run(async (ctx) => {
    const found = await ctx.db
      .query("inboundEmails")
      .withIndex("by_messageId", (q) => q.eq("messageId", messageId))
      .unique()
    if (found) await ctx.db.patch("inboundEmails", found._id, { lastAttemptAt: at })
  })
}

const retry = (messageId: string, note = "httpx.ReadTimeout") => ({
  messageId,
  extraction: "retry" as const,
  note,
})

describe("retries", () => {
  test("retryReason keeps an exception class and nothing else", () => {
    expect(retryReason("httpx.ReadTimeout")).toBe("httpx.ReadTimeout")
    expect(retryReason("ConvexError: Subject was 'Quiz night'")).toBe("ConvexError")
    expect(retryReason("  'quoted' text")).toBe("error")
    expect(retryReason(undefined)).toBe("error")
    expect(retryReason("A".repeat(300))).toHaveLength(200)
  })

  test("a retried mail leaves the queue for six hours, so the next one is read", async () => {
    const t = newTest()
    await insert(
      t,
      mail("<a@x>", { receivedAt: NOW - 3 * DAY }),
      mail("<b@x>", { receivedAt: NOW - 2 * DAY }),
    )
    const result = await t.mutation(internal.ingest.inbound.mark, { items: [retry("<a@x>")] })
    expect(result).toMatchObject({ updated: 1, missing: [] })
    expect(await row(t, "<a@x>")).toMatchObject({ extraction: "pending", attempts: 1 })

    const first = await t.query(internal.ingest.inbound.pending, { limit: 1 })
    expect(first.map((m) => m.messageId)).toEqual(["<b@x>"])

    // Six hours on, it is the oldest again.
    await setLastAttempt(t, "<a@x>", NOW - RETRY_AFTER_MS - 1)
    const later = await t.query(internal.ingest.inbound.pending, { limit: 1 })
    expect(later.map((m) => m.messageId)).toEqual(["<a@x>"])
    expect(later[0].attempts).toBe(1)
  })

  test("the same retry posted twice counts once; a non-pending mail is not retried", async () => {
    const t = newTest()
    await insert(t, mail("<a@x>"), mail("<d@x>", { extraction: "done" }))
    await t.mutation(internal.ingest.inbound.mark, { items: [retry("<a@x>")] })
    const again = await t.mutation(internal.ingest.inbound.mark, {
      items: [retry("<a@x>"), retry("<d@x>"), retry("<gone@x>")],
    })
    expect(again).toMatchObject({ updated: 0, unchanged: 2, missing: ["<gone@x>"] })
    expect((await row(t, "<a@x>"))?.attempts).toBe(1)
    expect((await row(t, "<d@x>"))?.attempts).toBeUndefined()
  })

  test(`the ${MAX_ATTEMPTS}rd attempt gives up: failed, with the class only`, async () => {
    const t = newTest()
    await insert(t, mail("<a@x>"))
    for (let attempt = 1; attempt <= MAX_ATTEMPTS; attempt++) {
      await t.mutation(internal.ingest.inbound.mark, {
        items: [retry("<a@x>", "openai.APITimeoutError: body text")],
      })
      if (attempt < MAX_ATTEMPTS) {
        expect((await row(t, "<a@x>"))?.extraction).toBe("pending")
        await setLastAttempt(t, "<a@x>", NOW - RETRY_DEDUPE_MS - 1)
      }
    }
    expect(await row(t, "<a@x>")).toMatchObject({
      extraction: "failed",
      attempts: MAX_ATTEMPTS,
      extractionNote: `gave up after ${MAX_ATTEMPTS} attempts: openai.APITimeoutError`,
    })
  })

  test("old outcomes are unchanged", async () => {
    const t = newTest()
    await insert(t, mail("<a@x>"))
    await t.mutation(internal.ingest.inbound.mark, {
      items: [{ messageId: "<a@x>", extraction: "skipped", note: "no events" }],
    })
    expect(await row(t, "<a@x>")).toMatchObject({
      extraction: "skipped",
      extractionNote: "no events",
    })
  })
})

describe("requeueFailed", () => {
  test("puts failed mail back, by id or all of it", async () => {
    const t = newTest()
    await insert(
      t,
      mail("<f1@x>", {
        extraction: "failed",
        attempts: 3,
        lastAttemptAt: NOW,
        extractionNote: "x",
      }),
      mail("<f2@x>", { extraction: "failed" }),
      mail("<d@x>", { extraction: "done" }),
    )
    const some = await t.mutation(internal.ingest.inbound.requeueFailed, {
      messageIds: ["<f1@x>", "<d@x>", "<gone@x>"],
    })
    expect(some).toEqual({ requeued: 1, notFailed: 1, missing: 1 })
    const first = await row(t, "<f1@x>")
    expect(first).toMatchObject({ extraction: "pending" })
    expect(first?.attempts).toBeUndefined()
    expect(first?.lastAttemptAt).toBeUndefined()
    expect(first?.extractionNote).toBeUndefined()

    const rest = await t.mutation(internal.ingest.inbound.requeueFailed, {})
    expect(rest).toEqual({ requeued: 1, notFailed: 0, missing: 0 })
    expect((await row(t, "<f2@x>"))?.extraction).toBe("pending")
  })
})

describe("summary", () => {
  test("noteCategory reads the code-generated prefixes", () => {
    expect(noteCategory(undefined)).toBe("none")
    expect(noteCategory("cleaned 3 lines; no events")).toBe("no events")
    expect(noteCategory("not list mail")).toBe("not list mail")
    expect(noteCategory("talks.cam announcement: never read by the model (§6)")).toBe(
      "talks.cam announcement",
    )
    // A society mail with its talks.cam paragraphs cut is counted by its outcome.
    expect(noteCategory("sender: list soc-x; 2 talks.cam paragraphs removed; no events")).toBe(
      "no events",
    )
    expect(noteCategory("gave up after 3 attempts: X")).toBe("gave up")
    expect(noteCategory("robot mail (sender -request)")).toBe("robot mail")
    expect(noteCategory("LLM reply did not validate: …")).toBe("other")
  })

  test("counts only, over every page", async () => {
    const t = newTest()
    const rows: MailRow[] = []
    for (let i = 0; i < 130; i++) {
      rows.push(mail(`<s${i}@x>`, { extraction: "skipped", extractionNote: "no events" }))
    }
    rows.push(
      mail("<p@x>", {
        receivedAt: NOW - 3 * DAY,
        listId: "soc-zz.lists.cam.ac.uk",
        senderVerified: true,
        orgKey: ORG,
        autoSubmitted: "auto-generated",
        attempts: 1,
        lastAttemptAt: NOW,
      }),
      mail("<old@x>", { receivedAt: NOW - 40 * DAY, extraction: "done" }),
    )
    await insert(t, ...rows)

    let cursor: string | null = null
    type Page = FunctionReturnType<typeof internal.ingest.inbound.summaryPage>
    const pages: Page[] = []
    for (;;) {
      const page: Page = await t.query(internal.ingest.inbound.summaryPage, { cursor })
      pages.push(page)
      if (page.isDone) break
      cursor = page.continueCursor
    }
    expect(pages.length).toBeGreaterThan(1)
    const sum = (pick: (p: Page) => number) => pages.reduce((total, page) => total + pick(page), 0)
    expect(sum((p) => p.rows)).toBe(132)
    expect(sum((p) => p.byExtraction.skipped)).toBe(130)
    expect(sum((p) => p.byExtraction.pending)).toBe(1)
    expect(sum((p) => p.hasListId.yes)).toBe(1)
    expect(sum((p) => p.senderVerified.no)).toBe(131)
    expect(sum((p) => p.robotHeader.yes)).toBe(1)
    expect(sum((p) => p.retrying)).toBe(1)
    expect(sum((p) => p.coolingDown)).toBe(1)
    const noEvents = pages.flatMap((p) => p.byNote).filter((n) => n.category === "no events")
    expect(noEvents.reduce((total, n) => total + n.count, 0)).toBe(130)
    const oldest = pages.map((p) => p.oldestPendingReceivedAt).filter((at) => at !== null)
    expect(oldest).toEqual([NOW - 3 * DAY])
    // It has a failed attempt: no fresh pending mail, its age is left to `failed`.
    expect(pages.every((p) => p.oldestFreshPendingReceivedAt === null)).toBe(true)
    // The 40-day-old mail is outside the 14 days.
    expect(sum((p) => p.days.reduce((total, d) => total + d.received, 0))).toBe(131)
    // Nothing that identifies a mail.
    const text = JSON.stringify(pages)
    for (const secret of ["zz-test.example.org", "This week", "soc-zz", "<p@x>", ORG]) {
      expect(text).not.toContain(secret)
    }
  })

  test("the pipeline reads it through POST /api/pipeline/inbound/summary", async () => {
    const key = "test-pipeline-key-0123456789"
    await withEnv({ PIPELINE_API_KEY: key }, async () => {
      const t = newTest()
      await insert(t, mail("<p@x>"))
      const response = await t.fetch("/api/pipeline/inbound/summary", {
        method: "POST",
        headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
        body: JSON.stringify({}),
      })
      expect(response.status).toBe(200)
      const body = (await response.json()) as { byExtraction: { pending: number } }
      expect(body.byExtraction.pending).toBe(1)
    })
  })
})

describe("pending carries the robot headers", () => {
  test("autoSubmitted and precedence pass through", async () => {
    const t = newTest()
    await insert(t, mail("<r@x>", { autoSubmitted: "auto-replied", precedence: "bulk" }))
    const [found] = await t.query(internal.ingest.inbound.pending, {})
    expect(found).toMatchObject({ autoSubmitted: "auto-replied", precedence: "bulk" })
  })
})

describe("correctRobotActivity", () => {
  test("robotSender knows Sympa's addresses", () => {
    expect(robotSender('"ZZ" <soc-zz-request@lists.cam.ac.uk>')).toBe(true)
    expect(robotSender("soc-zz-owner@lists.cam.ac.uk")).toBe(true)
    expect(robotSender("soc-zz-editor@lists.cam.ac.uk")).toBe(true)
    expect(robotSender("soc-zz-bounces@lists.cam.ac.uk")).toBe(true)
    expect(robotSender("Sympa <sympa@lists.cam.ac.uk>")).toBe(true)
    expect(robotSender("soc-zz-bounces+abc=zz.example.org@lists.cam.ac.uk")).toBe(true)
    expect(robotSender("soc-zz-unsubscribe@lists.cam.ac.uk")).toBe(true)
    expect(robotSender("MAILER-DAEMON@zz-test.example.org")).toBe(true)
    expect(robotSender('"ZZ Test" <events@zz-test.example.org>')).toBe(false)
    expect(robotSender("bounce+soc-zz==ab123==cam.ac.uk@lists.cam.ac.uk")).toBe(true)
    expect(robotSender("soc-zz-bounces@lists.srcf.net")).toBe(true)
    expect(robotSender("")).toBeNull()
  })

  test("robotSender takes robot suffixes on a list host only, and the first address", () => {
    expect(robotSender("ZZ Paper <features-editor@zz-paper.example.org>")).toBe(false)
    expect(robotSender("events-owner@zz-test.example.org")).toBe(false)
    expect(robotSender("membership-request@zz-test.example.org")).toBe(false)
    expect(robotSender("newsletter-subscribe@zz-test.example.org")).toBe(false)
    expect(robotSender("events@zz-test.example.org, soc-zz-request@lists.cam.ac.uk")).toBe(false)
  })

  test("robotHeaderSet counts what the pipeline counts", () => {
    expect(robotHeaderSet({ autoSubmitted: "auto-replied" })).toBe(true)
    expect(robotHeaderSet({ autoSubmitted: "no", precedence: "bulk" })).toBe(false)
    expect(robotHeaderSet({ precedence: "list" })).toBe(false)
    expect(robotHeaderSet({ precedence: "junk" })).toBe(true)
    expect(robotHeaderSet({ precedence: "auto_reply" })).toBe(true)
    expect(robotHeaderSet({})).toBe(false)
  })

  function activity(messageId: string, at: number): ClaimInput {
    return {
      entityType: "organisation",
      entityKey: ORG,
      field: "lastActiveAt",
      value: at,
      evidence: "primary",
      method: "parser",
      extractor: "inbox.received",
      sourceKey: messageId,
      sourceUrl: `inbound:${messageId}`,
      sourceType: "mailing_list_email",
      retrievedAt: at,
    }
  }

  test("dry run counts; apply rejects the robot's claim and lastActiveAt falls back", async () => {
    const t = newTest()
    const robotAt = NOW - 2 * DAY
    const realAt = NOW - 20 * DAY
    await t.mutation(internal.ingest.claims.ingest, {
      runKey: "run-1",
      claims: [
        {
          entityType: "organisation",
          entityKey: ORG,
          field: "name",
          value: "ZZ Test Society",
          evidence: "primary",
          method: "parser",
          extractor: "test-rule",
          sourceKey: "src-site",
          sourceUrl: "https://zz-test.example.org/",
          sourceType: "society_website",
          retrievedAt: NOW - HOUR,
        },
        activity("<welcome@x>", robotAt),
        activity("<news@x>", realAt),
      ],
    })
    await insert(
      t,
      mail("<welcome@x>", {
        from: "soc-zz-request@lists.cam.ac.uk",
        orgKey: ORG,
        extraction: "skipped",
      }),
      mail("<news@x>", { orgKey: ORG, extraction: "done" }),
      mail("<stub@x>", { from: "", extraction: "done" }),
      mail("<orphan@x>", { from: "sympa@lists.cam.ac.uk", extraction: "skipped" }),
    )
    const lastActive = async () =>
      await t.run(
        async (ctx) =>
          (
            await ctx.db
              .query("organisations")
              .withIndex("by_key", (q) => q.eq("key", ORG))
              .unique()
          )?.lastActiveAt,
      )
    expect(await lastActive()).toBe(robotAt)

    const dry = await t.mutation(internal.ingest.inbound.correctRobotActivity, {})
    expect(dry).toMatchObject({
      apply: false,
      mailsScanned: 4,
      robotMails: 2,
      robotMailsWithoutOrg: 1,
      unknownSender: 1,
      claimsFound: 1,
      claimsRejected: 0,
      orgsRecomputed: 0,
      isDone: true,
    })
    expect(await lastActive()).toBe(robotAt)

    const applied = await t.mutation(internal.ingest.inbound.correctRobotActivity, { apply: true })
    expect(applied).toMatchObject({ claimsFound: 1, claimsRejected: 1, orgsRecomputed: 1 })
    expect(await lastActive()).toBe(realAt)

    // A re-post of the same observation keeps it rejected; a second run finds nothing.
    await t.mutation(internal.ingest.claims.ingest, {
      runKey: "run-2",
      claims: [activity("<welcome@x>", robotAt)],
    })
    expect(await lastActive()).toBe(realAt)
    const again = await t.mutation(internal.ingest.inbound.correctRobotActivity, { apply: true })
    expect(again).toMatchObject({ claimsFound: 0, claimsRejected: 0 })
  })
})
