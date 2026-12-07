# RFC: Direct Formal Booking, Portal Deep-Links & Guest/Swap Matching (ENG-356)

Status: Proposed (decisions locked 2026-12-07; Phase 1 deep-links implemented in ENG-354)
Owner: Joshua Fehn
Related: ENG-272 (Formal tracker), ENG-353 (Society formals by college), ENG-354 (How-to-book & college alerts)

---

## 1. Problem & Goal

CAMsocs already helps students discover which of the 31 colleges hold formal hall each night (`/formals`), compare rules and prices (`/formals/[slug]`), track their progress (`/formals/tracker`), and spot society-organised formals dining at specific colleges (ENG-353).

Two gaps remain for a student who wants to actually **get a seat**:
1. **Members of a college** want the shortest possible path from CAMsocs to confirming a formal ticket (ideally 1 click).
2. **Non-members of a target college** (e.g. someone who isn't at King's and doesn't know anyone there) want either:
   - a 1-click path into a society-hosted formal at that college,
   - an alert when a society lists one, or
   - a safe way to match with a verified `@cam.ac.uk` host who has spare guest spots or wants a formal swap.

---

## 2. Can CAMsocs integrate directly with Raven / Upay / College Intranets?

**Short answer: No — not for third-party checkout or server-side booking. Yes — for 1-click portal deep-links.**

### Why direct booking into Raven / Upay / college intranets is not possible
- **Raven (University Shibboleth / Entra SSO)** does not grant third-party OAuth scopes to act on a student's behalf inside college meal systems.
- **Upay (Uniware EPOS)** — used by 17 of the 31 colleges — does not offer a public third-party booking API or OAuth delegation for unofficial student apps.
- **College-owned portals** (KiFoMaSy at King's, Wolfson's Dining Portal, Robinson's Meal Booking Website, Emmanuel's Member Portal, Fitzwilliam's College Bills, Selwyn's Meal Booking Portal, St Edmund's DBS, Lucy Cavendish Services, Newnham Food & Drink, plus the 5 intranet-only systems) enforce college-scoped sessions and CSRF protection.
- **Policy & security boundary**: Collecting or proxying a student's Raven/Upay credentials on CAMsocs would violate University IT rules, break CAMsocs's unofficial boundary, and create unacceptable credential liability.

### What CAMsocs CAN do (and already delivers 90% of the 1-click experience)
1. **Direct portal deep-links (ENG-354)**: Every `/formals/[slug]#booking` page links directly to the college's verified booking portal (`https://www.upay.co.uk/` for the 17 Upay colleges, or the college's dedicated portal URL for 9 more; the 5 intranet-only colleges link to their official formal-hall page), alongside the login requirement, opening window, and deadline. A college member clicks once, signs in on their own browser session, and confirms.
2. **Direct society booking links (ENG-354)**: Every society formal row on `/formals`, `/formals/[slug]`, and `/formals/tracker` exposes `bookingUrl` directly (`Book / Sign up ↗`) so students don't have to click through multiple pages.
3. **College formal email alerts (ENG-354 Part B)**: Verified `@cam.ac.uk` members can subscribe to a college and get an email via Resend when a new society formal is listed at that college.
4. **On-site zero-payment Guest & Swap Board (ENG-356 MVP below)**: For students who don't have a host at a target college, CAMsocs hosts a verified `@cam.ac.uk` matching board for spare guest spots and formal swaps.

---

## 3. Agreed Product & Policy Decisions (2026-12-07)

| Decision | Choice | Rationale |
| --- | --- | --- |
| **Payments** | **Zero payment handling on CAMsocs** | RSVP / interest / matching happens on CAMsocs; payment stays external (bank transfer, Fixr, QPay, or college bill). Avoids Stripe Connect onboarding, refunds, disputes, and financial liability. |
| **Access boundary** | **Verified `@cam.ac.uk` accounts only** (`viewer.isCamVerified \|\| viewer.isBroker`) | Matches `/formals/tracker` leaderboard and `cam_only` events; keeps college guest rules respected and sharply limits spam. |
| **Moderation** | **Instant publish + guardrails** | Face-value-only rule, automatic expiry once the formal date passes, strict per-user rate/open-post limits, and 1-click report/hide (auto-hides after threshold or broker review). |
| **Rollout** | **RFC + immediate MVP implementation** | Phased cleanly behind widen-migrate-narrow Convex schema additions. |

---

## 4. MVP Architecture: Verified `@cam.ac.uk` Formal Guest & Swap Board

### 4.1 User flows
1. **Post a listing** (`/formals/swaps` or inline from `/formals/[slug]`):
   - Two kinds:
     - `hosting`: *"I'm at [College] and can host N guests on [Date]"* (host states face-value guest price if known, optional note on dress/timing, never a markup).
     - `seeking`: *"Looking for a host or swap at [College] (around [Date])"* (optional: *"Can host back at [My College]"*).
   - Fields: `kind` (`"hosting" | "seeking"`), `collegeKey` (validated against the 31 colleges), `offerCollegeKey` (optional, for swaps), `formalDate` (`YYYY-MM-DD`, must be today or within next 60 days), `seats` (`1–4`), `faceValueGbp` (optional number, capped at £120), `note` (≤ 400 chars, no URLs/emails/phones required — contact happens via claimed match).
   - **Limits**: At most **3 active open posts** per verified user at once; rate-limited to **5 posts per 24 hours**.
2. **Express interest / request a spot**:
   - Another verified `@cam.ac.uk` member clicks **"Request spot"** / **"Offer to host"** with a short note (≤ 280 chars).
   - A `formalMatchRequests` row is created (`status: "pending"`).
   - The poster sees incoming requests on their post and can **Accept** or **Decline**.
   - **Privacy-preserving handoff**: Neither student's `@cam.ac.uk` email is shown publicly on the board. Only when the poster clicks **Accept** does CAMsocs send a one-off introduction email (via Resend) or reveal the `@cam.ac.uk` contact to the matched pair so they can coordinate directly and book via the college's official portal.
3. **Auto-expiry & withdrawal**:
   - Posts automatically stop appearing in public queries once `formalDate < today` (London time) and are pruned by the daily retention cron 30 days after `formalDate`.
   - Authors can close/delete their own posts at any time (`status: "closed"` or hard delete).
4. **Anti-scalping & moderation**:
   - Explicit checkbox on post creation: *"Face value only — no profit or resale markup; I will attend with my guest(s) if college rules require it."*
   - Any verified `@cam.ac.uk` user can click **Report** on a post (`formalPostReports`, deduplicated per reporter).
   - A post reaching **2 distinct reports** is automatically hidden (`hidden: true`) pending broker review in `/dashboard`.

### 4.2 Convex Schema (widen-only, additive tables)

```ts
// convex/schema.ts (all new tables — zero changes to existing tables)
formalListings: defineTable({
  authorUserId: v.string(),
  authorDisplayName: v.string(), // 2–24 chars, same validator as formalProfiles
  kind: v.union(v.literal("hosting"), v.literal("seeking")),
  collegeKey: v.string(),
  offerCollegeKey: v.optional(v.string()),
  formalDate: v.string(), // YYYY-MM-DD
  seats: v.number(), // 1..4
  faceValueGbp: v.optional(v.number()),
  note: v.string(), // <= 400 chars
  status: v.union(v.literal("open"), v.literal("filled"), v.literal("closed")),
  hidden: v.boolean(),
  reportCount: v.number(),
  createdAt: v.number(),
  updatedAt: v.number(),
})
  .index("by_status_and_date", ["status", "formalDate"])
  .index("by_college_and_status", ["collegeKey", "status", "formalDate"])
  .index("by_author", ["authorUserId", "createdAt"])

formalListingRequests: defineTable({
  listingId: v.id("formalListings"),
  requesterUserId: v.string(),
  requesterDisplayName: v.string(),
  seatsRequested: v.number(), // 1..4
  message: v.string(), // <= 280 chars
  status: v.union(v.literal("pending"), v.literal("accepted"), v.literal("declined"), v.literal("withdrawn")),
  createdAt: v.number(),
  updatedAt: v.number(),
})
  .index("by_listing", ["listingId", "createdAt"])
  .index("by_requester", ["requesterUserId", "createdAt"])
  .index("by_listing_and_requester", ["listingId", "requesterUserId"])

formalListingReports: defineTable({
  listingId: v.id("formalListings"),
  reporterUserId: v.string(),
  reason: v.string(), // <= 280 chars
  createdAt: v.number(),
})
  .index("by_listing_and_reporter", ["listingId", "reporterUserId"])
```

### 4.3 Privacy & Compliance (GDPR / Record of Processing)
- **New processing activity P14** (to be added to `docs/compliance/record-of-processing.md` and `/privacy`):
  - **Purpose**: Let verified `@cam.ac.uk` members coordinate face-value formal hall guest spots and swaps.
  - **Lawful basis**: Art 6(1)(b) (service requested by the member).
  - **Data**: Display name (non-CRSid, non-email), college choice, formal date, short note, and (only upon mutual acceptance) `@cam.ac.uk` email handoff between the two matched members.
  - **Visibility**: Strictly signed-in verified `@cam.ac.uk` members only — never indexed by search engines (`robots: noindex` or client-only hydrated after auth, matching `/formals/tracker`), never visible to signed-out visitors.
  - **Retention (R17)**: Listings, requests, and reports are automatically purged **30 days after `formalDate`** by `formal-swaps-purge-daily`; users can close their own listings immediately.

---

## 5. Phased Rollout

1. **Phase 1 (ENG-354 Part A — in progress)**: Structured `bookingPortal` for all 31 colleges + direct `Book / Sign up ↗` links on society formal rows + `/guides/formal-hall#booking-systems`.
2. **Phase 2 (ENG-354 Part B)**: `formalAlerts` Convex table + daily Resend alert cron + *"Alert me for society formals at [College]"* toggle on `/formals/[slug]` and `/formals/tracker` + privacy/retention docs.
3. **Phase 3 (ENG-356 MVP)**: `formalListings` + `formalListingRequests` + `formalListingReports` in Convex, `/formals/swaps` verified `@cam.ac.uk` board, Resend match-acceptance intro email, auto-expiry + 30-day retention cron, and `docs/compliance/record-of-processing.md` (P14) + `/privacy` updates.
