import { describe, expect, it } from "bun:test"
import {
  annotateSocietyFormals,
  collegesWithSocietyFormals,
  type FormalEventItem,
  matchCollegeInText,
  matchFormalCollege,
  societyFormalsForCollege,
  untickedSocietyFormals,
} from "./formal-events"

function event(overrides: Partial<FormalEventItem> = {}): FormalEventItem {
  return {
    key: "evt-1",
    title: "Society Formal Dinner",
    startsAt: Date.UTC(2026, 10, 20, 19, 30),
    allDay: false,
    organisers: [{ key: "org-germsoc", slug: "german-society", name: "German Society" }],
    cancelled: false,
    ...overrides,
  }
}

describe("matchCollegeInText", () => {
  it("matches canonical names, short names and common Cambridge aliases", () => {
    expect(matchCollegeInText("King's College Hall")?.key).toBe("org-kings-college")
    expect(matchCollegeInText("King’s Hall")?.key).toBe("org-kings-college")
    expect(matchCollegeInText("Kings formal")?.key).toBe("org-kings-college")
    expect(matchCollegeInText("Gonville & Caius Hall")?.key).toBe("org-gonville-and-caius-college")
    expect(matchCollegeInText("Caius Formal")?.key).toBe("org-gonville-and-caius-college")
    expect(matchCollegeInText("Catz Formal Swap")?.key).toBe("org-st-catharines-college")
    expect(matchCollegeInText("St John's Great Hall")?.key).toBe("org-st-johns-college")
    expect(matchCollegeInText("Medwards Dome")?.key).toBe("org-murray-edwards-college")
    expect(matchCollegeInText("Queens' Old Hall")?.key).toBe("org-queens-college")
    expect(matchCollegeInText("Tit Hall Formal")?.key).toBe("org-trinity-hall")
    expect(matchCollegeInText("Sydney Sussex College")?.key).toBe("org-sidney-sussex-college")
  })

  it("prefers longer college names over prefix collisions", () => {
    expect(matchCollegeInText("Trinity Hall Dining Hall")?.key).toBe("org-trinity-hall")
    expect(matchCollegeInText("Trinity College Great Hall")?.key).toBe("org-trinity-college")
    expect(matchCollegeInText("Clare Hall Formal")?.key).toBe("org-clare-hall")
    expect(matchCollegeInText("Clare College Hall")?.key).toBe("org-clare-college")
  })

  it("ignores street names, museums and open spaces that share a college name", () => {
    expect(matchCollegeInText("14 King's Parade")).toBeNull()
    expect(matchCollegeInText("Restaurant on Trinity Street")).toBeNull()
    expect(matchCollegeInText("Fitzwilliam Museum Courtyard")).toBeNull()
    expect(matchCollegeInText("Christ's Pieces")).toBeNull()
    expect(matchCollegeInText("Downing Site")).toBeNull()
    expect(matchCollegeInText("Jesus Lane")).toBeNull()
  })

  it("resolves explicit host clauses when multiple colleges are named and rejects ambiguous swaps", () => {
    expect(matchCollegeInText("Trinity Hall Society formal at King's")?.key).toBe(
      "org-kings-college",
    )
    expect(matchCollegeInText("Clare Hall & Pembroke Formal in Pembroke Hall")?.key).toBe(
      "org-pembroke-college",
    )
    expect(matchCollegeInText("Emma x Caius Formal @ Caius")?.key).toBe(
      "org-gonville-and-caius-college",
    )
    expect(matchCollegeInText("Selwyn x King's Formal Swap")).toBeNull()
    expect(matchCollegeInText("Trinity and Emmanuel Joint Formal")).toBeNull()
  })
})

describe("matchFormalCollege", () => {
  const venueMap = new Map([["venue-kings-hall", "org-kings-college"]])

  it("prefers structured venueKey over venueText and title", () => {
    const res = matchFormalCollege(
      event({
        venueKey: "venue-kings-hall",
        venueText: "Trinity College Hall",
        title: "Emmanuel Formal",
      }),
      venueMap,
    )
    expect(res.college?.key).toBe("org-kings-college")
    expect(res.matchedBy).toBe("venue")
  })

  it("falls back to venueText, then title", () => {
    const fromVenue = matchFormalCollege(
      event({ venueText: "Selwyn Hall", title: "Annual Dinner" }),
      venueMap,
    )
    expect(fromVenue.college?.key).toBe("org-selwyn-college")
    expect(fromVenue.matchedBy).toBe("venue_text")

    const fromTitle = matchFormalCollege(
      event({ title: "CU Law Society Formal at King's" }),
      venueMap,
    )
    expect(fromTitle.college?.key).toBe("org-kings-college")
    expect(fromTitle.matchedBy).toBe("title")
  })

  it("returns null when no college is identifiable", () => {
    const res = matchFormalCollege(
      event({ title: "Annual Black Tie Dinner", venueText: "The Guildhall" }),
      venueMap,
    )
    expect(res).toEqual({ college: null, matchedBy: null })
  })

  it("falls back to a college-affiliated organiser unless the title is an unspecified swap", () => {
    const downing = matchFormalCollege(
      event({
        title: "Millett Society new term drinks and Formal Hall",
        venueText: "Tim Cadbury Room",
        organisers: [{ key: "org-downing-mcr", slug: "downing-mcr", name: "Downing MCR" }],
      }),
      venueMap,
    )
    expect(downing.college?.key).toBe("org-downing-college")
    expect(downing.matchedBy).toBe("organiser")

    const swap = matchFormalCollege(
      event({
        title: "Formal Swap",
        venueText: undefined,
        organisers: [
          { key: "org-sidney-mcr", slug: "sidney-sussex-mcr", name: "Sidney Sussex MCR" },
        ],
      }),
      venueMap,
    )
    expect(swap).toEqual({ college: null, matchedBy: null })
  })
})

describe("annotateSocietyFormals and filters", () => {
  const venues = [{ key: "v-kings", collegeKey: "org-kings-college" }]
  const items = annotateSocietyFormals(
    [
      event({ key: "e1", title: "Formal at King's", venueKey: "v-kings" }),
      event({ key: "e2", title: "Selwyn Formal", venueText: "Selwyn Hall" }),
      event({ key: "e3", title: "Annual Gala", venueText: "University Centre" }),
      event({ key: "e4", title: "Cancelled King's Formal", venueKey: "v-kings", cancelled: true }),
    ],
    venues,
  )

  it("drops cancelled events and keeps unmatched events for the general list", () => {
    expect(items.map((i) => i.event.key)).toEqual(["e1", "e2", "e3"])
    expect(items[2].college).toBeNull()
  })

  it("filters by college and unticked colleges", () => {
    expect(societyFormalsForCollege(items, "org-kings-college").map((i) => i.event.key)).toEqual([
      "e1",
    ])
    const ticked = new Set(["org-kings-college"])
    expect(untickedSocietyFormals(items, ticked).map((i) => i.event.key)).toEqual(["e2"])
  })

  it("summarises colleges with upcoming society formals sorted A-Z", () => {
    const summary = collegesWithSocietyFormals(items)
    expect(summary.map((s) => [s.college.key, s.count])).toEqual([
      ["org-kings-college", 1],
      ["org-selwyn-college", 1],
    ])
  })
})
