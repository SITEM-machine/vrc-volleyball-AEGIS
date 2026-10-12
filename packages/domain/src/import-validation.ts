export type VideoResolution = "fhd" | "4k";

export type MatchFps = 30 | 60;

export type ImportRejectReason =
  | "not-mp4"
  | "invalid-resolution"
  | "invalid-parallel-resolution"
  | "mixed-resolution"
  | "invalid-fps"
  | "mixed-fps";

export function parseMp4Extension(filename: string): boolean {
  return filename.toLowerCase().endsWith(".mp4");
}

export function detectResolution(
  width: number,
  height: number,
): VideoResolution | null {
  if (width === 1920 && height === 1080) return "fhd";
  if (width === 3840 && height === 2160) return "4k";
  return null;
}

/** ADR 0143: 2画面並列元は 3840×1080 または 7680×2160 のみ */
export function detectParallelSourceResolution(
  width: number,
  height: number,
): VideoResolution | null {
  if (width === 3840 && height === 1080) return "fhd";
  if (width === 7680 && height === 2160) return "4k";
  return null;
}

export function splitHalfDimensions(resolution: VideoResolution): {
  width: number;
  height: number;
} {
  return resolution === "fhd"
    ? { width: 1920, height: 1080 }
    : { width: 3840, height: 2160 };
}

/** ADR 0152 */
export function parseMetadataFps(value: number | null | undefined): MatchFps | null {
  if (value === 30 || value === 60) return value;
  return null;
}

export function initialImportFps(
  overheadMeta: number | null | undefined,
  sideMeta: number | null | undefined,
): MatchFps {
  const o = parseMetadataFps(overheadMeta);
  const s = parseMetadataFps(sideMeta);
  if (o === null && s === null) return 30;
  if (o === null) return s!;
  if (s === null) return o;
  return Math.min(o, s) as MatchFps;
}

export function validateParallelImportSource(input: {
  filename: string;
  width: number;
  height: number;
  declaredFps: number;
}):
  | { ok: true; resolution: VideoResolution }
  | { ok: false; reason: ImportRejectReason } {
  if (!parseMp4Extension(input.filename)) {
    return { ok: false, reason: "not-mp4" };
  }
  if (input.declaredFps !== 30 && input.declaredFps !== 60) {
    return { ok: false, reason: "invalid-fps" };
  }
  const resolution = detectParallelSourceResolution(input.width, input.height);
  if (!resolution) {
    return { ok: false, reason: "invalid-parallel-resolution" };
  }
  return { ok: true, resolution };
}

export function validateImportVideos(input: {
  overheadFilename: string;
  sideFilename: string;
  overheadWidth: number;
  overheadHeight: number;
  sideWidth: number;
  sideHeight: number;
  declaredFps: number;
}):
  | { ok: true; resolution: VideoResolution; fps: MatchFps }
  | { ok: false; reason: ImportRejectReason } {
  if (
    !parseMp4Extension(input.overheadFilename) ||
    !parseMp4Extension(input.sideFilename)
  ) {
    return { ok: false, reason: "not-mp4" };
  }

  if (input.declaredFps !== 30 && input.declaredFps !== 60) {
    return { ok: false, reason: "invalid-fps" };
  }

  const overheadRes = detectResolution(
    input.overheadWidth,
    input.overheadHeight,
  );
  const sideRes = detectResolution(input.sideWidth, input.sideHeight);

  if (!overheadRes || !sideRes) {
    return { ok: false, reason: "invalid-resolution" };
  }

  if (overheadRes !== sideRes) {
    return { ok: false, reason: "mixed-resolution" };
  }

  return {
    ok: true,
    resolution: overheadRes,
    fps: input.declaredFps as MatchFps,
  };
}
