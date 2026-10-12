const REASON_JA: Record<string, string> = {
  "not-mp4": "拡張子が .mp4 ではありません",
  "invalid-resolution": "FHD または 4K ではありません",
  "invalid-parallel-resolution":
    "2画面並列は 3840×1080 または 7680×2160 のみ取り込めます",
  "mixed-resolution": "見下ろしと横の解像度が一致しません",
  "invalid-fps": "毎秒コマ数は 30 または 60 だけ指定できます",
  "bounds-exceed-source": "試合区間が元映像の範囲外です",
  "separate-bounds-not-in-both":
    "試合区間が見下ろしと横の両方に収まっていません",
  "duplicate-display-name": "同じ表示名を左右で重複して付けられません",
};

export function importRejectMessage(reason: string): string {
  return REASON_JA[reason] ?? reason;
}
