import { describe, expect, it } from "vitest";
import {
  availableMicros,
  dollarsToMicros,
  formatMicros,
  microsToDollarsText,
  parseMicros,
} from "./budget";

/** Money is a decimal STRING on the wire (C-3); formatting is BigInt-exact. */
describe("string micros", () => {
  it("formats decimal-string micros as USD", () => {
    expect(formatMicros("5000000")).toBe("$5.00");
    expect(formatMicros("1234567")).toBe("$1.23");
    expect(formatMicros("0")).toBe("$0.00");
    expect(formatMicros("999999999999999999")).toBe("$999,999,999,999.99");
  });

  it("stays exact beyond float53 precision", () => {
    // 2^53 + 1 micros: a float would silently lose the last digit.
    expect(parseMicros("9007199254740993")).toBe(9007199254740993n);
    expect(availableMicros("9007199254740993", "1", "0")).toBe("9007199254740992");
  });

  it("available = max(0, cap - spent - reserved) on strings", () => {
    expect(availableMicros("5000000", "1840000", "250000")).toBe("2910000");
    expect(availableMicros("100", "200", "0")).toBe("0");
  });

  it("rejects non-integer strings", () => {
    expect(() => parseMicros("5.5")).toThrow(RangeError);
    expect(() => parseMicros("abc")).toThrow(RangeError);
  });

  it("request-side parsing: USD text -> integer micros (number)", () => {
    expect(dollarsToMicros("5.00")).toBe(5_000_000);
    expect(dollarsToMicros("0.000001")).toBe(1);
    expect(dollarsToMicros("-1")).toBeNull();
    expect(dollarsToMicros("1.0000001")).toBeNull();
    expect(microsToDollarsText("5000000")).toBe("5");
    expect(microsToDollarsText("5500000")).toBe("5.5");
  });
});
