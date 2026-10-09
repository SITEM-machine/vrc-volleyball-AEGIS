import { describe, expect, it } from "vitest";
import {
  formatWallClockDateTime,
  parseMatchDateTimeFromOverheadFilename,
} from "../src/match-datetime.js";

describe("parseMatchDateTimeFromOverheadFilename", () => {
  it("reads compact date and time", () => {
    expect(
      parseMatchDateTimeFromOverheadFilename("20261005_2100_overhead.mp4"),
    ).toEqual({
      year: 2026,
      month: 10,
      day: 5,
      hour: 21,
      minute: 0,
    });
  });

  it("uses midnight when time is absent", () => {
    expect(parseMatchDateTimeFromOverheadFilename("2026-10-05.mp4")).toEqual({
      year: 2026,
      month: 10,
      day: 5,
      hour: 0,
      minute: 0,
    });
  });

  it("returns null for invalid calendar date", () => {
    expect(parseMatchDateTimeFromOverheadFilename("20260230.mp4")).toBeNull();
  });
});

describe("formatWallClockDateTime", () => {
  it("formats without timezone", () => {
    expect(
      formatWallClockDateTime({
        year: 2026,
        month: 10,
        day: 5,
        hour: 21,
        minute: 0,
      }),
    ).toBe("2026-10-05 21:00");
  });
});
