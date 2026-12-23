import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { Button } from "./button";

it("has no stock variant to fall back on", () => {
  // @ts-expect-error -- every button says which of ours it is
  render(<Button>Retry</Button>);
  // @ts-expect-error -- and this one is gone
  render(<Button variant="default">Again</Button>);
  for (const button of screen.getAllByRole("button")) expect(button).not.toHaveClass("bg-primary");
});
