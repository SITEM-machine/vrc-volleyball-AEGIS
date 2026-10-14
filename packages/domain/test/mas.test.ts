import { describe, expect, it } from "vitest";
import { overheadPixelToMas } from "../src/mas.js";

describe("overheadPixelToMas", () => {
  it("maps each side from the net (1) to its own end line (18)", () => {
    const leftEnd = overheadPixelToMas("fhd", "left", { x: 347, y: 231 });
    const leftNet = overheadPixelToMas("fhd", "left", { x: 960, y: 534 });
    const rightNet = overheadPixelToMas("fhd", "right", { x: 960, y: 534 });
    const rightEnd = overheadPixelToMas("fhd", "right", { x: 1573, y: 838 });

    expect(leftEnd).toMatchObject({ vertical: 18, horizontal: 1 });
    expect(leftNet).toMatchObject({ vertical: 1 });
    expect(rightNet).toMatchObject({ vertical: 1 });
    expect(rightEnd).toMatchObject({ vertical: 18, horizontal: 18 });
  });

  it("returns null outside the court or on the other half", () => {
    expect(overheadPixelToMas("fhd", "left", { x: 100, y: 500 })).toBeNull();
    expect(overheadPixelToMas("fhd", "left", { x: 1400, y: 500 })).toBeNull();
  });
});
