import { describe, expect, test } from "bun:test"
import { internal } from "./_generated/api"
import type { ClaimInput } from "./ingest/claims"
import { newTest } from "./lib/harness.testing"

/**
 * The operator's research batches (`research.apply`): a website becomes a
 * manual claim and the scraper's `websiteSources` row (never replacing one a
 * request confirmed), classification claims are allowed and nothing else,
 * and absences are recorded with their evidence.
 */

const NOW = Date.now()
const FILE = "pipeline/research/2026-11-28-test.json"

function claim(entityKey: string, field: string, value: unknown): ClaimInput {
  return {
    entityType: "organisation",
    entityKey,
    field,
    value,
    evidence: "primary",
    method: "parser",
    extractor: "test",
    sourceKey: "src-su",
    sourceUrl: "https://example.org/",
    sourceType: "su_profile",
    retrievedAt: NOW - 60_000,
  }
}

async function seeded() {
  const t = newTest()
  await t.mutation(internal.ingest.claims.ingest, {
    claims: [claim("org-chess", "name", "CU Chess Club"), claim("org-go", "name", "CU Go Society")],
  })
  return t
}

describe("research.apply", () => {
  test("a website becomes a manual claim and a scraper source", async () => {
    const t = await seeded()
    const out = await t.mutation(internal.research.apply, {
      file: FILE,
      websites: [{ orgKey: "org-chess", url: "https://cuchess.org/", why: "SU profile links it" }],
      claims: [{ orgKey: "org-chess", field: "level", value: "university", why: "SU society" }],
      absences: [
        {
          orgKey: "org-go",
          item: "instagram",
          note: "Website and Linktree list Facebook only",
          evidenceUrl: "https://example.org/go",
        },
      ],
    })
    expect(out).toMatchObject({ websites: 1, claims: 1, absences: 1, rejected: [] })
    await t.run(async (ctx) => {
      const org = await ctx.db
        .query("organisations")
        .withIndex("by_key", (q) => q.eq("key", "org-chess"))
        .unique()
      expect(org?.website).toBe("https://cuchess.org/")
      expect(org?.meta.website.status).toBe("manual")
      expect(org?.level).toBe("university")
      const sources = await ctx.db.query("websiteSources").collect()
      expect(sources.map((row) => [row.orgKey, row.url])).toEqual([
        ["org-chess", "https://cuchess.org/"],
      ])
      const absences = await ctx.db.query("coverageConfirmations").collect()
      expect(absences.map((row) => [row.orgKey, row.item, row.method])).toEqual([
        ["org-go", "instagram", "manual"],
      ])
    })
  })

  test("a request-confirmed website source is kept", async () => {
    const t = await seeded()
    await t.run(async (ctx) => {
      await ctx.db.insert("websiteSources", {
        orgKey: "org-chess",
        url: "https://old.example.org/",
        requestKey: "req-1",
        createdAt: NOW,
      })
    })
    const out = await t.mutation(internal.research.apply, {
      file: FILE,
      websites: [{ orgKey: "org-chess", url: "https://cuchess.org/", why: "x" }],
    })
    expect(out.keptRequestWebsites).toEqual(["org-chess"])
    await t.run(async (ctx) => {
      const sources = await ctx.db.query("websiteSources").collect()
      expect(sources.map((row) => row.url)).toEqual(["https://old.example.org/"])
    })
  })

  test("refuses other fields, unknown listings and other files", async () => {
    const t = await seeded()
    await expect(
      t.mutation(internal.research.apply, {
        file: FILE,
        claims: [{ orgKey: "org-chess", field: "email", value: "a@b.org", why: "x" }],
      }),
    ).rejects.toThrow(/classification/)
    await expect(
      t.mutation(internal.research.apply, {
        file: FILE,
        websites: [{ orgKey: "org-nope", url: "https://x.org/", why: "x" }],
      }),
    ).rejects.toThrow(/not found/)
    await expect(
      t.mutation(internal.research.apply, { file: "elsewhere.json", websites: [] }),
    ).rejects.toThrow(/pipeline\/research/)
  })
})
