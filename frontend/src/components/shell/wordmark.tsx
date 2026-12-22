import Link from "next/link";

export function Wordmark({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <Link
      href="/"
      onClick={onNavigate}
      className="flex items-center gap-[9px] rounded-chip text-[17px] font-bold tracking-[-0.01em] [font-stretch:var(--wide)]"
    >
      <svg width="20" height="18" viewBox="0 0 20 18" aria-hidden="true">
        <path className="fill-mine" d="M10 0 20 18H0z" />
        <path className="fill-background" d="m10 7.4 4 7.2H6z" />
      </svg>
      DeltaXI
    </Link>
  );
}
