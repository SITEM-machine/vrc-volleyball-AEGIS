/** タイムゾーンを持たない壁時計の日時（ADR 0086） */
export type WallClockDateTime = {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
};

export function formatWallClockDateTime(dt: WallClockDateTime): string {
  const y = String(dt.year);
  const m = String(dt.month).padStart(2, "0");
  const d = String(dt.day).padStart(2, "0");
  const h = String(dt.hour).padStart(2, "0");
  const min = String(dt.minute).padStart(2, "0");
  return `${y}-${m}-${d} ${h}:${min}`;
}

function isValidCalendarDate(
  year: number,
  month: number,
  day: number,
): boolean {
  if (month < 1 || month > 12 || day < 1) return false;
  const last = new Date(year, month, 0).getDate();
  return day <= last;
}

const DATE_PATTERNS = [
  /^(\d{4})(\d{2})(\d{2})/,
  /^(\d{4})-(\d{2})-(\d{2})/,
  /^(\d{4})_(\d{2})_(\d{2})/,
] as const;

const TIME_AFTER_DATE = /^(\d{2})(\d{2})|^(\d{2})-(\d{2})|^(\d{2}):(\d{2})/;

/**
 * 見下ろしファイル名から試合日時の初期値（ADR 0060–0062, 0061）
 */
export function parseMatchDateTimeFromOverheadFilename(
  filename: string,
): WallClockDateTime | null {
  const base = filename.replace(/\.[^.]+$/, "");

  for (const pattern of DATE_PATTERNS) {
    const match = base.match(pattern);
    if (!match) continue;

    const year = Number(match[1]);
    const month = Number(match[2]);
    const day = Number(match[3]);
    if (!isValidCalendarDate(year, month, day)) return null;

    const rest = base.slice(match[0].length).replace(/^[^0-9]+/, "");
    const timeMatch = rest.match(TIME_AFTER_DATE);
    if (!timeMatch) {
      return { year, month, day, hour: 0, minute: 0 };
    }

    const hour = Number(
      timeMatch[1] ?? timeMatch[3] ?? timeMatch[5],
    );
    const minute = Number(
      timeMatch[2] ?? timeMatch[4] ?? timeMatch[6],
    );
    if (hour > 23 || minute > 59) return null;

    return { year, month, day, hour, minute };
  }

  return null;
}
