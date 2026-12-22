import { describe, expect, it } from "vitest";
import {
  age,
  dayTime,
  integer,
  money,
  moneyChange,
  multiplier,
  netExposure,
  percent,
  signedInteger,
  timestamp,
  dayTimeOnly,
  zoneOf,
} from "./format";

// Expected values are the examples of web.md, "Number formatting".
describe("money", () => {
  it.each([
    [61, "£6.1m"],
    [1000, "£100.0m"],
    [5, "£0.5m"],
    [0, "£0.0m"],
    [157, "£15.7m"],
  ])("prints %i tenths as %s", (tenths, text) => expect(money(tenths)).toBe(text));

  it("refuses a value that is not whole tenths instead of rounding it", () => {
    expect(() => money(61.5)).toThrow(RangeError);
  });

  it("prints a change without its sign, which the triangle carries", () => {
    expect(moneyChange(-1)).toBe("0.1");
    expect(moneyChange(1)).toBe("0.1");
    expect(moneyChange(0)).toBe("0.0");
  });
});

describe("decimal strings", () => {
  it.each([
    ["75.4", "75.4%"],
    ["175.00", "175.00%"],
    ["0.9", "0.9%"],
  ])("keeps every decimal of %s", (value, text) => expect(percent(value)).toBe(text));

  it.each([
    ["-25.00", "\u221225.00"],
    ["25.00", "+25.00"],
    ["0.00", "0.00"],
  ])("signs the net exposure %s", (value, text) => expect(netExposure(value)).toBe(text));
});

describe("integers", () => {
  it("groups thousands", () => expect(integer(100000)).toBe("100,000"));
  it.each([
    [-53417, "\u221253,417"],
    [790, "+790"],
    [0, "0"],
  ])("signs %i", (value, text) => expect(signedInteger(value)).toBe(text));
  it("prints a multiplier", () => expect(multiplier(2)).toBe("×2"));
});

it("prints a missing value as a dash, never as a number", () => {
  for (const format of [money, moneyChange, percent, netExposure, integer, signedInteger]) {
    expect(format(null)).toBe("–");
  }
});

describe("times", () => {
  it("names the zone", () => {
    expect(timestamp("2026-11-29T19:51:30Z")).toBe("29 Nov, 19:51 UTC");
    expect(dayTime("2026-12-01T18:30:00Z")).toBe("Tue 1 Dec, 18:30 UTC");
  });
  it("gives a kick-off without its zone, which is named once for all of them", () => {
    expect(dayTimeOnly("2026-12-02T19:30:00Z")).toBe("Wed 2 Dec, 19:30");
    expect(zoneOf("2026-12-02T19:30:00Z")).toBe("UTC");
  });
  it.each([
    [3720, "1 h 2 min"],
    [1840, "30 min"],
    [20, "less than a minute"],
  ])("prints an age of %i seconds", (seconds, text) => expect(age(seconds)).toBe(text));
});
