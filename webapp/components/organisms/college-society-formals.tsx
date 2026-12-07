"use client"

import Link from "next/link"
import { useMemo } from "react"
import { FormalAlertToggle } from "@/components/molecules/formal-alert-toggle"
import { SocietyFormalRow } from "@/components/molecules/society-formal-row"
import { useUpcomingSocietyFormals } from "@/hooks/convex/formals"
import { societyFormalsForCollege } from "@/lib/formal-events"
import { FORMALS_PATH } from "@/lib/formal-paths"

const LINK =
  "underline decoration-muted-foreground/50 underline-offset-4 hover:decoration-foreground"

/**
 * Upcoming society-organised formals dining at one college (ENG-353), read in
 * the browser after hydration so `/formals/<slug>` stays statically prerendered.
 */
export function CollegeSocietyFormals({
  collegeKey,
  collegeSlug,
  collegeShortName,
}: {
  collegeKey: string
  collegeSlug: string
  collegeShortName: string
}) {
  const upcoming = useUpcomingSocietyFormals()
  const matching = useMemo(
    () => (upcoming ? societyFormalsForCollege(upcoming, collegeKey) : undefined),
    [upcoming, collegeKey],
  )

  return (
    <div className="flex flex-col gap-3">
      <FormalAlertToggle
        collegeKey={collegeKey}
        collegeSlug={collegeSlug}
        collegeShortName={collegeShortName}
      />
      {matching === undefined ? (
        <p className="text-sm text-muted-foreground">
          Checking upcoming society formals at {collegeShortName}…
        </p>
      ) : matching.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No society has listed a formal at {collegeShortName} in the next eight weeks. Browse{" "}
          <Link href={`${FORMALS_PATH}#society-formals`} className={LINK}>
            all upcoming society formals
          </Link>{" "}
          or the{" "}
          <Link href="/events?type=formal" prefetch={false} className={LINK}>
            formals calendar
          </Link>
          .
        </p>
      ) : (
        <div className="flex flex-col gap-2">
          <ul className="flex flex-col divide-y rounded-xl border text-sm">
            {matching.map((item) => (
              <SocietyFormalRow key={item.event.key} item={item} showCollege={false} />
            ))}
          </ul>
          <p className="text-xs text-muted-foreground">
            Eligibility and guest rules are set by the hosting society — open the event or society
            listing to check whether non-members can sign up.
          </p>
        </div>
      )}
    </div>
  )
}
