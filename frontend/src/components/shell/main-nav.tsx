"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { originOf, type Origin } from "@/lib/href";
import { cn } from "@/lib/utils";

const DESTINATIONS = [
  { href: "/", label: "Report" },
  { href: "/strategies", label: "Strategies" },
  { href: "/leagues", label: "Leagues" },
] as const;

const isWithin = (pathname: string, href: string) => pathname === href || pathname.startsWith(`${href}/`);

interface MainNavProps {
  className?: string;
  onNavigate?: () => void;
}

/** The query is known only in the browser on pages built ahead, so until then the path alone decides. */
export const MainNav = (props: MainNavProps) => (
  <Suspense fallback={<Links {...props} opened={{ gw: null }} />}>
    <LinksForQuery {...props} />
  </Suspense>
);

function LinksForQuery(props: MainNavProps) {
  const query = useSearchParams();
  return <Links {...props} opened={originOf((name) => query.get(name))} />;
}

/** A player belongs to the screen they were opened from; every other address to the start of its path. */
function Links({ className, onNavigate, opened }: MainNavProps & { opened: Origin }) {
  const path = usePathname();
  const pathname = isWithin(path, "/players") ? (opened.strategy ? "/strategies" : opened.league ? "/leagues" : "/") : path;
  return (
    <nav aria-label="Main" className={cn("flex gap-1", className)}>
      {DESTINATIONS.map(({ href, label }) => (
        <Link
          key={href}
          href={href}
          onClick={onNavigate}
          aria-current={isWithin(pathname, href) ? "page" : undefined}
          className="flex h-8 items-center rounded-control px-3 font-medium text-muted-foreground transition-colors duration-150 hover:text-foreground aria-[current=page]:bg-card aria-[current=page]:text-foreground"
        >
          {label}
        </Link>
      ))}
    </nav>
  );
}
