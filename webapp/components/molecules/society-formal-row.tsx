import Link from "next/link"
import { formatEventWhen } from "@/lib/calendar"
import type { MatchedSocietyFormal } from "@/lib/formal-events"
import { formalCollegePath } from "@/lib/formal-paths"

/**
 * One row of a society-organised formal list (ENG-353): when it runs, its
 * CAMsocs event page, the hosting society and — when `showCollege` is true —
 * a badge linking the college hall it dines in.
 */
export function SocietyFormalRow({
  item,
  showCollege = true,
}: {
  item: MatchedSocietyFormal
  showCollege?: boolean
}) {
  const { event, college } = item
  return (
    <li className="flex flex-col gap-1 px-4 py-3 sm:flex-row sm:items-baseline sm:gap-4">
      <span className="shrink-0 font-mono text-xs text-muted-foreground tabular-nums sm:w-44">
        {formatEventWhen(event)}
      </span>
      <div className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <Link
          href={`/events/${event.key}`}
          className="font-medium underline-offset-4 hover:underline"
        >
          {event.title}
        </Link>
        {event.organisers[0] && (
          <span className="text-muted-foreground">
            {"· "}
            <Link
              href={`/societies/${event.organisers[0].slug}`}
              className="underline-offset-4 hover:underline"
            >
              {event.organisers[0].name}
            </Link>
          </span>
        )}
        {showCollege && college ? (
          <Link
            href={formalCollegePath(college.slug)}
            className="inline-flex items-center rounded-md bg-muted px-2 py-0.5 text-xs font-medium text-foreground underline-offset-4 hover:underline"
          >
            at {college.shortName}
          </Link>
        ) : (
          event.venueText && (
            <span className="text-xs text-muted-foreground">· {event.venueText}</span>
          )
        )}
      </div>
    </li>
  )
}
