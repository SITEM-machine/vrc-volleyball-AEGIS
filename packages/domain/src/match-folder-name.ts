const INVALID_WIN_CHARS = /[<>:"/\\|?*\x00-\x1f]/g;

/** ADR 0058, 0059: フォルダ名＝試合名（見下ろしファイル名） */
export function matchFolderNameFromOverheadFilename(filename: string): string {
  const base = filename.replace(/[\\/]+$/, "").split(/[/\\]/).pop() ?? filename;
  const trimmed = base.trim();
  const sanitized = trimmed.replace(INVALID_WIN_CHARS, "_");
  return sanitized.length > 0 ? sanitized : "match";
}

export function uniqueFolderName(base: string, existing: string[]): string {
  if (!existing.includes(base)) return base;
  let i = 2;
  while (existing.includes(`${base} (${i})`)) i += 1;
  return `${base} (${i})`;
}
