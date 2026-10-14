import {
  evaluateServeFormation,
  type FormationPlayer,
  isOnCourt,
  overheadPixelToMas,
  playerIdForTrack,
  type Play,
  type PlayKind,
  type Rally,
  type Side,
  type StoredPositioningFrame,
  sideLayoutRefs,
  type VideoResolution,
} from "@vrc-volleyball/domain";
import type { ProposalAiPort } from "./ai-port.js";
import { noopProposalAi } from "./ai-port.js";

const FLOOR_HEIGHT_PX = 28;
const MIN_RALLY_FRAMES = 12;
const CONTACT_DISTANCE_SQ = 85 ** 2;
const CONTACT_COOLDOWN = 8;

function formationPlayers(
  frame: StoredPositioningFrame,
  resolution: VideoResolution,
): { left: FormationPlayer[]; right: FormationPlayer[] } {
  const left: FormationPlayer[] = [];
  const right: FormationPlayer[] = [];
  for (const h of frame.heads) {
    const mas =
      h.overhead != null
        ? overheadPixelToMas(resolution, h.side, h.overhead)
        : null;
    const p = { trackIndex: h.trackIndex, mas };
    if (h.side === "left") left.push(p);
    else right.push(p);
  }
  for (let i = 0; i < 4; i++) {
    if (!left.some((p) => p.trackIndex === i)) {
      left.push({ trackIndex: i, mas: null });
    }
    if (!right.some((p) => p.trackIndex === i)) {
      right.push({ trackIndex: i, mas: null });
    }
  }
  left.sort((a, b) => a.trackIndex - b.trackIndex);
  right.sort((a, b) => a.trackIndex - b.trackIndex);
  return { left, right };
}

function ballCourtSide(
  frame: StoredPositioningFrame,
  resolution: VideoResolution,
): Side | null {
  if (!frame.ball?.overhead) return null;
  const courtCenter = resolution === "fhd" ? 960 : 1920;
  return frame.ball.overhead.x < courtCenter ? "left" : "right";
}

function isFloorContact(
  frame: StoredPositioningFrame,
  resolution: VideoResolution,
): boolean {
  const h = frame.ball?.heightPx;
  if (h != null && h <= FLOOR_HEIGHT_PX) return true;
  const refs = sideLayoutRefs(resolution);
  const y = frame.ball?.sideView?.y;
  return y != null && y >= refs.floorYAtNet - 12;
}

function displayNameForTrack(
  side: Side,
  trackIndex: number,
  displayNames: { left: string[]; right: string[] },
): string {
  const list = side === "left" ? displayNames.left : displayNames.right;
  return list[trackIndex]?.trim() ?? "";
}

function parsePlayerId(playerId: string): { side: Side; trackIndex: number } {
  const [side, track] = playerId.split("-");
  return { side: side as Side, trackIndex: Number(track) };
}

function detectPlays(
  frames: StoredPositioningFrame[],
  start: number,
  end: number,
  resolution: VideoResolution,
): Play[] {
  const slice = frames.filter((f) => f.frame >= start && f.frame <= end);
  const plays: Play[] = [];
  let lastContact = -999;

  for (const f of slice) {
    if (!f.ball?.overhead) continue;
    const bx = f.ball.overhead.x;
    const by = f.ball.overhead.y;
    let best: {
      playerId: string;
      dist: number;
      mas: Play["contactMas"];
    } | null = null;

    for (const h of f.heads) {
      if (!h.overhead) continue;
      const dist =
        (h.overhead.x - bx) ** 2 + (h.overhead.y - by) ** 2;
      if (dist <= CONTACT_DISTANCE_SQ && (!best || dist < best.dist)) {
        best = {
          playerId: playerIdForTrack(h.side, h.trackIndex),
          dist,
          mas: overheadPixelToMas(resolution, h.side, h.overhead),
        };
      }
    }

    if (!best || f.frame - lastContact < CONTACT_COOLDOWN) continue;
    lastContact = f.frame;

    let kind: PlayKind = "receive";
    if (plays.length === 0) kind = "serve";
    else if (f.frame >= end - 2) kind = "spike";
    else if (plays.length % 3 === 1) kind = "set";

    plays.push({
      kind,
      frame: f.frame,
      playerId: best.playerId,
      contactMas: best.mas,
    });
  }

  return plays;
}

export type ProposeRalliesInput = {
  frames: StoredPositioningFrame[];
  resolution: VideoResolution;
  startFrame: number;
  endFrame: number;
  displayNames: { left: string[]; right: string[] };
  ai?: ProposalAiPort;
};

/** ADR 0008, 0035–0043: 規則ベースのラリー・プレー・結末提案 */
export async function proposeRalliesFromPositioning(
  input: ProposeRalliesInput,
): Promise<Rally[]> {
  const ai = input.ai ?? noopProposalAi;
  const frames = [...input.frames]
    .filter((f) => f.frame >= input.startFrame && f.frame <= input.endFrame)
    .sort((a, b) => a.frame - b.frame);

  const segments: Array<{
    start: number;
    end: number;
    servingSide: Side;
    scoringSide: Side;
  }> = [];

  let mode: "seek-start" | "seek-end" = "seek-start";
  let expectedServing: Side | "first-rally" = "first-rally";
  let currentStart = 0;
  let currentServingSide: Side = "left";

  for (const f of frames) {
    const form = formationPlayers(f, input.resolution);
    const ev = evaluateServeFormation(form.left, form.right, expectedServing);

    if (mode === "seek-start") {
      if (ev.ok) {
        currentStart = f.frame;
        currentServingSide = ev.servingSide;
        mode = "seek-end";
      }
      continue;
    }

    if (
      f.frame > currentStart + MIN_RALLY_FRAMES &&
      isFloorContact(f, input.resolution)
    ) {
      const landing = ballCourtSide(f, input.resolution);
      const scoringSide: Side =
        landing === "left"
          ? "right"
          : landing === "right"
            ? "left"
            : currentServingSide === "left"
              ? "right"
              : "left";
      segments.push({
        start: currentStart,
        end: f.frame,
        servingSide: currentServingSide,
        scoringSide,
      });
      expectedServing = scoringSide;
      mode = "seek-start";
    }
  }

  const rallies: Rally[] = [];

  for (let i = 0; i < segments.length; i++) {
    const seg = segments[i]!;
    const plays = detectPlays(
      frames,
      seg.start,
      seg.end,
      input.resolution,
    );
    const lastPlay = plays.at(-1);
    const fallbackId = playerIdForTrack(seg.servingSide, 0);
    const actorId = lastPlay?.playerId ?? fallbackId;
    const { side, trackIndex } = parsePlayerId(actorId);
    const displayName = displayNameForTrack(
      side,
      trackIndex,
      input.displayNames,
    );

    let draft: Rally = {
      id: `rally-${i + 1}`,
      startFrame: seg.start,
      endFrame: seg.end,
      outcome: {
        kind: plays.length <= 2 ? "serve" : "spike",
        displayName,
        scoringSide: seg.scoringSide,
      },
      plays,
      provisional: true,
      markedCorrected: false,
    };

    if (!isOnCourt(lastPlay?.contactMas ?? null) && displayName === "") {
      draft = {
        ...draft,
        outcome: { ...draft.outcome, kind: "miss" },
      };
    }

    const refined = await ai.refineRally(frames, draft);
    if (refined) draft = refined;

    rallies.push(draft);
  }

  return rallies;
}
