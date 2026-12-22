import type { Metadata } from "next";
import type { ReactNode } from "react";
import { QueryProvider } from "@/components/shell/query-provider";
import { Sheet } from "@/components/shell/sheet";
import { SkipLink } from "@/components/shell/skip-link";
import { TopBar } from "@/components/shell/top-bar";
import { archivo, archivoExt } from "./fonts";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "DeltaXI", template: "%s | DeltaXI" },
  description: "Your Fantasy Premier League squad, strategies and mini-leagues, worked out from FPL's data.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={`${archivo.variable} ${archivoExt.variable}`}>
      <body>
        <QueryProvider>
          <SkipLink />
          <TopBar />
          <Sheet>{children}</Sheet>
        </QueryProvider>
      </body>
    </html>
  );
}
