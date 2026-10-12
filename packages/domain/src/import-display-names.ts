export type DisplayNamesRejectReason = "duplicate-display-name";

const SLOT_COUNT = 4;

export function normalizeImportDisplayNames(
  left: string[],
  right: string[],
): { left: string[]; right: string[] } {
  const pad = (side: string[]) =>
    [...side.slice(0, SLOT_COUNT), ...Array(SLOT_COUNT).fill("")].slice(
      0,
      SLOT_COUNT,
    );
  return {
    left: pad(left).map((s) => s.trim()),
    right: pad(right).map((s) => s.trim()),
  };
}

/** ADR 0006: 左右をまたいで同じ表示名は不可（空は無視） */
export function validateImportDisplayNames(
  left: string[],
  right: string[],
):
  | { ok: true }
  | { ok: false; reason: DisplayNamesRejectReason } {
  const { left: l, right: r } = normalizeImportDisplayNames(left, right);
  const seen = new Set<string>();
  for (const name of [...l, ...r]) {
    if (name === "") continue;
    if (seen.has(name)) {
      return { ok: false, reason: "duplicate-display-name" };
    }
    seen.add(name);
  }
  return { ok: true };
}
