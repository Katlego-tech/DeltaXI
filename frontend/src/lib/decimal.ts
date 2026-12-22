/**
 * "-25.00" → -2500, or "3.8" → 38 by `tenths`. For placing a mark on a scale only: what is printed is always the API's own
 * string. The digits are read as a whole number, so nothing is rounded.
 */
const digitsOf = (places: number) => {
  const shape = new RegExp(`^-?\\d+\\.\\d{${places}}$`);
  return (value: string) => {
    if (!shape.test(value)) throw new RangeError(`expected ${places} decimals, got ${JSON.stringify(value)}`);
    return Number(value.replace(".", "")) || 0; // never -0
  };
};

export const hundredths = digitsOf(2);
export const tenths = digitsOf(1);
