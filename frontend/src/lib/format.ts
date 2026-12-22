/**
 * How numbers and times are printed. Money arrives as integer tenths of £m and decimals as strings
 * with fixed places; nothing here parses a decimal to a float or rounds.
 */

const MINUS = "\u2212";
const MISSING = "–";

type Nullable<T> = T | null;

const tenthsText = (tenths: number) => {
  if (!Number.isInteger(tenths)) throw new RangeError(`money must be whole tenths, got ${tenths}`);
  const digits = String(Math.abs(tenths)).padStart(2, "0");
  return `${digits.slice(0, -1)}.${digits.slice(-1)}`;
};

const group = (value: number) => String(Math.abs(value)).replace(/\B(?=(\d{3})+$)/g, ",");

/** 61 → £6.1m */
export const money = (tenths: Nullable<number>) =>
  tenths === null ? MISSING : `${tenths < 0 ? MINUS : ""}£${tenthsText(tenths)}m`;

/** -1 → 0.1: the triangle beside it says up or down. */
export const moneyChange = (tenths: Nullable<number>) => (tenths === null ? MISSING : tenthsText(tenths));

/** "75.4" → 75.4% */
export const percent = (value: Nullable<string>) => (value === null ? MISSING : `${value}%`);

/** "-25.00" → −25.00, "25.00" → +25.00 */
export const signedDecimal = (value: Nullable<string>) => {
  if (value === null) return MISSING;
  if (value.startsWith("-")) return MINUS + value.slice(1);
  return /[1-9]/.test(value) ? `+${value}` : value;
};

/** A net exposure, in percentage points */
export const netExposure = signedDecimal;

/** 100000 → 100,000 */
export const integer = (value: Nullable<number>) =>
  value === null ? MISSING : `${value < 0 ? MINUS : ""}${group(value)}`;

/** -53417 → −53,417, 790 → +790 */
export const signedInteger = (value: Nullable<number>) =>
  value !== null && value > 0 ? `+${group(value)}` : integer(value);

/** 2 → ×2 */
export const multiplier = (value: number) => `×${value}`;

const timeParts = (iso: string) => {
  const parts = new Intl.DateTimeFormat("en-GB", {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZoneName: "short",
  }).formatToParts(new Date(iso));
  return Object.fromEntries(parts.map((part) => [part.type, part.value]));
};

/** 29 Nov, 19:51 UTC, in the reader's own zone */
export const timestamp = (iso: string) => {
  const { day, month, hour, minute, timeZoneName } = timeParts(iso);
  return `${day} ${month}, ${hour}:${minute} ${timeZoneName}`;
};

/** Tue 1 Dec, 18:30 UTC, in the reader's own zone */
export const dayTime = (iso: string) => `${dayTimeOnly(iso)} ${zoneOf(iso)}`;

/** Tue 1 Dec, 18:30, where `zoneOf` stands nearby for a whole group of times */
export const dayTimeOnly = (iso: string) => {
  const { weekday, day, month, hour, minute } = timeParts(iso);
  return `${weekday} ${day} ${month}, ${hour}:${minute}`;
};

/** The name of the reader's own zone at that moment: UTC, GMT+2, BST */
export const zoneOf = (iso: string) => timeParts(iso).timeZoneName;

/** 3720 → 1 h 2 min */
export const age = (seconds: number) => {
  const minutes = Math.floor(seconds / 60);
  if (minutes < 1) return "less than a minute";
  const hours = Math.floor(minutes / 60);
  return hours ? `${hours} h ${minutes % 60} min` : `${minutes} min`;
};
