import { useId, type ReactNode, type Ref } from "react";

interface SectionProps {
  title: ReactNode;
  /** For a section that has to take the focus itself. */
  headingRef?: Ref<HTMLHeadingElement>;
  children: ReactNode;
}

/** A part of the report under its own heading, which also names it for a screen reader. */
export function Section({ title, headingRef, children }: SectionProps) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="min-w-0">
      <h2 id={id} ref={headingRef} tabIndex={headingRef ? -1 : undefined} className="role-section mb-2.5">
        {title}
      </h2>
      {children}
    </section>
  );
}
