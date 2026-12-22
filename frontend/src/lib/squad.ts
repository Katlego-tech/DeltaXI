/** Slots 1 to 11 start; 12 to 15 are the bench. */
export const FIRST_BENCH_SLOT = 12;

interface SquadGameweeks {
  squad_as_of_gameweek: number;
  /** Absent from the answers of a backend older than the field. */
  squad_from_gameweek?: number;
}

/** The gameweek a squad is from: an earlier one than the last after a Free Hit, otherwise the last. */
export const squadFrom = ({ squad_as_of_gameweek, squad_from_gameweek }: SquadGameweeks) =>
  squad_from_gameweek ?? squad_as_of_gameweek;
