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

const isPlace = (around: object, key: string) =>
  Array.isArray(around) ? /^\d+$/.test(key) && Number(key) < around.length : Object.hasOwn(around, key);

/** The value there, which may be null; undefined when there is no such place. */
const valueAt = (documents: FactDocuments, keys: string[]) =>
  keys.reduce<unknown>(
    (around, key) =>
      typeof around === "object" && around !== null && isPlace(around, key) ? (around as FactDocuments)[key] : undefined,
    documents,
  );

export const resolves = (pointer: string, documents: FactDocuments) => valueAt(documents, keysOf(pointer)) !== undefined;

/**
 * Every element that shows the pointer's value or, failing that, the nearest value around it. An
 * element that shows the same value for two pointers carries both, with a space between them.
 */
export function elementsShowing(pointer: string): Element[] {
  for (let at = pointer; at; at = at.slice(0, at.lastIndexOf("/"))) {
    const found = document.querySelectorAll(`[data-fact~=${JSON.stringify(at)}]`);
    if (found.length) return [...found];
  }
  return [];
}

/** `name` is what the value is called; ids are names, not amounts, so their digits are not grouped. */
function print(value: unknown, name: string): string {
  if (value === null || value === undefined || value === "") return "–";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "number") return /_ids?$/.test(name) ? String(value) : integer(value);
  if (typeof value === "object") {
    return Object.entries(value)
      .map(([key, item]) => `${key} ${print(item, Array.isArray(value) ? name : key)}`)
      .join(", ");
  }
  const text = String(value);
  return /^\d{4}-\d\d-\d\dT/.test(text) ? timestamp(text) : text;
}

/** What a value belongs to: the player, or failing that the team, nearest around it. */
function ownerOf(documents: FactDocuments, keys: string[]) {
  for (let depth = keys.length - 1; depth > 0; depth--) {
    const around = valueAt(documents, keys.slice(0, depth)) as FactDocuments;
    const name = around.web_name ?? around.team_short_name;
    if (typeof name === "string") return { name, depth };
  }
  return null;
}

/** "Vuskovic, transfers in event: 18,177", for a cited value with no place on the screen. */
export function describeFact(pointer: string, documents: FactDocuments) {
  if (!resolves(pointer, documents)) return `Not found in the facts: ${pointer}`;
  const keys = keysOf(pointer);
  const owner = ownerOf(documents, keys);
  // Without an owner the label starts after the document's own name: /squad, or /strategies/{id}/facts.
  const label = keys.slice(owner?.depth ?? (keys[0] === "strategies" ? 3 : 1)).join(" ").replaceAll("_", " ");
  return `${owner ? `${owner.name}, ` : ""}${label}: ${print(valueAt(documents, keys), keys.findLast((key) => !/^\d+$/.test(key)) ?? "")}`;
}
