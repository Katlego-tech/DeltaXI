"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "@/lib/utils";

const DESTINATIONS = [
  { href: "/", label: "Report" },
  { href: "/strategies", label: "Strategies" },
  { href: "/leagues", label: "Leagues" },
] as const;

const isWithin = (pathname: string, href: string) => pathname === href || pathname.startsWith(`${href}/`);

export function MainNav({ className, onNavigate }: { className?: string; onNavigate?: () => void }) {
  const pathname = usePathname();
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
