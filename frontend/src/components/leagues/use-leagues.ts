import { useApi } from "@/components/shell/use-api";
import { getDifferentials, getLeagues, getOverview } from "@/lib/api";

export const useLeagues = () => useApi(["leagues"], getLeagues);

/** One answer for both views of a league. */
export const useOverview = (id: string, gw: string | null) =>
  useApi(["overview", id, gw], (signal) => getOverview(id, gw, signal));

export const useDifferentials = (id: string, gw: string | null) =>
  useApi(["differentials", id, gw], (signal) => getDifferentials(id, gw, signal));
