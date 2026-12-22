import { integer, timestamp } from "./format";

/**
 * Fact references (api.md §3.8): absolute JSON Pointers into the response. Everything that shows a
 * fact carries the pointer in `data-fact`, so a cited fact can be found on the screen.
 */
export type FactDocuments = Record<string, unknown>;

const keysOf = (pointer: string) =>
  pointer
    .split("/")
    .slice(1)
    .map((key) => key.replaceAll("~1", "/").replaceAll("~0", "~"));

const valueAt = (documents: FactDocuments, keys: string[]) =>
  keys.reduce<unknown>((value, key) => (value as FactDocuments | null | undefined)?.[key], documents);

/** Every element that shows the pointer's value or, failing that, the nearest value around it. */
export function elementsShowing(pointer: string): Element[] {
  for (let at = pointer; at; at = at.slice(0, at.lastIndexOf("/"))) {
    const found = document.querySelectorAll(`[data-fact=${JSON.stringify(at)}]`);
    if (found.length) return [...found];
  }
  return [];
}

function print(value: unknown): string {
  if (value === null || value === undefined || value === "") return "–";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "number") return integer(value);
  if (typeof value === "object") {
    return Object.entries(value)
      .map(([key, item]) => `${key} ${print(item)}`)
      .join(", ");
  }
  const text = String(value);
  return /^\d{4}-\d\d-\d\dT/.test(text) ? timestamp(text) : text;
}

/** "Vuskovic, transfers in event: 18,177", for a cited value with no place on the screen. */
export function describeFact(pointer: string, documents: FactDocuments) {
  const keys = keysOf(pointer);
  const [document, group, id, ...field] = keys;
  const player = document === "squad" && group === "players" && field.length > 0;
  const name = player ? valueAt(documents, ["squad", "players", id!, "web_name"]) : undefined;
  const label = (name ? field : keys.slice(1)).join(" ").replaceAll("_", " ");
  return `${name ? `${name}, ` : ""}${label}: ${print(valueAt(documents, keys))}`;
}
