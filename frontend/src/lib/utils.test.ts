import { expect, it } from "vitest";
import { cn } from "./utils";

it("keeps one of our text sizes beside a text colour", () => {
  expect(cn("text-small", "text-muted-foreground")).toBe("text-small text-muted-foreground");
  expect(cn("text-body", "text-small")).toBe("text-small");
});
