import { describe, expect, test } from "bun:test"
import {
  baseVerdict,
  type CoverageInput,
  calendarWindow,
  census,
  collegeLines,
  coverageVerdicts,
  fromOwnFeed,
  googleIdForms,
  isQuietCamdramOnly,
  itemSummaries,
  openItems,
  overallScore,
  rowScore,
  rowsInScope,
  type SocietyCoverageRow,
  stateFromMeta,
} from "./society-coverage"

const input = (overrides: Partial<CoverageInput> = {}): CoverageInput => ({
  meta: {},
  socialPlatforms: [],
  hasPublishedAddress: false,
  hasWebsite: false,
  notApplicable: new Set(),
  sessionCount: 0,
  upcomingEvents: 0,
  calendarEvents: 0,
  ...overrides,
})

describe("stateFromMeta", () => {
  test("held values are confirmed or likely", () => {
    expect(stateFromMeta({ status: "found" }).state).toBe("confirmed")
    expect(stateFromMeta({ status: "owner_confirmed" }).state).toBe("confirmed")
    expect(stateFromMeta({ status: "manual" }).state).toBe("confirmed")
    expect(stateFromMeta({ status: "inferred" }).state).toBe("likely")
    expect(stateFromMeta({ status: "conflicting" }).state).toBe("likely")
  })
  test("a read that found nothing is searched, never confirmed none", () => {
    expect(stateFromMeta({ status: "missing", missingReason: "not_found" })).toEqual({
      state: "searched",
      reason: "not_found",
    })
    expect(stateFromMeta({ status: "missing", missingReason: "not_published" }).state).toBe(
      "searched",
    )
    expect(stateFromMeta({ status: "missing" })).toEqual({ state: "searched", reason: "not_found" })
  })
  test("nobody spoke about it: unchecked", () => {
    expect(stateFromMeta(undefined).state).toBe("unchecked")
    expect(stateFromMeta({ status: "missing", missingReason: "not_attempted" }).state).toBe(
      "unchecked",
    )
  })
  test("not applicable stays out", () => {
    expect(stateFromMeta({ status: "not_applicable" }).state).toBe("not_applicable")
  })
})

describe("baseVerdict", () => {
  test("instagram is read from the socials list", () => {
    const held = input({ meta: { socials: { status: "found" } }, socialPlatforms: ["instagram"] })
    expect(baseVerdict(held, "instagram").state).toBe("confirmed")
    const otherOnly = input({
      meta: { socials: { status: "found" } },
      socialPlatforms: ["facebook_page"],
    })
    expect(baseVerdict(otherOnly, "instagram")).toEqual({ state: "searched", reason: "not_listed" })
    expect(baseVerdict(otherOnly, "facebook").state).toBe("confirmed")
    const unread = input({
      meta: { socials: { status: "missing", missingReason: "not_attempted" } },
    })
    expect(baseVerdict(unread, "instagram").state).toBe("unchecked")
  })
  test("a personal address only is not a contact", () => {
    const personal = input({ meta: { email: { status: "found" } }, hasPublishedAddress: false })
    expect(baseVerdict(personal, "email")).toEqual({ state: "searched", reason: "personal_only" })
    const roleOnly = input({
      meta: {
        email: { status: "missing", missingReason: "not_found" },
        roleEmails: { status: "found" },
      },
      hasPublishedAddress: true,
    })
    expect(baseVerdict(roleOnly, "email").state).toBe("confirmed")
  })
  test("a website set aside as dead is not held", () => {
    const dead = input({ meta: { website: { status: "missing", missingReason: "unreachable" } } })
    expect(baseVerdict(dead, "website")).toEqual({ state: "searched", reason: "unreachable" })
    const live = input({ meta: { website: { status: "inferred" } }, hasWebsite: true })
    expect(baseVerdict(live, "website").state).toBe("likely")
  })
  test("description takes the better of the long and short text", () => {
    const short = input({
      meta: {
        description: { status: "missing", missingReason: "not_published" },
        shortDescription: { status: "found" },
      },
    })
    expect(baseVerdict(short, "description").state).toBe("confirmed")
  })
})

describe("applicability, requests and derived items", () => {
  test("an inapplicable field with an old negative reading is n/a, not a gap", () => {
    const notSporty = input({
      meta: { trials: { status: "missing", missingReason: "not_found" } },
      notApplicable: new Set(["trials", "sport.blueStatus"]),
    })
    expect(baseVerdict(notSporty, "trials").state).toBe("not_applicable")
    expect(baseVerdict(notSporty, "sport.blueStatus").state).toBe("not_applicable")
    // A value still counts.
    const held = input({
      meta: { trials: { status: "found" } },
      notApplicable: new Set(["trials"]),
    })
    expect(baseVerdict(held, "trials").state).toBe("confirmed")
  })
  test("a field removed on request is withheld, and a record never overrides it", () => {
    const removed = input({
      meta: {
        website: {
          status: "missing",
          missingReason: "not_published",
          sourceUrl: "suppression:sup-1",
        },
      },
    })
    expect(baseVerdict(removed, "website").state).toBe("withheld")
    const out = coverageVerdicts(
      removed,
      [{ item: "website", reviewAfter: "2099-06-30" }],
      "2026-11-28",
    )
    expect(out.items.website).toBe("withheld")
    expect(rowScore(out).known).toBe(0)
    expect(openItems(out)).not.toContain("website")
  })
  test("sessions and upcoming events come from counts", () => {
    expect(baseVerdict(input({ sessionCount: 2 }), "sessions").state).toBe("confirmed")
    expect(baseVerdict(input(), "sessions").state).toBe("unchecked")
    expect(baseVerdict(input({ upcomingEvents: 1 }), "upcomingEvents").state).toBe("confirmed")
    expect(baseVerdict(input(), "upcomingEvents")).toEqual({
      state: "searched",
      reason: "none_upcoming",
    })
  })
})

describe("term card item", () => {
  test("a calendar feed's events this or next term cover it", () => {
    const searched = { status: "missing", missingReason: "not_found" }
    expect(baseVerdict(input({ calendarEvents: 1 }), "termcardUrl").state).toBe("confirmed")
    expect(
      baseVerdict(input({ calendarEvents: 1, meta: { termcardUrl: searched } }), "termcardUrl")
        .state,
    ).toBe("confirmed")
  })
  test("without a card or calendar events it stays open", () => {
    expect(baseVerdict(input(), "termcardUrl").state).toBe("unchecked")
    expect(
      baseVerdict(
        input({ meta: { termcardUrl: { status: "missing", missingReason: "not_found" } } }),
        "termcardUrl",
      ),
    ).toEqual({ state: "searched", reason: "not_found" })
    expect(
      baseVerdict(input({ notApplicable: new Set(["termcardUrl"]) }), "termcardUrl").state,
    ).toBe("not_applicable")
  })
  test("a held card keeps its own state", () => {
    const likely = input({ calendarEvents: 1, meta: { termcardUrl: { status: "inferred" } } })
    expect(baseVerdict(likely, "termcardUrl").state).toBe("likely")
  })
})

describe("fromOwnFeed", () => {
  const feeds = {
    icsUrls: ["webcal://quokka.example.org/events.ics"],
    lumaCalendarIds: ["cal-Quokka1"],
    googleCalendarIds: ["quokka@example.org"],
  }
  test("its own ICS, Luma and Google feeds", () => {
    expect(fromOwnFeed("https://quokka.example.org/events.ics", feeds)).toBe(true)
    expect(fromOwnFeed("https://api.lu.ma/ics/get?entity=calendar&id=cal-Quokka1", feeds)).toBe(
      true,
    )
    expect(
      fromOwnFeed(
        "https://calendar.google.com/calendar/ical/quokka%40example.org/public/basic.ics",
        feeds,
      ),
    ).toBe(true)
  })
  test("a Google id stored as a subscribe link's base64 cid", () => {
    const cid = btoa("quokka@group.calendar.google.com").replace(/=+$/, "")
    expect(googleIdForms(cid)).toEqual([cid, "quokka@group.calendar.google.com"])
    expect(googleIdForms("quokka@example.org")).toEqual(["quokka@example.org"])
    expect(
      fromOwnFeed(
        "https://calendar.google.com/calendar/ical/quokka%40group.calendar.google.com/public/basic.ics",
        { icsUrls: [], lumaCalendarIds: [], googleCalendarIds: [cid] },
      ),
    ).toBe(true)
  })
  test("another body's calendar is not its own", () => {
    expect(
      fromOwnFeed(
        "https://calendar.google.com/calendar/ical/jcr%40example.org/public/basic.ics",
        feeds,
      ),
    ).toBe(false)
    expect(fromOwnFeed("https://jcr.example.org/events.ics", feeds)).toBe(false)
    expect(fromOwnFeed("https://api.lu.ma/ics/get?entity=calendar&id=cal-Other", feeds)).toBe(false)
  })
})

describe("calendarWindow", () => {
  const iso = (ms: number) => new Date(ms).toISOString().slice(0, 10)
  test("Michaelmas reaches to the end of Lent's vacation", () => {
    const [start, end] = calendarWindow(Date.parse("2026-12-03T00:00:00Z"))
    expect([iso(start), iso(end)]).toEqual(["2026-09-01", "2027-03-31"])
  })
  test("Lent reaches to May Week, Easter to December", () => {
    const lent = calendarWindow(Date.parse("2027-02-10T00:00:00Z"))
    expect([iso(lent[0]), iso(lent[1])]).toEqual(["2027-01-01", "2027-06-30"])
    const easter = calendarWindow(Date.parse("2027-05-10T00:00:00Z"))
    expect([iso(easter[0]), iso(easter[1])]).toEqual(["2027-04-01", "2027-12-31"])
  })
})

describe("coverageVerdicts", () => {
  const base = input({
    meta: {
      socials: { status: "found" },
      website: { status: "missing", missingReason: "not_found" },
    },
    socialPlatforms: ["facebook_page"],
  })
  test("a recorded absence makes a gap known", () => {
    const out = coverageVerdicts(
      base,
      [{ item: "instagram", reviewAfter: "2027-06-30" }],
      "2026-11-28",
    )
    expect(out.items.instagram).toBe("none")
    expect(out.reasons.instagram).toBeUndefined()
    expect(out.items.website).toBe("searched")
    expect(out.reasons.website).toBe("not_found")
  })
  test("an absence past its handover needs checking again", () => {
    const out = coverageVerdicts(
      base,
      [{ item: "instagram", reviewAfter: "2026-06-30" }],
      "2026-11-28",
    )
    expect(out.items.instagram).toBe("none_stale")
  })
  test("a value found later wins and is flagged", () => {
    const out = coverageVerdicts(
      base,
      [{ item: "facebook", reviewAfter: "2027-06-30" }],
      "2026-11-28",
    )
    expect(out.items.facebook).toBe("confirmed")
    expect(out.contradicted).toEqual(["facebook"])
  })
  test("an absence never makes a not-applicable item count", () => {
    const sporty = input({ meta: { "sport.blueStatus": { status: "not_applicable" } } })
    const out = coverageVerdicts(
      sporty,
      [{ item: "sport.blueStatus", reviewAfter: "2027-06-30" }],
      "2026-11-28",
    )
    expect(out.items["sport.blueStatus"]).toBe("not_applicable")
  })
})

const row = (overrides: Partial<SocietyCoverageRow>): SocietyCoverageRow => ({
  key: "org-a",
  slug: "a",
  name: "A",
  collegeKeys: [],
  status: "active",
  isCounterpart: false,
  hidden: false,
  quietCamdramOnly: false,
  sporty: false,
  collegeLevel: false,
  items: {},
  reasons: {},
  contradicted: [],
  ...overrides,
})

describe("folds", () => {
  const rows = [
    row({
      key: "org-u",
      level: "university",
      orgType: "society",
      items: { email: "confirmed", instagram: "none", website: "searched" },
    }),
    row({
      key: "org-jcr",
      level: "college",
      orgType: "jcr",
      collegeLevel: true,
      collegeKeys: ["org-x-college"],
      items: { email: "likely", instagram: "unchecked", "sport.sport": "not_applicable" },
    }),
    row({
      key: "org-boat",
      level: "college",
      orgType: "college_boat_club",
      collegeLevel: true,
      sporty: true,
      collegeKeys: ["org-x-college", "org-y-college"],
      items: { email: "confirmed" },
    }),
    row({ key: "org-loose", items: { email: "unchecked" } }),
    row({
      key: "org-x-college",
      orgType: "college",
      isCounterpart: true,
      items: { email: "unchecked" },
    }),
  ]
  test("rowScore counts confirmed none as known and leaves n/a out", () => {
    expect(rowScore(rows[0])).toEqual({ known: 2, open: 1, applicable: 3, share: 2 / 3 })
    expect(rowScore(rows[1])).toEqual({ known: 1, open: 1, applicable: 2, share: 0.5 })
  })
  test("census leaves counterparts out", () => {
    const c = census(rows)
    expect(c.total).toBe(4)
    expect(c.archived).toBe(0)
    expect(c.byLevel).toEqual({ university: 1, college: 2, unknown: 1 })
    expect(c.byLevelType.college).toEqual({ jcr: 1, college_boat_club: 1 })
  })
  test("a quiet Camdram-only group is left out like an archived society", () => {
    const camdram = { registrations: { camdram: { registered: true } } }
    expect(isQuietCamdramOnly({ status: "unknown", ...camdram })).toBe(true)
    expect(isQuietCamdramOnly({ status: "dormant", ...camdram })).toBe(true)
    // A show this term makes it active: it counts again.
    expect(isQuietCamdramOnly({ status: "active", ...camdram })).toBe(false)
    // Another register, even a stale one, is a page of its own to cite.
    expect(
      isQuietCamdramOnly({
        status: "unknown",
        registrations: { ...camdram.registrations, su: { registered: true } },
      }),
    ).toBe(false)
    expect(isQuietCamdramOnly({ status: "unknown", registrations: {} })).toBe(false)
    expect(
      isQuietCamdramOnly({ status: "unknown", registrations: { camdram: { registered: false } } }),
    ).toBe(false)
    const quiet = row({ key: "org-quiet", status: "unknown", quietCamdramOnly: true })
    const c = census([...rows, quiet])
    expect(c.total).toBe(4)
    expect(c.quietCamdram).toBe(1)
    expect(c.archived).toBe(0)
    expect(rowsInScope([...rows, quiet], "all").map((r) => r.key)).not.toContain("org-quiet")
    expect(
      rowsInScope([...rows, quiet], "all", undefined, { leftOut: true }).map((r) => r.key),
    ).toContain("org-quiet")
  })

  test("archived societies are counted apart and scored nowhere", () => {
    const closed = row({ key: "org-closed", status: "archived", items: { email: "unchecked" } })
    const c = census([...rows, closed])
    expect(c.total).toBe(4)
    expect(c.archived).toBe(1)
    expect(c.byStatus.archived).toBeUndefined()
    expect(rowsInScope([...rows, closed], "all").map((r) => r.key)).not.toContain("org-closed")
  })
  test("college lines count shared clubs at both and keep empty colleges", () => {
    const lines = collegeLines(rows, [
      { key: "org-x-college", name: "X" },
      { key: "org-y-college", name: "Y" },
      { key: "org-z-college", name: "Z" },
    ])
    expect(lines.map((l) => [l.key, l.total, l.jcr, l.boatClub])).toEqual([
      ["org-x-college", 2, 1, 1],
      ["org-y-college", 1, 0, 1],
      ["org-z-college", 0, 0, 0],
    ])
    expect(lines[0].share).toBeCloseTo(2 / 3)
  })
  test("item summaries and the overall score", () => {
    const listed = rowsInScope(rows, "all")
    const email = itemSummaries(listed).find((s) => s.id === "email")
    expect(email?.known).toBe(3)
    expect(email?.open).toBe(1)
    const overall = overallScore(listed)
    expect(overall.counts.not_applicable).toBe(1)
    expect(rowsInScope(rows, "college", "org-y-college").map((r) => r.key)).toEqual(["org-boat"])
    expect(rowsInScope(rows, "sport").map((r) => r.key)).toEqual(["org-boat"])
    expect(rowsInScope(rows, "unclassified").map((r) => r.key)).toEqual(["org-loose"])
  })
  test("openItems lists gaps in display order", () => {
    expect(openItems(rows[0])).toEqual(["website"])
  })
})
