import { describe, expect, test } from "bun:test";
import { terminationConfirmed } from "./runtime.ts";

describe("hangup guard disarming", () => {
  test("a lost sideband with a failed hangup leaves the guard armed", () => {
    expect(terminationConfirmed(false, undefined)).toBe(false);
  });

  test("a rejected hangup request leaves the guard armed", () => {
    expect(terminationConfirmed(false, 500)).toBe(false);
  });

  test("an accepted hangup confirms termination without session.closed", () => {
    expect(terminationConfirmed(false, 200)).toBe(true);
  });

  test("session.closed confirms termination even if the hangup failed", () => {
    expect(terminationConfirmed(true, undefined)).toBe(true);
  });
});
