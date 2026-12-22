import { cn } from "@/lib/utils";

/** Stands where a value will be, at its size. It does not move. */
export function Skeleton({ className }: { className?: string }) {
  return <span aria-hidden="true" className={cn("block h-3.5 rounded-[3px] bg-secondary", className)} />;
}

export function TextSkeleton() {
  return (
    <div className="space-y-[9px] pt-1">
      <Skeleton className="w-[82%]" />
      <Skeleton className="w-3/4" />
      <Skeleton className="w-[35%]" />
    </div>
  );
}
