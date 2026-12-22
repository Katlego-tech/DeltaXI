"use client";

import { useQuery } from "@tanstack/react-query";
import { apiGet, type MeResponse } from "@/lib/api";
import { dayTime } from "@/lib/format";
import { cn } from "@/lib/utils";

/** Shown only when the API gives it: absent after the last gameweek and when `/me` fails. */
export function NextDeadline({ className }: { className?: string }) {
  const { data } = useQuery({
    queryKey: ["me"],
    queryFn: ({ signal }) => apiGet<MeResponse>("/me", signal),
  });
  if (!data?.next_gameweek || !data.next_deadline_time) return null;
  return (
    <p className={cn("narrow", className)}>
      GW{data.next_gameweek} deadline {dayTime(data.next_deadline_time)}
    </p>
  );
}
