import type { MasCell } from "./mas.js";

/** ADR 0008, CONTEXT「プレー」 */
export type PlayKind = "serve" | "receive" | "set" | "spike" | "block";

export type Play = {
  kind: PlayKind;
  frame: number;
  playerId: string;
  /** 触球位置（作戦ボード用。内部はマス） */
  contactMas: MasCell | null;
};

export const PLAY_KIND_LABEL: Record<PlayKind, string> = {
  serve: "サーブ",
  receive: "レシーブ",
  set: "トス",
  spike: "スパイク",
  block: "ブロック",
};

export function playKindLabel(kind: PlayKind): string {
  return PLAY_KIND_LABEL[kind];
}
