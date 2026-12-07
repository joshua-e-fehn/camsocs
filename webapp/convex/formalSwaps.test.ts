import { describe, expect, test } from "bun:test"
import { api, internal } from "./_generated/api"
import { newTest, signedInAs, type TestConvex } from "./lib/harness.testing"

const KINGS = "org-kings-college"
const SELWYN = "org-selwyn-college"
const NOW = Date.UTC(2026, 10, 10, 12, 0) // 2026-11-10
const FORMAL_DATE = "2026-11-20"

async function as(t: TestConvex, email: string, emailVerified = true) {
  return (await signedInAs(t, email, { emailVerified })) as unknown as TestConvex
}

describe("formalSwaps", () => {
  test("restricts reads and writes to verified @cam.ac.uk members", async () => {
    const t = newTest()
    expect(await t.query(api.formalSwaps.list, { now: NOW })).toBeNull()

    const outsider = await as(t, "visitor@example.com")
    expect(await outsider.query(api.formalSwaps.list, { now: NOW })).toEqual({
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
        now: NOW,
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
        now: NOW,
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
        now: NOW,
      }),
    ).rejects.toThrow()

    for (const date of ["2026-11-18", "2026-11-19", "2026-11-20"]) {
      await host.mutation(api.formalSwaps.create, {
        authorDisplayName: "Alice",
        kind: "hosting",
        collegeKey: KINGS,
        formalDate: date,
        seats: 1,
        faceValueGbp: 18.5,
        note: "Face value only",
        faceValueConfirmed: true,
        now: NOW,
      })
    }

    await expect(
      host.mutation(api.formalSwaps.create, {
        authorDisplayName: "Alice",
        kind: "hosting",
        collegeKey: KINGS,
        formalDate: "2026-11-21",
        seats: 1,
        note: "Fourth open listing should fail",
        faceValueConfirmed: true,
        now: NOW,
      }),
    ).rejects.toThrow()
  })

  test("reveals contact emails only to the matched pair after acceptance", async () => {
    const t = newTest()
    const host = await as(t, "host@cam.ac.uk")
    const guest = await as(t, "guest@cam.ac.uk")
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
      now: NOW,
    })

    const requestId = await guest.mutation(api.formalSwaps.requestSpot, {
      listingId,
      requesterDisplayName: "Selwyn Guest",
      seatsRequested: 1,
      message: "Would love to join!",
    })

    // Before acceptance: neither side sees the other's email.
    const beforeHost = await host.query(api.formalSwaps.list, { now: NOW })
    expect(beforeHost?.listings[0].incomingRequests[0].contactEmail).toBeUndefined()
    const beforeGuest = await guest.query(api.formalSwaps.list, { now: NOW })
    expect(beforeGuest?.listings[0].myRequest?.contactEmail).toBeUndefined()

    await host.mutation(api.formalSwaps.respondRequest, {
      requestId,
      decision: "accept",
    })

    // After acceptance: host sees guest email; bystander sees nothing (and listing is filled).
    const afterHost = await host.query(api.formalSwaps.list, { now: NOW })
    expect(afterHost?.listings[0].status).toBe("filled")
    expect(afterHost?.listings[0].incomingRequests[0].contactEmail).toBe("guest@cam.ac.uk")

    const afterBystander = await bystander.query(api.formalSwaps.list, { now: NOW })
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
      now: NOW,
    })

    expect(await r1.mutation(api.formalSwaps.report, { listingId, reason: "Markup" })).toEqual({
      hidden: false,
    })
    // Duplicate report from same reporter does not increment count.
    expect(await r1.mutation(api.formalSwaps.report, { listingId, reason: "Markup 2" })).toEqual({
      hidden: false,
    })
    expect(await r2.mutation(api.formalSwaps.report, { listingId, reason: "Resale" })).toEqual({
      hidden: true,
    })

    expect((await r1.query(api.formalSwaps.list, { now: NOW }))?.listings).toHaveLength(0)

    const future = Date.UTC(2027, 0, 10, 12, 0) // >30 days after 2026-11-20
    const purged = await t.mutation(internal.formalSwaps.purgeExpired, { now: future })
    expect(purged).toEqual({ deletedListings: 1 })
  })
})
