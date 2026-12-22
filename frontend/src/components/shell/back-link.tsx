import Link from "next/link";

/** The way back from a detail screen, above its title. */
export function BackLink({ href, children }: { href: string; children: string }) {
  return (
    <Link
      href={href}
      className="inline-flex items-center gap-1.5 text-muted-foreground transition-colors duration-150 hover:text-foreground max-desk:-mt-2.5 max-desk:py-2.5 desk:mb-2.5"
    >
      <svg width="7" height="12" viewBox="0 0 7 12" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
        <path d="M6 1 1 6l5 5" />
      </svg>
      {children}
    </Link>
  );
}
