import { CONFIRMABLE_ITEMS, isCoverageItem } from "../../lib/broker/society-coverage"
import type { MutationCtx } from "../_generated/server"
import { cleanText } from "./brokerRows"
import { DAY_MS, nextHandoverDate } from "./derived"
import { findOrganisation } from "./entityStore"
import { isHttpUrl } from "./fields"

const LIMITS = { note: 500, url: 2_000 }

export type AbsenceInput = {
  orgKey: string
  item: string
  method?: "manual" | "owner_submitted"
  note?: string
  evidenceUrl?: string
}

/**
 * Records that a society has no such item, or updates the record
 * (`coverageConfirmations`, data-model §4): checked, then one row per
 * organisation and item, good until the 30 June after `now`. Shared by the
 * broker's dialog (`broker.coverage.confirmNone`) and the operator's
 * research batches (`research.apply`).
 */
export async function recordAbsence(ctx: MutationCtx, args: AbsenceInput, now: number) {
  if (!isCoverageItem(args.item) || !CONFIRMABLE_ITEMS.has(args.item)) {
    throw new Error(`An absence cannot be recorded for “${args.item}”`)
  }
  const item = args.item
  const org = await findOrganisation(ctx, args.orgKey)
  if (!org) throw new Error(`That organisation was not found: ${args.orgKey}`)
  const note = cleanText(args.note, LIMITS.note, "note")
  const evidenceUrl = cleanText(args.evidenceUrl, LIMITS.url, "evidence link")
  if (evidenceUrl !== undefined && !isHttpUrl(evidenceUrl)) {
    throw new Error("The evidence link must be an http(s) URL")
  }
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
  else
    await ctx.db.insert("coverageConfirmations", {
      orgKey: org.key,
      item,
      ...fields,
      createdAt: now,
    })
}
