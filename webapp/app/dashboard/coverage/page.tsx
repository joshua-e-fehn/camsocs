import type { Metadata } from "next"
import { BrokerCoverage } from "@/components/organisms/broker-coverage"
import { collegeRefs } from "@/lib/colleges"

export const metadata: Metadata = { title: "Coverage" }

export default function CoveragePage() {
  return <BrokerCoverage colleges={collegeRefs()} />
}
