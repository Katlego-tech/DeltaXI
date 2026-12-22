import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/** A row of large figures, each under its label. The caller gives the columns. */
export const Figures = ({ className, children }: { className: string; children: ReactNode }) => (
  <dl className={cn("grid items-end gap-x-6 gap-y-[18px]", className)}>{children}</dl>
);

export const Figure = ({ label, className, children }: { label: string; className?: string; children: ReactNode }) => (
  <div>
    <dt className="text-[13px] text-muted-foreground">{label}</dt>
    <dd className={cn("narrow text-[20px] leading-[26px] font-semibold", className)}>{children}</dd>
  </div>
);
