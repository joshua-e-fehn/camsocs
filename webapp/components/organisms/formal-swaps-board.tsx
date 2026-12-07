"use client"

import { useConvexAuth } from "convex/react"
import { ArrowRightIcon, FlagIcon, LockIcon, PlusIcon } from "lucide-react"
import Link from "next/link"
import { useMemo, useState } from "react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import { Textarea } from "@/components/ui/textarea"
import {
  type FormalSwapListing,
  useCloseFormalSwap,
  useCreateFormalSwap,
  useFormalSwaps,
  useReportFormalSwap,
  useRequestFormalSpot,
  useRespondFormalRequest,
} from "@/hooks/convex/formal-swaps"
import { formalErrorMessage } from "@/hooks/convex/formals"
import { formatDate, londonIsoDate } from "@/lib/calendar"
import type { CollegeRef } from "@/lib/colleges"
import { linkProps } from "@/lib/crawl-traps"
import { formalCollegePath } from "@/lib/formal-paths"

const SWAPS_SIGN_IN = "/sign-in?cam=1&next=/formals/swaps"

/**
 * Verified @cam.ac.uk formal guest-spot and swap board (/formals/swaps,
 * ENG-356). Zero payment handling on CAMsocs; face-value only; contact email
 * revealed only to the matched pair after mutual acceptance.
 */
export function FormalSwapsBoard({ colleges }: { colleges: readonly CollegeRef[] }) {
  const { isAuthenticated } = useConvexAuth()
  const [collegeFilter, setCollegeFilter] = useState<string>("")
  const [kindFilter, setKindFilter] = useState<"all" | "hosting" | "seeking">("all")
  const [showForm, setShowForm] = useState(false)

  const collegeByKey = useMemo(() => new Map(colleges.map((c) => [c.key, c])), [colleges])

  const data = useFormalSwaps({
    ...(collegeFilter ? { collegeKey: collegeFilter } : {}),
    ...(kindFilter !== "all" ? { kind: kindFilter } : {}),
  })

  if (!isAuthenticated) {
    return (
      <div className="flex flex-col gap-4 rounded-xl border p-6 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-start gap-3">
          <LockIcon aria-hidden className="mt-1 size-5 shrink-0 text-muted-foreground" />
          <div className="flex flex-col gap-1">
            <p className="font-serif text-xl font-medium">Verified @cam.ac.uk members only</p>
            <p className="max-w-xl text-sm text-muted-foreground">
              Sign in with your Cambridge email to browse or post spare formal guest spots and
              swaps. Face value only; contact details stay hidden until a match is accepted.
            </p>
          </div>
        </div>
        <Button asChild className="min-h-11 self-start sm:self-center">
          <Link {...linkProps(SWAPS_SIGN_IN)}>
            Sign in with @cam.ac.uk
            <ArrowRightIcon data-icon="inline-end" aria-hidden />
          </Link>
        </Button>
      </div>
    )
  }

  if (data === undefined) {
    return (
      <div
        role="status"
        className="flex items-center gap-3 rounded-xl border p-6 text-sm text-muted-foreground"
      >
        <Spinner className="size-4" />
        Loading guest spots and swaps…
      </div>
    )
  }

  if (!data || !data.canUse) {
    return (
      <div className="rounded-xl border p-6 text-sm text-muted-foreground">
        This board is restricted to verified <span className="font-mono">@cam.ac.uk</span> accounts.
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Filter by college"
            value={collegeFilter}
            onChange={(e) => setCollegeFilter(e.target.value)}
            className="h-9 rounded-lg border bg-background px-3 text-sm"
          >
            <option value="">All 31 colleges</option>
            {colleges.map((c) => (
              <option key={c.key} value={c.key}>
                {c.shortName}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by listing type"
            value={kindFilter}
            onChange={(e) => setKindFilter(e.target.value as "all" | "hosting" | "seeking")}
            className="h-9 rounded-lg border bg-background px-3 text-sm"
          >
            <option value="all">Hosting &amp; seeking</option>
            <option value="hosting">Hosting guests</option>
            <option value="seeking">Seeking a host</option>
          </select>
        </div>

        <Button type="button" onClick={() => setShowForm((v) => !v)}>
          <PlusIcon data-icon="inline-start" aria-hidden />
          {showForm ? "Hide form" : "Post a guest spot or swap"}
        </Button>
      </div>

      {showForm && <NewListingForm colleges={colleges} onCreated={() => setShowForm(false)} />}

      {data.listings.length === 0 ? (
        <p className="rounded-xl border p-6 text-sm text-muted-foreground">
          No open guest spots or swaps match these filters yet. Post one above to get started.
        </p>
      ) : (
        <ul className="flex flex-col gap-4">
          {data.listings.map((listing) => (
            <ListingCard key={listing.id} listing={listing} collegeByKey={collegeByKey} />
          ))}
        </ul>
      )}
    </div>
  )
}

function NewListingForm({
  colleges,
  onCreated,
}: {
  colleges: readonly CollegeRef[]
  onCreated: () => void
}) {
  const createListing = useCreateFormalSwap()
  const [kind, setKind] = useState<"hosting" | "seeking">("hosting")
  const [authorDisplayName, setAuthorDisplayName] = useState("")
  const [collegeKey, setCollegeKey] = useState(colleges[0]?.key ?? "")
  const [offerCollegeKey, setOfferCollegeKey] = useState("")
  const [formalDate, setFormalDate] = useState(() => londonIsoDate(Date.now()))
  const [seats, setSeats] = useState(1)
  const [faceValueGbp, setFaceValueGbp] = useState("")
  const [note, setNote] = useState("")
  const [faceValueConfirmed, setFaceValueConfirmed] = useState(false)
  const [submitting, setSubmitting] = useState(false)

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault()
    setSubmitting(true)
    try {
      const parsedPrice = faceValueGbp.trim() === "" ? undefined : Number(faceValueGbp)
      await createListing({
        authorDisplayName,
        kind,
        collegeKey,
        ...(offerCollegeKey ? { offerCollegeKey } : {}),
        formalDate,
        seats,
        ...(parsedPrice !== undefined ? { faceValueGbp: parsedPrice } : {}),
        note,
        faceValueConfirmed,
      })
      toast.success("Listing posted.")
      onCreated()
    } catch (error) {
      toast.error(formalErrorMessage(error))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4 rounded-xl border bg-card/40 p-5">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1 text-sm">
          <span className="font-medium">Type</span>
          <select
            value={kind}
            onChange={(e) => setKind(e.target.value as "hosting" | "seeking")}
            className="h-9 rounded-lg border bg-background px-3 text-sm"
          >
            <option value="hosting">I can host guest(s) at my college</option>
            <option value="seeking">I’m looking for a host / swap</option>
          </select>
        </label>
        <div className="flex flex-col gap-1 text-sm">
          <label htmlFor="swap-display-name" className="font-medium">
            Your display name (not your CRSid)
          </label>
          <Input
            id="swap-display-name"
            required
            minLength={2}
            maxLength={24}
            placeholder="e.g. Alex (Pembroke)"
            value={authorDisplayName}
            onChange={(e) => setAuthorDisplayName(e.target.value)}
          />
        </div>
        <label className="flex flex-col gap-1 text-sm">
          <span className="font-medium">
            {kind === "hosting" ? "College hall" : "College you want to visit"}
          </span>
          <select
            value={collegeKey}
            onChange={(e) => setCollegeKey(e.target.value)}
            className="h-9 rounded-lg border bg-background px-3 text-sm"
          >
            {colleges.map((c) => (
              <option key={c.key} value={c.key}>
                {c.name}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm">
          <span className="font-medium">Can host back at (optional, for swaps)</span>
          <select
            value={offerCollegeKey}
            onChange={(e) => setOfferCollegeKey(e.target.value)}
            className="h-9 rounded-lg border bg-background px-3 text-sm"
          >
            <option value="">None</option>
            {colleges.map((c) => (
              <option key={c.key} value={c.key}>
                {c.name}
              </option>
            ))}
          </select>
        </label>
        <div className="flex flex-col gap-1 text-sm">
          <label htmlFor="swap-formal-date" className="font-medium">
            Formal date
          </label>
          <Input
            id="swap-formal-date"
            required
            type="date"
            value={formalDate}
            onChange={(e) => setFormalDate(e.target.value)}
          />
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div className="flex flex-col gap-1 text-sm">
            <label htmlFor="swap-seats" className="font-medium">
              Seats (1–4)
            </label>
            <Input
              id="swap-seats"
              required
              type="number"
              min={1}
              max={4}
              value={seats}
              onChange={(e) => setSeats(Number(e.target.value))}
            />
          </div>
          <div className="flex flex-col gap-1 text-sm">
            <label htmlFor="swap-price" className="font-medium">
              Face value (£, opt.)
            </label>
            <Input
              id="swap-price"
              type="number"
              min={0}
              max={120}
              step="0.01"
              placeholder="e.g. 18.50"
              value={faceValueGbp}
              onChange={(e) => setFaceValueGbp(e.target.value)}
            />
          </div>
        </div>
      </div>

      <div className="flex flex-col gap-1 text-sm">
        <label htmlFor="swap-note" className="font-medium">
          Note (dress code, timing, dietary cutoff — no email needed)
        </label>
        <Textarea
          id="swap-note"
          maxLength={400}
          rows={2}
          placeholder="Optional note for guests or hosts…"
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
      </div>

      <label className="flex items-start gap-2.5 text-sm">
        <input
          type="checkbox"
          required
          checked={faceValueConfirmed}
          onChange={(e) => setFaceValueConfirmed(e.target.checked)}
          className="mt-1"
        />
        <span className="text-muted-foreground">
          Face value only (no resale markup). Payment is handled directly between us, never through
          CAMsocs.
        </span>
      </label>

      <div className="flex justify-end">
        <Button type="submit" disabled={submitting}>
          {submitting ? "Posting…" : "Post listing"}
        </Button>
      </div>
    </form>
  )
}

function ListingCard({
  listing,
  collegeByKey,
}: {
  listing: FormalSwapListing
  collegeByKey: ReadonlyMap<string, CollegeRef>
}) {
  const closeListing = useCloseFormalSwap()
  const requestSpot = useRequestFormalSpot()
  const respondRequest = useRespondFormalRequest()
  const reportListing = useReportFormalSwap()

  const [showRequest, setShowRequest] = useState(false)
  const [displayName, setDisplayName] = useState("")
  const [seatsRequested, setSeatsRequested] = useState(1)
  const [message, setMessage] = useState("")
  const [busy, setBusy] = useState(false)

  const college = collegeByKey.get(listing.collegeKey)
  const offerCollege = listing.offerCollegeKey ? collegeByKey.get(listing.offerCollegeKey) : null

  async function onRequest(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    try {
      await requestSpot({
        listingId: listing.id,
        requesterDisplayName: displayName,
        seatsRequested,
        message,
      })
      toast.success("Request sent. Your email stays private until accepted.")
      setShowRequest(false)
    } catch (error) {
      toast.error(formalErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  async function onReport() {
    setBusy(true)
    try {
      const res = await reportListing({
        listingId: listing.id,
        reason: "Reported for scalping or misuse",
      })
      toast.success(res.hidden ? "Listing hidden for review." : "Report recorded.")
    } catch (error) {
      toast.error(formalErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <li className="flex flex-col gap-3 rounded-xl border p-4 text-sm">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="flex flex-wrap items-baseline gap-2">
          <span className="rounded-md bg-muted px-2 py-0.5 font-mono text-xs uppercase">
            {listing.kind === "hosting" ? "Hosting guests" : "Seeking host"}
          </span>
          <span className="font-medium">
            {college ? (
              <Link
                href={formalCollegePath(college.slug)}
                className="underline-offset-4 hover:underline"
              >
                {college.name}
              </Link>
            ) : (
              listing.collegeKey
            )}
          </span>
          <span className="font-mono text-xs text-muted-foreground tabular-nums">
            {formatDate(listing.formalDate)}
          </span>
        </div>
        <div className="flex items-center gap-2 font-mono text-xs text-muted-foreground tabular-nums">
          <span>
            {listing.seats} {listing.seats === 1 ? "seat" : "seats"}
          </span>
          {listing.faceValueGbp !== undefined && <span>· £{listing.faceValueGbp.toFixed(2)}</span>}
          {listing.status !== "open" && (
            <span className="rounded bg-muted px-1.5 py-0.5 uppercase">{listing.status}</span>
          )}
        </div>
      </div>

      <p className="text-muted-foreground">
        Posted by <span className="font-medium text-foreground">{listing.authorDisplayName}</span>
        {offerCollege && (
          <>
            {" · "}can host back at <span className="font-medium">{offerCollege.shortName}</span>
          </>
        )}
      </p>

      {listing.note && <p className="text-pretty">{listing.note}</p>}

      {listing.isMine ? (
        <div className="flex flex-col gap-2 border-t pt-3">
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono text-xs text-muted-foreground uppercase">
              Incoming requests ({listing.incomingRequests.length})
            </span>
            {listing.status === "open" && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={busy}
                onClick={async () => {
                  setBusy(true)
                  try {
                    await closeListing({ listingId: listing.id })
                    toast.success("Listing closed.")
                  } catch (error) {
                    toast.error(formalErrorMessage(error))
                  } finally {
                    setBusy(false)
                  }
                }}
              >
                Close listing
              </Button>
            )}
          </div>
          {listing.incomingRequests.map((req) => (
            <div
              key={req.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-card/40 p-3"
            >
              <div className="flex flex-col gap-0.5">
                <span className="font-medium">
                  {req.requesterDisplayName} ({req.seatsRequested}{" "}
                  {req.seatsRequested === 1 ? "seat" : "seats"}) · {req.status}
                </span>
                {req.message && <span className="text-muted-foreground">{req.message}</span>}
                {req.contactEmail && (
                  <span className="font-mono text-xs text-brand-text">
                    Matched email: {req.contactEmail}
                  </span>
                )}
              </div>
              {req.status === "pending" && (
                <div className="flex gap-2">
                  <Button
                    type="button"
                    size="sm"
                    disabled={busy}
                    onClick={async () => {
                      setBusy(true)
                      try {
                        await respondRequest({ requestId: req.id, decision: "accept" })
                        toast.success("Accepted! Contact emails shared.")
                      } catch (error) {
                        toast.error(formalErrorMessage(error))
                      } finally {
                        setBusy(false)
                      }
                    }}
                  >
                    Accept
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={busy}
                    onClick={async () => {
                      setBusy(true)
                      try {
                        await respondRequest({ requestId: req.id, decision: "decline" })
                        toast.success("Declined.")
                      } catch (error) {
                        toast.error(formalErrorMessage(error))
                      } finally {
                        setBusy(false)
                      }
                    }}
                  >
                    Decline
                  </Button>
                </div>
              )}
            </div>
          ))}
        </div>
      ) : (
        <div className="flex flex-col gap-2 border-t pt-3">
          {listing.myRequest ? (
            <div className="rounded-lg border bg-card/40 p-3">
              <p className="font-medium">Your request: {listing.myRequest.status}</p>
              {listing.myRequest.contactEmail && (
                <p className="font-mono text-xs text-brand-text">
                  Matched email: {listing.myRequest.contactEmail}
                </p>
              )}
            </div>
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setShowRequest((v) => !v)}
              >
                {listing.kind === "hosting" ? "Request spot" : "Offer to host"}
              </Button>
              <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={onReport}>
                <FlagIcon data-icon="inline-start" aria-hidden />
                Report
              </Button>
            </div>
          )}

          {showRequest && !listing.myRequest && (
            <form onSubmit={onRequest} className="flex flex-col gap-2 rounded-lg border p-3">
              <div className="grid gap-2 sm:grid-cols-2">
                <Input
                  required
                  minLength={2}
                  maxLength={24}
                  placeholder="Your display name"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                />
                <Input
                  required
                  type="number"
                  min={1}
                  max={listing.seats}
                  value={seatsRequested}
                  onChange={(e) => setSeatsRequested(Number(e.target.value))}
                />
              </div>
              <Textarea
                maxLength={280}
                rows={2}
                placeholder="Short note (e.g. college, dietary needs)…"
                value={message}
                onChange={(e) => setMessage(e.target.value)}
              />
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setShowRequest(false)}
                >
                  Cancel
                </Button>
                <Button type="submit" size="sm" disabled={busy}>
                  Send request
                </Button>
              </div>
            </form>
          )}
        </div>
      )}
    </li>
  )
}
