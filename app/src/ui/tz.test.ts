import { describe, expect, it } from "vitest";
import { zoneOffset } from "./TimeZoneSelect";

describe("часовой пояс", () => {
  it("смещение рядом с названием", () => {
    expect(zoneOffset("UTC")).toBe("UTC");
    expect(zoneOffset("Asia/Almaty", new Date("2026-06-01T00:00:00Z"))).toMatch(/^UTC\+\d/);
    expect(zoneOffset("Asia/Kolkata", new Date("2026-06-01T00:00:00Z"))).toBe("UTC+5:30");
    expect(zoneOffset("America/New_York", new Date("2026-01-15T00:00:00Z"))).toBe("UTC-5");
  });
});
