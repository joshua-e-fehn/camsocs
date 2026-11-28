import { v } from "convex/values"
import { sourceKey } from "../lib/keys"
import { internal } from "./_generated/api"
import { internalMutation } from "./_generated/server"
import type { ClaimInput } from "./ingest/claims"
import { recordAbsence } from "./lib/coverageConfirmations"
import { findOrganisation } from "./lib/entityStore"
import { isHttpUrl } from "./lib/fields"

/**
 * The operator's coverage research (docs/coverage-research.md): a batch of
 * findings, each checked by hand against the society's own pages and kept
 * in the repo under `pipeline/research/` with its evidence, applied to
 * production with
 *
 *   bunx convex run --prod research:apply "$(cat batch.json)"
 *
 *  - `websites`: a society's own website. It becomes a `manual` claim (the
 *    research file as its internal source, the reason as `valueRaw`) and a
 *    `websiteSources` row, so the weekly `enrich` and the daily
 *    `website_events` read the site from then on, with every check a stated
 *    website gets: what the site publishes (email, socials, how to join, …)
 *    arrives as the pipeline's own claims, each with the page it came from.
 *    A row a listing request confirmed (`requestKey`) is never replaced.
 *  - `claims`: single-valued classification fields only (`level`, `orgType`,
 *    `collegeBody`) and `collegeKeys`, as `manual` claims.
 *  - `absences`: recorded absences (`coverageConfirmations`), each with its
 *    evidence link and note.
 *
 * Internal: only the operator's deploy credentials can run it.
 */

const CLASSIFICATION_FIELDS = new Set(["level", "orgType", "collegeBody", "collegeKeys"])
const MAX_ITEMS = 200

export const apply = internalMutation({
  args: {
    /** The research file, e.g. `pipeline/research/2026-11-28-websites.json`. */
    file: v.string(),
    websites: v.optional(
      v.array(v.object({ orgKey: v.string(), url: v.string(), why: v.string() })),
    ),
    claims: v.optional(
      v.array(v.object({ orgKey: v.string(), field: v.string(), value: v.any(), why: v.string() })),
    ),
    absences: v.optional(
      v.array(
        v.object({
          orgKey: v.string(),
          item: v.string(),
          note: v.string(),
          evidenceUrl: v.string(),
          method: v.optional(v.union(v.literal("manual"), v.literal("owner_submitted"))),
        }),
      ),
    ),
  },
  returns: v.object({
    websites: v.number(),
    claims: v.number(),
    absences: v.number(),
    keptRequestWebsites: v.array(v.string()),
    rejected: v.array(v.string()),
  }),
  handler: async (ctx, args) => {
    if (!/^pipeline\/research\/[\w.-]+\.json$/.test(args.file)) {
      throw new Error("`file` must be a research file under pipeline/research/")
    }
    const websites = args.websites ?? []
    const extra = args.claims ?? []
    const absences = args.absences ?? []
    if (websites.length + extra.length + absences.length > MAX_ITEMS) {
      throw new Error(`At most ${MAX_ITEMS} findings a call`)
    }
    const now = Date.now()
    const url = `manual:${args.file}`
    const claim = (orgKey: string, field: string, value: unknown, why: string): ClaimInput => ({
      entityType: "organisation",
      entityKey: orgKey,
      field,
      value,
      valueRaw: why.slice(0, 2_000),
      evidence: "primary",
      method: "manual",
      extractor: "coverage-research",
      sourceKey: sourceKey(url),
      sourceUrl: url,
      sourceType: "manual",
      retrievedAt: now,
    })

    const claims: ClaimInput[] = []
    const keptRequestWebsites: string[] = []
    for (const site of websites) {
      if (!isHttpUrl(site.url)) throw new Error(`Not an http(s) URL: ${site.url}`)
      if (!(await findOrganisation(ctx, site.orgKey))) {
        throw new Error(`That organisation was not found: ${site.orgKey}`)
      }
      claims.push(claim(site.orgKey, "website", site.url, site.why))
      const existing = await ctx.db
        .query("websiteSources")
        .withIndex("by_orgKey", (q) => q.eq("orgKey", site.orgKey))
        .take(10)
      if (existing.some((row) => row.requestKey !== undefined)) {
        keptRequestWebsites.push(site.orgKey)
        continue
      }
      for (const row of existing) await ctx.db.delete("websiteSources", row._id)
      await ctx.db.insert("websiteSources", { orgKey: site.orgKey, url: site.url, createdAt: now })
    }
    for (const item of extra) {
      if (!CLASSIFICATION_FIELDS.has(item.field)) {
        throw new Error(`Research claims are for classification fields only, not ${item.field}`)
      }
      if (!(await findOrganisation(ctx, item.orgKey))) {
        throw new Error(`That organisation was not found: ${item.orgKey}`)
      }
      claims.push(claim(item.orgKey, item.field, item.value, item.why))
    }
    let rejected: string[] = []
    if (claims.length > 0) {
      const result = await ctx.runMutation(internal.ingest.claims.ingest, { claims })
      rejected = result.rejected.map((row) => `${row.entityKey} ${row.field}: ${row.reason}`)
    }
    for (const absence of absences) await recordAbsence(ctx, absence, now)
    return {
      websites: websites.length,
      claims: extra.length,
      absences: absences.length,
      keptRequestWebsites,
      rejected,
    }
  },
})
