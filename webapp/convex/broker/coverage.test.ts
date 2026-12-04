import { describe, expect, test } from "bun:test"
import { eventKey } from "../../lib/keys"
import { api, internal } from "../_generated/api"
import type { ClaimInput } from "../ingest/claims"
import { newTest, signedInAs, type TestConvex, withEnv } from "../lib/harness.testing"

/**
 * Society coverage (gating is gating.test.ts): rows derive each item's state
 * from the stored provenance, a recorded absence turns a gap into "none",
 * a value found later wins over it, and only confirmable items may be
 * recorded.
 */

const BROKER = "broker@example.com"
const NOW = Date.now()

function claim(field: string, value: unknown): ClaimInput {
  return {
    entityType: "organisation",
    entityKey: "org-chess",
    field,
    value,
    evidence: "primary",
    method: "parser",
    extractor: "test",
    sourceKey: "src-site",
    sourceUrl: "https://example.org/",
    sourceType: "society_website",
    retrievedAt: NOW - 60_000,
  }
}

async function asBroker<T>(body: (t: TestConvex, broker: TestConvex) => Promise<T>) {
  return await withEnv({ BROKER_EMAILS: BROKER }, async () => {
    const t = newTest()
    await t.mutation(internal.ingest.claims.ingest, {
      claims: [
        claim("name", "CU Chess Club"),
        claim("level", "university"),
        claim("roleEmails", [{ role: "president", email: "president@cuchess.org" }]),
        claim("socials", [{ platform: "facebook_page", url: "https://facebook.com/cuchess" }]),
      ],
    })
    const broker = (await signedInAs(t, BROKER)) as unknown as TestConvex
    return await body(t, broker)
  })
}

async function chessRow(broker: TestConvex) {
  const { page } = await broker.query(api.broker.coverage.page, {
    paginationOpts: { numItems: 100, cursor: null },
    today: "2026-11-28",
  })
  const row = page.find((r) => r.key === "org-chess")
  if (!row) throw new Error("no row")
  return row
}

describe("broker.coverage", () => {
  test("rows derive item states from provenance", async () => {
    await asBroker(async (_t, broker) => {
      const row = await chessRow(broker)
      expect(row.items.email).toBe("confirmed")
      expect(row.items.facebook).toBe("confirmed")
      expect(row.items.instagram).toBe("searched")
      expect(row.reasons.instagram).toBe("not_listed")
      expect(row.items.howToJoin).toBe("unchecked")
      expect(row.items.collegeKeys).toBe("not_applicable")
    })
  })

  test("a recorded absence is known until withdrawn", async () => {
    await asBroker(async (_t, broker) => {
      await broker.mutation(api.broker.coverage.confirmNone, {
        orgKey: "org-chess",
        item: "instagram",
        note: "Website and Linktree list Facebook only",
        evidenceUrl: "https://example.org/",
      })
      let row = await chessRow(broker)
      expect(row.items.instagram).toBe("none")
      expect(row.confirmations).toHaveLength(1)
      expect(row.confirmations[0].reviewAfter).toMatch(/^\d{4}-06-30$/)

      // Recording again updates the one record.
      await broker.mutation(api.broker.coverage.confirmNone, {
        orgKey: "org-chess",
        item: "instagram",
        method: "owner_submitted",
      })
      row = await chessRow(broker)
      expect(row.confirmations).toHaveLength(1)
      expect(row.confirmations[0].method).toBe("owner_submitted")

      await broker.mutation(api.broker.coverage.clearConfirmation, {
        orgKey: "org-chess",
        item: "instagram",
      })
      expect((await chessRow(broker)).items.instagram).toBe("searched")
    })
  })

  test("a value found later wins and the record is flagged", async () => {
    await asBroker(async (t, broker) => {
      await broker.mutation(api.broker.coverage.confirmNone, {
        orgKey: "org-chess",
        item: "website",
      })
      expect((await chessRow(broker)).items.website).toBe("none")
      await t.mutation(internal.ingest.claims.ingest, {
        claims: [claim("website", "https://cuchess.org/")],
      })
      const row = await chessRow(broker)
      expect(row.items.website).toBe("confirmed")
      expect(row.contradicted).toEqual(["website"])
    })
  })

  test("a calendar feed's event this term covers the term card", async () => {
    await asBroker(async (t, broker) => {
      expect((await chessRow(broker)).items.termcardUrl).toBe("unchecked")
      const fromSite = eventKey("website", "chess-site")
      const fromFeed = eventKey("google_calendar", "chess-feed")
      const day = Date.parse("2026-11-30T19:00:00Z")
      const own = "https://calendar.google.com/calendar/ical/chess%40example.org/public/basic.ics"
      const jcr = "https://calendar.google.com/calendar/ical/jcr%40example.org/public/basic.ics"
      await t.mutation(internal.ingest.orgInternal.patch, {
        patches: [{ orgKey: "org-chess", googleCalendarIds: ["chess@example.org"] }],
      })
      const event = (
        key: string,
        title: string,
        source: string,
        sourceUrl = "https://example.org/e",
      ) =>
        Object.entries({
          title,
          startsAt: day,
          visibility: "public",
          source,
          externalId: title,
          sourceUrl,
        }).map(([field, value]) => ({
          ...claim(field, value),
          entityType: "event" as const,
          entityKey: key,
        }))
      // A page's event is no published calendar.
      await t.mutation(internal.ingest.claims.ingest, {
        claims: event(fromSite, "Blitz night", "website"),
      })
      await t.mutation(internal.ingest.relationships.setEventOrganisers, {
        events: [{ eventKey: fromSite, organisers: [{ orgKey: "org-chess", role: "organiser" }] }],
      })
      expect((await chessRow(broker)).items.termcardUrl).toBe("unchecked")
      // Another body's calendar that names it as organiser is not its own.
      const fromJcr = eventKey("google_calendar", "jcr-feed")
      await t.mutation(internal.ingest.claims.ingest, {
        claims: event(fromJcr, "Societies fair", "google_calendar", jcr),
      })
      await t.mutation(internal.ingest.relationships.setEventOrganisers, {
        events: [{ eventKey: fromJcr, organisers: [{ orgKey: "org-chess", role: "organiser" }] }],
      })
      expect((await chessRow(broker)).items.termcardUrl).toBe("unchecked")
      await t.mutation(internal.ingest.claims.ingest, {
        claims: event(fromFeed, "Simul", "google_calendar", own),
      })
      await t.mutation(internal.ingest.relationships.setEventOrganisers, {
        events: [{ eventKey: fromFeed, organisers: [{ orgKey: "org-chess", role: "organiser" }] }],
      })
      expect((await chessRow(broker)).items.termcardUrl).toBe("confirmed")
    })
  })

  test("only confirmable items, real societies and http(s) evidence", async () => {
    await asBroker(async (_t, broker) => {
      await expect(
        broker.mutation(api.broker.coverage.confirmNone, {
          orgKey: "org-chess",
          item: "categories",
        }),
      ).rejects.toThrow(/cannot be recorded/)
      await expect(
        broker.mutation(api.broker.coverage.confirmNone, { orgKey: "org-nope", item: "website" }),
      ).rejects.toThrow(/not found/)
      await expect(
        broker.mutation(api.broker.coverage.confirmNone, {
          orgKey: "org-chess",
          item: "website",
          evidenceUrl: "javascript:alert(1)",
        }),
      ).rejects.toThrow(/http/)
    })
  })
})
