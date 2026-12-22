import { useId, type ReactNode } from "react";

/** A part of the report under its own heading, which also names it for a screen reader. */
export function Section({ title, children }: { title: ReactNode; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="min-w-0">
      <h2 id={id} className="role-section mb-2.5">
        {title}
      </h2>
      {children}
    </section>
  );
}
