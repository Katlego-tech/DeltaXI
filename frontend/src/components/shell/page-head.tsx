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

interface SquadAsOfProps {
  /** The last gameweek, and the one the squad is from: an earlier one after a Free Hit. */
  gameweek: number;
  from: number;
  /** Where the text beside it can cite the two from: the paths of the objects that hold them. */
  cited?: string[];
}

export function SquadAsOf({ gameweek, from, cited = [] }: SquadAsOfProps) {
  const at = (field: string) => cited.map((path) => `${path}/${field}`);
  const asOf = at("squad_as_of_gameweek");
  const squadFrom = at("squad_from_gameweek");
  if (from === gameweek) {
    return (
      <p className="mt-1 text-muted-foreground">
        Squad as of the <Gameweek at={[...asOf, ...squadFrom]}>{gameweek}</Gameweek> deadline. Transfers since then are not
        visible to DeltaXI.
      </p>
    );
  }
  return (
    <p className="mt-1 text-muted-foreground">
      You played Free Hit in <Gameweek at={asOf}>{gameweek}</Gameweek>, so this is your{" "}
      <Gameweek at={squadFrom}>{from}</Gameweek> squad, which FPL has given back to you. Transfers since the GW{gameweek}{" "}
      deadline are not visible to DeltaXI.
    </p>
  );
}

const Gameweek = ({ at, children }: { at: string[]; children: number }) => (
  <span data-fact={at.join(" ") || undefined}>GW{children}</span>
);

export function PageHeadSkeleton({ label }: { label: string }) {
  return (
    <div role="status" aria-busy="true">
      <span className="sr-only">{label}</span>
      <div className="my-1 h-6 w-64 rounded-chip bg-secondary" />
      <div className="mt-3 h-3.5 w-full max-w-md rounded-chip bg-secondary" />
    </div>
  );
}
