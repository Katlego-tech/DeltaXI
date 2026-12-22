import { useQuery } from "@tanstack/react-query";
import { apiGet, type MeResponse } from "@/lib/api";

/** My entry and the last deadline. One answer for the whole app; undefined when `/me` fails. */
export const useMe = () =>
  useQuery({ queryKey: ["me"], queryFn: ({ signal }) => apiGet<MeResponse>("/me", signal) }).data;
