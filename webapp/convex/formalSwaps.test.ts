import { describe, expect, test } from "bun:test"
import { addDays, londonIsoDate } from "../lib/calendar"
import { api, internal } from "./_generated/api"
import { newTest, signedInAs, type TestConvex } from "./lib/harness.testing"

const KINGS = "org-kings-college"
const SELWYN = "org-selwyn-college"
const TODAY = londonIsoDate(Date.now())
const FORMAL_DATE = addDays(TODAY, 10)

async function as(t: TestConvex, email: string, emailVerified = true) {
  return (await signedInAs(t, email, { emailVerified })) as unknown as TestConvex
}

describe("formalSwaps", () => {
  test("restricts reads and writes to verified @cam.ac.uk members", async () => {
    const t = newTest()
    expect(await t.query(api.formalSwaps.list, {})).toBeNull()

    const outsider = await as(t, "visitor@example.com")
    expect(await outsider.query(api.formalSwaps.list, {})).toEqual({
      canUse: false,
      listings: [],
    })
    await expect(
      outsider.mutation(api.formalSwaps.create, {
        authorDisplayName: "Outsider",
        kind: "seeking",
        collegeKey: KINGS,
        formalDate: FORMAL_DATE,
        seats: 1,
        note: "Would love to visit King's",
        faceValueConfirmed: true,
      }),
    ).rejects.toThrow()
  })

  test("enforces face-value confirmation, display name rules, and max 3 open posts", async () => {
    const t = newTest()
    const host = await as(t, "host@cam.ac.uk")

    await expect(
      host.mutation(api.formalSwaps.create, {
        authorDisplayName: "Alice",
        kind: "hosting",
        collegeKey: KINGS,
        formalDate: FORMAL_DATE,
        seats: 2,
        note: "Spare tickets",
        faceValueConfirmed: false,
      }),
    ).rejects.toThrow()

    await expect(
      host.mutation(api.formalSwaps.create, {
        authorDisplayName: "ab123",
        kind: "hosting",
        collegeKey: KINGS,
        formalDate: FORMAL_DATE,
        seats: 2,
        note: "CRSid display name rejected",
        faceValueConfirmed: true,
      }),
    ).rejects.toThrow()

    for (const offset of [5, 6, 7]) {
      await host.mutation(api.formalSwaps.create, {
        authorDisplayName: "Alice",
        kind: "hosting",
        collegeKey: KINGS,
        formalDate: addDays(TODAY, offset),
        seats: 1,
        faceValueGbp: 18.5,
        note: "Face value only",
        faceValueConfirmed: true,
      })
    }

    await expect(
      host.mutation(api.formalSwaps.create, {
        authorDisplayName: "Alice",
        kind: "hosting",
        collegeKey: KINGS,
        formalDate: addDays(TODAY, 8),
        seats: 1,
        note: "Fourth open listing should fail",
        faceValueConfirmed: true,
      }),
    ).rejects.toThrow()
  })

  test("reveals contact emails only to the matched pair and enforces remaining seat capacity", async () => {
    const t = newTest()
    const host = await as(t, "host@cam.ac.uk")
    const guest1 = await as(t, "guest1@cam.ac.uk")
    const guest2 = await as(t, "guest2@cam.ac.uk")
    const bystander = await as(t, "bystander@cam.ac.uk")

    const listingId = await host.mutation(api.formalSwaps.create, {
      authorDisplayName: "King's Host",
      kind: "hosting",
      collegeKey: KINGS,
      offerCollegeKey: SELWYN,
      formalDate: FORMAL_DATE,
      seats: 1,
      faceValueGbp: 22,
      note: "Happy to host 1 guest",
      faceValueConfirmed: true,
    })

    const req1 = await guest1.mutation(api.formalSwaps.requestSpot, {
      listingId,
      requesterDisplayName: "Selwyn Guest",
      seatsRequested: 1,
      message: "Would love to join!",
    })
    const req2 = await guest2.mutation(api.formalSwaps.requestSpot, {
      listingId,
      requesterDisplayName: "Second Guest",
      seatsRequested: 1,
      message: "Me too!",
    })

    // Before acceptance: neither side sees the other's email.
    const beforeHost = await host.query(api.formalSwaps.list, {})
    expect(beforeHost?.listings[0].incomingRequests[0].contactEmail).toBeUndefined()
    const beforeGuest = await guest1.query(api.formalSwaps.list, {})
    expect(beforeGuest?.listings[0].myRequest?.contactEmail).toBeUndefined()

    await host.mutation(api.formalSwaps.respondRequest, {
      requestId: req1,
      decision: "accept",
    })

    // Accepting a second request beyond capacity fails.
    await expect(
      host.mutation(api.formalSwaps.respondRequest, {
        requestId: req2,
        decision: "accept",
      }),
    ).rejects.toThrow()

    // After acceptance: host sees guest1 email, guest1 STILL sees the filled listing + host email.
    const afterHost = await host.query(api.formalSwaps.list, {})
    expect(afterHost?.listings[0].status).toBe("filled")
    expect(afterHost?.listings[0].incomingRequests[0].contactEmail).toBe("guest1@cam.ac.uk")

    const afterGuest1 = await guest1.query(api.formalSwaps.list, {})
    expect(afterGuest1?.listings).toHaveLength(1)
    expect(afterGuest1?.listings[0].myRequest?.contactEmail).toBe("host@cam.ac.uk")

    // Bystander sees nothing once filled.
    const afterBystander = await bystander.query(api.formalSwaps.list, {})
    expect(afterBystander?.listings).toHaveLength(0)
  })

  test("auto-hides a listing after 2 distinct reports and purges listings 30 days past date", async () => {
    const t = newTest()
    const host = await as(t, "host@cam.ac.uk")
    const r1 = await as(t, "r1@cam.ac.uk")
    const r2 = await as(t, "r2@cam.ac.uk")

    const listingId = await host.mutation(api.formalSwaps.create, {
      authorDisplayName: "Host",
      kind: "hosting",
      collegeKey: KINGS,
      formalDate: FORMAL_DATE,
      seats: 2,
      note: "Formal spot",
      faceValueConfirmed: true,
    })

    expect(await r1.mutation(api.formalSwaps.report, { listingId, reason: "Markup" })).toEqual({
      hidden: false,
    })
    expect(await r1.mutation(api.formalSwaps.report, { listingId, reason: "Markup 2" })).toEqual({
      hidden: false,
    })
    expect(await r2.mutation(api.formalSwaps.report, { listingId, reason: "Resale" })).toEqual({
      hidden: true,
    })

    expect((await r1.query(api.formalSwaps.list, {}))?.listings).toHaveLength(0)

    const future = Date.now() + 60 * 24 * 60 * 60 * 1000
    const purged = await t.mutation(internal.formalSwaps.purgeExpired, { now: future })
    expect(purged).toEqual({ deletedListings: 1 })
  })
})
