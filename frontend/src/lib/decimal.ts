/**
 * "-25.00" → -2500. For placing a mark on a scale only: what is printed is always the API's own
 * string. The digits are read as a whole number, so nothing is rounded.
 */
export function hundredths(value: string) {
  if (!/^-?\d+\.\d\d$/.test(value)) throw new RangeError(`expected two decimals, got ${JSON.stringify(value)}`);
  return Number(value.replace(".", "")) || 0; // never -0
}
