import type { ScoreRead } from "@vrc-volleyball/domain";
import { SCORE_DIGIT_TEMPLATES } from "./scoreboard-templates.js";

/** FHD 横カメラ。スコア数字の帯。4K は呼び出し側で 2 倍する。 */
export const SCOREBOARD_CROP = { x: 920, y: 486, width: 200, height: 32 };

const NORM_W = 10;
const NORM_H = 16;

type Bin = Uint8Array;

function matchDigit(norm: Bin, digit: string): number {
  const list = SCORE_DIGIT_TEMPLATES[digit];
  if (!list) return -1;
  let best = -1;
  for (const t of list) {
    let s = 0;
    for (let i = 0; i < norm.length; i++) {
      if ((norm[i] ? 1 : 0) === t[i]) s += 1;
    }
    if (s > best) best = s;
  }
  return best;
}

function componentGlyphs(mask: Uint8Array, width: number, height: number): Bin[] {
  const seen = new Uint8Array(mask.length);
  const boxes: Array<{ x: number; y: number; w: number; h: number; area: number }> = [];

  for (let i = 0; i < mask.length; i++) {
    if (!mask[i] || seen[i]) continue;
    const stack = [i];
    seen[i] = 1;
    let minX = width;
    let minY = height;
    let maxX = 0;
    let maxY = 0;
    let area = 0;
    while (stack.length) {
      const p = stack.pop()!;
      const x = p % width;
      const y = (p / width) | 0;
      area += 1;
      if (x < minX) minX = x;
      if (y < minY) minY = y;
      if (x > maxX) maxX = x;
      if (y > maxY) maxY = y;
      const nbs = [p - 1, p + 1, p - width, p + width];
      for (const n of nbs) {
        if (n < 0 || n >= mask.length || seen[n] || !mask[n]) continue;
        const nx = n % width;
        if (Math.abs(nx - x) > 1) continue;
        seen[n] = 1;
        stack.push(n);
      }
    }
    const w = maxX - minX + 1;
    const h = maxY - minY + 1;
    if (area >= 15 && h >= 8 && w >= 3) {
      boxes.push({ x: minX, y: minY, w, h, area });
    }
  }

  const split: typeof boxes = [];
  for (const b of boxes) {
    if (b.w <= 18) {
      split.push(b);
      continue;
    }
    const cols = new Array<number>(b.w).fill(0);
    for (let y = b.y; y < b.y + b.h; y++) {
      for (let x = b.x; x < b.x + b.w; x++) {
        if (mask[y * width + x]) cols[x - b.x]! += 1;
      }
    }
    const lo = Math.max(1, Math.floor(b.w / 3));
    const hi = Math.max(lo + 1, Math.floor((2 * b.w) / 3));
    let cut = lo;
    let best = Infinity;
    for (let i = lo; i < hi; i++) {
      if (cols[i]! < best) {
        best = cols[i]!;
        cut = i;
      }
    }
    split.push({ x: b.x, y: b.y, w: Math.max(cut, 1), h: b.h, area: b.area });
    split.push({
      x: b.x + cut + 1,
      y: b.y,
      w: Math.max(b.w - cut - 1, 1),
      h: b.h,
      area: b.area,
    });
  }

  const kept = split.filter((b) => b.w >= 3 && b.h >= 8).sort((a, b) => a.x - b.x);
  const chosen =
    kept.length > 2
      ? [...kept].sort((a, b) => b.w * b.h - a.w * a.h).slice(0, 2).sort((a, b) => a.x - b.x)
      : kept;

  return chosen.map((b) => {
    const g = new Uint8Array(b.w * b.h);
    for (let y = 0; y < b.h; y++) {
      for (let x = 0; x < b.w; x++) {
        g[y * b.w + x] = mask[(b.y + y) * width + b.x + x] ? 1 : 0;
      }
    }
    return normalize(g, b.w, b.h);
  });
}

function normalize(g: Uint8Array, w: number, h: number): Bin {
  let minX = w;
  let minY = h;
  let maxX = 0;
  let maxY = 0;
  let any = false;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      if (!g[y * w + x]) continue;
      any = true;
      if (x < minX) minX = x;
      if (y < minY) minY = y;
      if (x > maxX) maxX = x;
      if (y > maxY) maxY = y;
    }
  }
  if (!any) return new Uint8Array(NORM_W * NORM_H);
  const cw = maxX - minX + 1;
  const ch = maxY - minY + 1;
  const out = new Uint8Array(NORM_W * NORM_H);
  for (let y = 0; y < NORM_H; y++) {
    for (let x = 0; x < NORM_W; x++) {
      let on = 0;
      const x0 = minX + Math.floor((x * cw) / NORM_W);
      const x1 = minX + Math.floor(((x + 1) * cw) / NORM_W);
      const y0 = minY + Math.floor((y * ch) / NORM_H);
      const y1 = minY + Math.floor(((y + 1) * ch) / NORM_H);
      let tot = 0;
      for (let yy = y0; yy < Math.max(y0 + 1, y1); yy++) {
        for (let xx = x0; xx < Math.max(x0 + 1, x1); xx++) {
          tot += 1;
          if (g[yy * w + xx]) on += 1;
        }
      }
      out[y * NORM_W + x] = tot > 0 && on / tot > 0.4 ? 1 : 0;
    }
  }
  return out;
}

function sideMask(bgr: Uint8Array, width: number, height: number, side: "L" | "R"): Uint8Array {
  const bandY = 14;
  const bandH = height - bandY;
  const mask = new Uint8Array(width * bandH);
  for (let y = 0; y < bandH; y++) {
    for (let x = 0; x < width; x++) {
      const i = ((y + bandY) * width + x) * 3;
      const b = bgr[i] ?? 0;
      const g = bgr[i + 1] ?? 0;
      const r = bgr[i + 2] ?? 0;
      const bright = Math.max(b, g, r) > 150;
      const on =
        side === "L" ? bright && b > r + 20 : bright && r > b + 20;
      if (on) mask[y * width + x] = 1;
    }
  }
  return mask;
}

function bestDigit(glyph: Bin): { digit: number; margin: number } {
  let best = -1;
  let bestS = -1;
  let second = -1;
  for (let d = 0; d <= 9; d++) {
    const s = matchDigit(glyph, String(d));
    if (s > bestS) {
      second = bestS;
      bestS = s;
      best = d;
    } else if (s > second) {
      second = s;
    }
  }
  return { digit: best, margin: bestS - Math.max(second, 0) };
}

/**
 * 1 枚のスコア帯から、片側の表示の数字を読む。読めなければ null。
 * いまのスコアとは比べない。採用の規則はドメイン側（ADR 0177–0183）。
 */
export function readScoreSide(
  bgr: Uint8Array,
  width: number,
  height: number,
  side: "L" | "R",
): number | null {
  const glyphs = componentGlyphs(sideMask(bgr, width, height, side), width, height - 14);
  if (glyphs.length !== 2) return null;
  const tens = bestDigit(glyphs[0]!);
  const ones = bestDigit(glyphs[1]!);
  if (tens.digit < 0 || ones.digit < 0) return null;
  if (tens.margin < 4 || ones.margin < 8) return null;
  return tens.digit * 10 + ones.digit;
}

/**
 * 1 秒 1 枚のスコア帯（BGR）を、そのまま読みの列にする。
 * `frame = index * fps`。
 */
export function readScoreTimeline(
  crops: Uint8Array,
  cropWidth: number,
  cropHeight: number,
  fps: number,
): ScoreRead[] {
  const stride = cropWidth * cropHeight * 3;
  const count = Math.floor(crops.length / stride);
  const reads: ScoreRead[] = [];
  for (let i = 0; i < count; i++) {
    const bgr = crops.subarray(i * stride, (i + 1) * stride);
    reads.push({
      frame: i * fps,
      left: readScoreSide(bgr, cropWidth, cropHeight, "L"),
      right: readScoreSide(bgr, cropWidth, cropHeight, "R"),
    });
  }
  return reads;
}
