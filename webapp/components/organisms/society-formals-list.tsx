"use client"

import { useConvexAuth } from "convex/react"
import { useMemo, useState } from "react"
import { SocietyFormalRow } from "@/components/molecules/society-formal-row"
import { useUpcomingSocietyFormals } from "@/hooks/convex/formals"
import { collegesWithSocietyFormals, type MatchedSocietyFormal } from "@/lib/formal-events"

const PILL_BASE =
  "inline-flex min-h-9 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-ring"
const PILL_ACTIVE = "border-foreground bg-foreground text-background"
const PILL_IDLE =
  "border-border bg-background text-foreground hover:border-foreground/30 hover:bg-muted/60"

/**
 * Upcoming society-organised formals on `/formals` (ENG-353): shows which
 * college hall each formal dines in (when matched) and lets a visitor filter
 * by college to find an indirect way into a college where they have no host.
 */
export function SocietyFormalsList({
  items,
  limit = 24,
  empty,
}: {
  items: readonly MatchedSocietyFormal[]
  limit?: number
  empty: string
}) {
  const { isAuthenticated } = useConvexAuth()
  const liveItems = useUpcomingSocietyFormals(isAuthenticated)
  const activeItems = isAuthenticated && liveItems !== undefined ? liveItems : items

  const [selectedCollegeKey, setSelectedCollegeKey] = useState<string | null>(null)
  const collegeOptions = useMemo(() => collegesWithSocietyFormals(activeItems), [activeItems])

  const filtered = useMemo(() => {
    if (!selectedCollegeKey) return activeItems
    return activeItems.filter((item) => item.college?.key === selectedCollegeKey)
  }, [activeItems, selectedCollegeKey])

  if (activeItems.length === 0) {
    return <p className="text-sm text-muted-foreground">{empty}</p>
  }

  return (
    <div className="flex flex-col gap-3">
      {collegeOptions.length > 0 && (
        <fieldset
          aria-label="Filter society formals by college"
          className="flex flex-wrap gap-1.5 border-0 p-0"
        >
          <button
            type="button"
            onClick={() => setSelectedCollegeKey(null)}
            aria-pressed={selectedCollegeKey === null}
            className={`${PILL_BASE} ${selectedCollegeKey === null ? PILL_ACTIVE : PILL_IDLE}`}
          >
            All ({activeItems.length})
          </button>
          {collegeOptions.map(({ college, count }) => {
            const active = selectedCollegeKey === college.key
            return (
              <button
                key={college.key}
                type="button"
                onClick={() => setSelectedCollegeKey(active ? null : college.key)}
                aria-pressed={active}
                className={`${PILL_BASE} ${active ? PILL_ACTIVE : PILL_IDLE}`}
              >
                {college.shortName}
                <span className="font-mono text-[11px] opacity-75">{count}</span>
              </button>
            )
          })}
        </fieldset>
      )}

      <ul className="flex flex-col divide-y rounded-xl border text-sm">
        {filtered.slice(0, limit).map((item) => (
          <SocietyFormalRow key={item.event.key} item={item} />
        ))}
      </ul>
    </div>
  )
}
