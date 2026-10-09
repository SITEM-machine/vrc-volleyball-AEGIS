export type VideoResolution = "fhd" | "4k";

export type MatchFps = 30 | 60;

export type ImportRejectReason =
  | "not-mp4"
  | "invalid-resolution"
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
