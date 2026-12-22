import { expect, it } from "vitest";
import { hundredths } from "./decimal";

it.each([
  ["75.00", 7500],
  ["-25.00", -2500],
  ["-0.50", -50],
  ["0.00", 0],
  ["33.33", 3333],
  ["1234.56", 123456],
])("reads %s as whole hundredths", (text, value) => {
  expect(hundredths(text)).toBe(value);
});

it.each(["", "7", "7.5", "7.500", "1e2.00", "NaN"])("refuses %j, which is not two decimals", (text) => {
  expect(() => hundredths(text)).toThrow(RangeError);
});
