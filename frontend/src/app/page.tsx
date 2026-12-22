import type { Metadata } from "next";
import { ReportScreen } from "@/components/report/report-screen";

export const metadata: Metadata = { title: "Report" };

export default async function ReportPage({ searchParams }: PageProps<"/">) {
  const { gw } = await searchParams;
  return <ReportScreen gw={(Array.isArray(gw) ? gw[0] : gw) ?? null} />;
}
