"use client";

import { dayTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useMe } from "./use-me";

/** Shown only when the API gives it: absent after the last gameweek and when `/me` fails. */
export function NextDeadline({ className }: { className?: string }) {
  const me = useMe();
  if (!me?.next_gameweek || !me.next_deadline_time) return null;
  return (
    <p className={cn("narrow", className)}>
      GW{me.next_gameweek} deadline {dayTime(me.next_deadline_time)}
    </p>
  );
}
