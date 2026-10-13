import { mkdtemp, mkdir, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { MATCH_MARKER_KIND } from "@vrc-volleyball/domain";
import { discoverMatches } from "../src/filesystem-match-store.js";
import { mapDiscoveryToCompleteness } from "../src/match-completeness.js";
import { createEmptyAnalysisState } from "../src/match-record.js";

const tmpDirs: string[] = [];

afterEach(async () => {
  // cleanup best-effort omitted on windows temp
});

describe("discoverMatches", () => {
  it("lists only folders with marker", async () => {
    const parent = await mkdtemp(path.join(os.tmpdir(), "vrc-match-"));
    tmpDirs.push(parent);

    await mkdir(path.join(parent, "with-marker"));
    await writeFile(
      path.join(parent, "with-marker", "match.json"),
      JSON.stringify({
        marker: MATCH_MARKER_KIND,
        schemaVersion: 1,
        name: "with-marker",
        importedAtMs: 1,
        matchDateTime: null,
        lastOpenedAtMs: null,
        fps: 30,
        resolution: "fhd",
        startFrame: 0,
        endFrame: 100,
        displayNames: {
          left: ["", "", "", ""],
          right: ["", "", "", ""],
        },
        rallies: [],
        analysis: createEmptyAnalysisState(),
      }),
      "utf8",
    );

    await mkdir(path.join(parent, "no-marker"));

    const found = await discoverMatches(parent);
    expect(found.map((f) => f.folderName)).toEqual(["with-marker"]);
    expect(mapDiscoveryToCompleteness(found[0]!).incomplete).toBe(true);
  });
});
