import { ArrowUpRightIcon } from "lucide-react"
import Link from "next/link"
import { ExternalLink } from "@/components/molecules/external-link"
import { formatEventWhen } from "@/lib/calendar"
import type { MatchedSocietyFormal } from "@/lib/formal-events"
import { formalCollegePath } from "@/lib/formal-paths"

/**
 * One row of a society-organised formal list (ENG-353, ENG-354): when it runs,
 * its CAMsocs event page, the hosting society, — when `showCollege` is true —
 * a badge linking the college hall it dines in, and a direct "Book / Sign up"
 * link when the society published a `bookingUrl`.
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
    <li className="flex flex-col gap-1.5 px-4 py-3 sm:flex-row sm:items-baseline sm:gap-4">
      <span className="shrink-0 font-mono text-xs text-muted-foreground tabular-nums sm:w-44">
        {formatEventWhen(event)}
      </span>
      <div className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2 gap-y-1">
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
      {event.bookingUrl && (
        <ExternalLink
          href={event.bookingUrl}
          className="inline-flex shrink-0 items-center gap-1 self-start rounded-md border px-2.5 py-1 text-xs font-medium text-brand-text transition-colors duration-150 hover:border-foreground/30 hover:bg-muted/60 sm:self-baseline"
        >
          Book / Sign up
          <ArrowUpRightIcon aria-hidden className="size-3.5" />
        </ExternalLink>
      )}
    </li>
  )
}
