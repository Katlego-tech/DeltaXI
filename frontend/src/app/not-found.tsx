import type { Metadata } from "next";
import { ErrorPanel, INVALID_ADDRESS } from "@/components/shell/error-state";

export const metadata: Metadata = { title: "Address not valid" };

export default function NotFound() {
  return <ErrorPanel {...INVALID_ADDRESS} />;
}
