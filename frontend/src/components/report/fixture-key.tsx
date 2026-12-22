const STEPS = [
  "h-[3px] bg-fdr-1",
  "h-1.5 bg-fdr-2",
  "h-[9px] bg-fdr-3",
  "h-3 bg-fdr-4",
  "h-[15px] bg-fdr-5",
];

export function FixtureKey() {
  return (
    <>
      <p>
        Fixture difficulty (FDR){" "}
        <span aria-hidden="true" className="mx-[7px] inline-flex items-end gap-0.5">
          {STEPS.map((step) => (
            <span key={step} className={`w-3.5 ${step}`} />
          ))}
        </span>
        1 to 5, harder is taller and darker
      </p>
      <p>
        <span aria-hidden="true" className="mr-[7px] inline-block h-0.5 w-[26px] bg-against align-[3px]" />
        Tough run flag
      </p>
    </>
  );
}
