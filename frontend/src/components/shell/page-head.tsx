import type { ReactNode } from "react";

export function PageHead({ title, stamp, children }: { title: ReactNode; stamp?: string; children?: ReactNode }) {
  return (
    <div className="desk:flex desk:items-start desk:justify-between desk:gap-8">
      <div>
        <h1 className="role-title">{title}</h1>
        {children}
      </div>
      {stamp && <p className="narrow mt-1 text-muted-foreground desk:mt-0 desk:text-right">{stamp}</p>}
    </div>
  );
}

/** `at` are the pointers of the gameweek, on a screen whose text can cite it. */
export function SquadAsOf({ gameweek, at }: { gameweek: number; at?: string }) {
  return (
    <p className="mt-1 text-muted-foreground">
      Squad as of the <span data-fact={at}>GW{gameweek}</span> deadline. Transfers since then are not visible to DeltaXI.
    </p>
  );
}

export function PageHeadSkeleton({ label }: { label: string }) {
  return (
    <div role="status" aria-busy="true">
      <span className="sr-only">{label}</span>
      <div className="my-1 h-6 w-64 rounded-chip bg-secondary" />
      <div className="mt-3 h-3.5 w-full max-w-md rounded-chip bg-secondary" />
    </div>
  );
}
