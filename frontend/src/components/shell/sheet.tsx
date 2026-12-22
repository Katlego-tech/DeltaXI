import type { ReactNode } from "react";

/** The white sheet every screen is drawn on. */
export function Sheet({ children }: { children: ReactNode }) {
  return (
    <main
      id="main"
      tabIndex={-1}
      className="mx-(--sheet-inset) mb-(--sheet-inset) min-h-[calc(100dvh-var(--bar)-var(--sheet-inset))] rounded-t-sheet bg-card px-(--sheet-pad) pt-5 pb-(--sheet-pad) text-card-foreground outline-none desk:rounded-b-sheet desk:pt-(--sheet-pad)"
    >
      {children}
    </main>
  );
}
