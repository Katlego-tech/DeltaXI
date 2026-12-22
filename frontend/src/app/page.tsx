import type { Metadata } from "next";
import { ReportScreen } from "@/components/report/report-screen";
import { firstOf } from "@/lib/href";

export const metadata: Metadata = { title: "Report" };

export default async function ReportPage({ searchParams }: PageProps<"/">) {
  return <ReportScreen gw={firstOf((await searchParams).gw)} />;
}
