import type { Metadata } from "next"
import Link from "next/link"
import { FormalSwapsBoard } from "@/components/organisms/formal-swaps-board"
import { collegeRefs } from "@/lib/colleges"
import { FORMALS_PATH } from "@/lib/formal-paths"
import { pageMetadata } from "@/lib/page-metadata"
import { DISCLAIMER } from "@/lib/site"

const PATH = "/formals/swaps"

export const metadata: Metadata = {
  ...pageMetadata({
    title: "Formal guest spots & swaps",
    description:
      "Verified @cam.ac.uk board for spare formal hall guest spots and college swaps. Face value only; zero payment handling on CAMsocs.",
    path: PATH,
  }),
  robots: { index: false, follow: false },
}

const LINK =
  "underline decoration-muted-foreground/50 underline-offset-4 hover:decoration-foreground"

export default function FormalSwapsPage() {
  const colleges = collegeRefs()
  return (
    <article>
      <header className="border-b bg-card/40">
        <div className="mx-auto flex w-full max-w-7xl flex-col gap-3 px-4 pt-6 pb-7 sm:px-6 sm:pt-8">
          <p className="font-mono text-xs tracking-wider text-muted-foreground uppercase">
            <Link href={FORMALS_PATH} className={LINK}>
              Formals
            </Link>{" "}
            · Guest spots &amp; swaps
          </p>
          <h1 className="font-serif text-4xl font-medium tracking-tight text-balance sm:text-5xl">
            Formal guest spots &amp; swaps
          </h1>
          <p className="max-w-3xl text-lg leading-relaxed text-pretty text-muted-foreground">
            A verified <span className="font-mono text-base">@cam.ac.uk</span> board for spare
            formal hall guest tickets and college swaps. Face value only — CAMsocs never handles
            payments and only shares your email once a match is accepted.
          </p>
        </div>
      </header>

      <div className="mx-auto flex w-full max-w-4xl flex-col gap-10 px-4 py-8 sm:px-6 lg:py-10">
        <FormalSwapsBoard colleges={colleges} />
        <footer className="flex flex-col gap-2 border-t pt-6 text-sm text-muted-foreground">
          <p>
            Listings expire automatically after the formal date and are removed 30 days later. Check
            each college’s formal rules before transferring or sharing tickets.
          </p>
          <p>{DISCLAIMER}</p>
        </footer>
      </div>
    </article>
  )
}
