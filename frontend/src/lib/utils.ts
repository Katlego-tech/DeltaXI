import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/** Without the names of our text sizes, "text-small" would count as a colour and give way to one. */
const twMerge = extendTailwindMerge({
  extend: { theme: { text: ["title", "lead", "section", "reading", "body", "small"] } },
});

export const cn = (...inputs: ClassValue[]) => twMerge(clsx(inputs));
