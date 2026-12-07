import { describe, expect, test } from "bun:test"
import { api, internal } from "./_generated/api"
import { newTest, signedInAs, type TestConvex } from "./lib/harness.testing"

const KINGS = "org-kings-college"
const TRINITY = "org-trinity-college"
const NOW = Date.UTC(2026, 10, 10, 12, 0)
const NEXT_WEEK = Date.UTC(2026, 10, 17, 19, 30)

async function as(t: TestConvex, email: string, emailVerified = true) {
  return (await signedInAs(t, email, { emailVerified })) as unknown as TestConvex
}

async function seedSocietyFormal(
  t: TestConvex,
  overrides: {
    key: string
    title: string
    venueText?: string
    bookingUrl?: string
    cancelled?: boolean
  },
) {
  await t.run(async (ctx) => {
    const existingCard = await ctx.db
      .query("orgCards")
      .withIndex("by_key", (q) => q.eq("key", "org-germsoc"))
      .unique()
    if (!existingCard) {
      await ctx.db.insert("orgCards", {
        key: "org-germsoc",
        slug: "german-society",
        name: "German Society",
        nameSort: "german society",
        orgType: "society",
        level: "university",
        collegeKeys: [],
        categories: [],
        activityTypes: ["formals"],
        audiences: [],
        status: "active",
        isCounterpart: false,
        searchText: "german society",
        updatedAt: NOW,
      })
    }

    await ctx.db.insert("events", {
      key: overrides.key,
      externalId: overrides.key,
      title: overrides.title,
      startsAt: NEXT_WEEK,
      allDay: false,
      venueText: overrides.venueText,
      bookingUrl: overrides.bookingUrl,
      organiserKeys: ["org-germsoc"],
      coHostKeys: [],
      sponsorKeys: [],
      speakers: [],
      visibility: "public",
      eventType: "formal",
      cancelled: overrides.cancelled ?? false,
      status: "confirmed",
      source: "website",
      sourceUrl: `https://example.org/events/${overrides.key}`,
      hosting: "hosts",
      lastSeenAt: NOW,
      createdAt: NOW,
      updatedAt: NOW,
      confidence: 0.9,
      meta: {},
    })
  })
}

describe("formalAlerts", () => {
  test("verified @cam.ac.uk member can subscribe, unsubscribe and erase alerts", async () => {
    const t = newTest()
    expect(await t.query(api.formalAlerts.mine, {})).toBeNull()

    const me = await as(t, "student@cam.ac.uk")

    expect(await me.query(api.formalAlerts.mine, {})).toEqual({
      canSubscribe: true,
      collegeKeys: [],
    })

    await me.mutation(api.formalAlerts.toggle, { collegeKey: KINGS, enabled: true })
    await me.mutation(api.formalAlerts.toggle, { collegeKey: TRINITY, enabled: true })
    const afterSub = await me.query(api.formalAlerts.mine, {})
    expect(afterSub?.collegeKeys.sort()).toEqual([KINGS, TRINITY])

    await me.mutation(api.formalAlerts.toggle, { collegeKey: TRINITY, enabled: false })
    expect((await me.query(api.formalAlerts.mine, {}))?.collegeKeys).toEqual([KINGS])

    await expect(
      me.mutation(api.formalAlerts.toggle, { collegeKey: "org-hogwarts", enabled: true }),
    ).rejects.toThrow()

    const erased = await me.mutation(api.formalAlerts.eraseMine, {})
    expect(erased).toEqual({ alertsRemoved: 1 })
    expect((await me.query(api.formalAlerts.mine, {}))?.collegeKeys).toEqual([])
  })

  test("non-Cambridge account cannot subscribe", async () => {
    const t = newTest()
    const visitor = await as(t, "visitor@example.com")

    expect(await visitor.query(api.formalAlerts.mine, {})).toEqual({
      canSubscribe: false,
      collegeKeys: [],
    })
    await expect(
      visitor.mutation(api.formalAlerts.toggle, { collegeKey: KINGS, enabled: true }),
    ).rejects.toThrow()
  })

  test("pendingDigests matches watched colleges, skips cancelled and deduplicates sent alerts", async () => {
    const t = newTest()
    const me = await as(t, "jf@cam.ac.uk")

    await me.mutation(api.formalAlerts.toggle, { collegeKey: KINGS, enabled: true })
    await seedSocietyFormal(t, {
      key: "evt-kings-1",
      title: "German Society Formal at King's",
      venueText: "King's College Hall",
      bookingUrl: "https://example.org/book",
    })
    await seedSocietyFormal(t, {
      key: "evt-kings-cancelled",
      title: "Cancelled King's Formal",
      venueText: "King's College Hall",
      cancelled: true,
    })
    await seedSocietyFormal(t, {
      key: "evt-trinity-1",
      title: "Trinity Formal",
      venueText: "Trinity College Great Hall",
    })

    const digests = await t.query(internal.formalAlerts.pendingDigests, { now: NOW })
    expect(digests).toHaveLength(1)
    expect(digests[0].email).toBe("jf@cam.ac.uk")
    expect(digests[0].items.map((i) => i.eventKey)).toEqual(["evt-kings-1"])
    expect(digests[0].items[0].bookingUrl).toBe("https://example.org/book")

    await t.mutation(internal.formalAlerts.recordDeliveries, {
      userId: digests[0].userId,
      deliveries: [{ collegeKey: KINGS, eventKey: "evt-kings-1" }],
      now: NOW,
    })

    const afterDelivery = await t.query(internal.formalAlerts.pendingDigests, { now: NOW })
    expect(afterDelivery).toEqual([])
  })
})
