"use client"

import { BellIcon, BellRingIcon } from "lucide-react"
import Link from "next/link"
import { useState } from "react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { formalErrorMessage, useFormalAlerts, useToggleFormalAlert } from "@/hooks/convex/formals"
import { linkProps } from "@/lib/crawl-traps"
import { formalCollegePath } from "@/lib/formal-paths"

/**
 * One-click email alert toggle on `/formals/<slug>#society-formals` (ENG-354):
 * notifies verified `@cam.ac.uk` members when a society lists a formal at this
 * college. Client-only so all 31 college pages stay statically prerendered.
 */
export function FormalAlertToggle({
  collegeKey,
  collegeSlug,
  collegeShortName,
}: {
  collegeKey: string
  collegeSlug: string
  collegeShortName: string
}) {
  const alerts = useFormalAlerts()
  const toggleAlert = useToggleFormalAlert()
  const [pending, setPending] = useState(false)

  // Signed out or loading: offer a clean sign-in link (zero layout shift).
  if (!alerts) {
    const signInHref = `/sign-in?cam=1&next=${encodeURIComponent(formalCollegePath(collegeSlug))}`
    return (
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border bg-card/40 px-4 py-3 text-sm">
        <span className="text-muted-foreground">
          Want an email when a society lists a formal at {collegeShortName}?
        </span>
        <Button asChild variant="outline" size="sm">
          <Link {...linkProps(signInHref)}>
            <BellIcon data-icon="inline-start" aria-hidden />
            Sign in with @cam.ac.uk for alerts
          </Link>
        </Button>
      </div>
    )
  }

  if (!alerts.canSubscribe) {
    return (
      <p className="text-xs text-muted-foreground">
        Society formal email alerts are available for verified @cam.ac.uk accounts.
      </p>
    )
  }

  const subscribed = alerts.collegeKeys.includes(collegeKey)

  async function onToggle() {
    setPending(true)
    try {
      await toggleAlert({ collegeKey, enabled: !subscribed })
      toast.success(
        subscribed
          ? `Alerts off for ${collegeShortName}.`
          : `We’ll email you when a society lists a formal at ${collegeShortName}.`,
      )
    } catch (error) {
      toast.error(formalErrorMessage(error))
    } finally {
      setPending(false)
    }
  }

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border bg-card/40 px-4 py-3 text-sm">
      <span className="text-muted-foreground">
        {subscribed
          ? `You’ll get an email when a society lists a formal at ${collegeShortName}.`
          : `Get an email when a society lists a formal at ${collegeShortName}.`}
      </span>
      <Button
        type="button"
        variant={subscribed ? "default" : "outline"}
        size="sm"
        disabled={pending}
        aria-pressed={subscribed}
        onClick={onToggle}
      >
        {subscribed ? (
          <>
            <BellRingIcon data-icon="inline-start" aria-hidden />
            Alert on
          </>
        ) : (
          <>
            <BellIcon data-icon="inline-start" aria-hidden />
            Alert me
          </>
        )}
      </Button>
    </div>
  )
}
