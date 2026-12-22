import { ColumnHeader } from "@/components/shared/cell";
import { exposureSpan } from "@/components/shared/exposure-bar";
import type { LeagueOverviewResponse } from "@/lib/api";
import type { Origin } from "@/lib/href";
import { RadarGroup } from "./radar-group";
import { RadarRowSkeleton } from "./radar-row";

const WIDTHS = [190, 84, 84, 92];

interface RadarProps {
  overview?: LeagueOverviewResponse;
  /** This screen, for the way back from a player. */
  from: Origin;
}

/** Every player of the league in three groups. The API's order is kept inside each. */
export function Radar({ overview, from }: RadarProps) {
  return (
    <div className="min-w-0">
      <Axis className="pb-1 desk:hidden" />
      <table role="table" aria-busy={!overview} className="block w-full desk:table desk:table-fixed">
        <caption className="sr-only">Differential radar</caption>
        <colgroup className="hidden desk:table-column-group">
          {WIDTHS.map((width, i) => (
            <col key={i} style={{ width }} />
          ))}
          <col />
        </colgroup>
        <thead role="rowgroup" className="hidden desk:table-header-group">
          <tr role="row">
            <ColumnHeader>Player</ColumnHeader>
            <ColumnHeader right>ML-Own</ColumnHeader>
            <ColumnHeader right>ML-EO</ColumnHeader>
            <ColumnHeader right>You</ColumnHeader>
            <ColumnHeader className="pl-9">
              <Axis />
            </ColumnHeader>
          </tr>
        </thead>
        {overview ? (
          <Groups overview={overview} from={from} />
        ) : (
          <tbody role="rowgroup" className="block desk:table-row-group">
            {Array.from({ length: 8 }, (_, i) => (
              <RadarRowSkeleton key={i} />
            ))}
          </tbody>
        )}
      </table>
    </div>
  );
}

function Groups({ overview: { assets, partial }, from }: Required<RadarProps>) {
  const span = exposureSpan(assets.map(({ net_exposure_pp }) => net_exposure_pp));
  const alone = ({ owners_count }: { owners_count: number }) => owners_count === 1;
  const mine = assets.filter(({ in_my_squad }) => in_my_squad);
  return (
    <>
      <RadarGroup
        name="Only rivals own"
        hint="in a rival squad, not in yours"
        empty="Rivals own nobody you lack."
        assets={assets.filter(({ in_my_squad }) => !in_my_squad)}
        span={span}
        from={from}
      />
      <RadarGroup
        name="Only you own"
        hint={partial ? "in your 15 and nobody else’s, among the entries we have" : "in your 15 and nobody else’s"}
        empty="No player is only yours."
        assets={mine.filter(alone)}
        span={span}
        from={from}
      />
      <RadarGroup
        name="You and rivals own"
        hint="captaincy and the bench make the difference"
        empty="You share no player with a rival."
        assets={mine.filter((asset) => !alone(asset))}
        span={span}
        from={from}
      />
    </>
  );
}

const Axis = ({ className }: { className?: string }) => (
  <span className={`narrow flex justify-between text-small text-muted-foreground ${className ?? ""}`}>
    <span>League gains</span> <span>Net exposure, pp</span> <span>You gain</span>
  </span>
);
