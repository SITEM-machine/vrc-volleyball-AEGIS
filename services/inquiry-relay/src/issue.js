// 問い合わせの JSON を確かめ、GitHub Issue の題と本文にする（ADR 0204）。
// アプリ側の形（apps/studio/aegis/inquiry.py の issue_body）とそろえる。

export const CATEGORIES = {
  bug: { name: "不具合の報告", label: "bug" },
  request: { name: "要望・改善の提案", label: "enhancement" },
  question: { name: "使い方の質問", label: "question" },
  other: { name: "その他", label: "inquiry:other" },
};

export const LIMITS = { title: 80, bodyMin: 10, body: 4000, log: 6000, version: 32, os: 160 };

export class InvalidInquiry extends Error {}

function str(v, max, name, { required = true } = {}) {
  if (v === undefined || v === null || v === "") {
    if (required) throw new InvalidInquiry(`${name} がありません`);
    return "";
  }
  if (typeof v !== "string") throw new InvalidInquiry(`${name} の形が違います`);
  const s = v.replace(/\r\n?/g, "\n").trim();
  if (s.length > max) throw new InvalidInquiry(`${name} が長すぎます`);
  return s;
}

// Issue の中でメンションや参照にならないよう、@ と # の後ろに見えない区切りを入れる
function defuse(s) {
  return s.replace(/@(?=[A-Za-z0-9])/g, "@​").replace(/(^|\s)#(?=\d)/g, "$1#​");
}

// コードブロックを閉じさせない
function fence(s) {
  return s.replace(/`{3,}/g, (m) => m.split("").join("​"));
}

export function parseInquiry(d) {
  if (!d || typeof d !== "object" || Array.isArray(d)) throw new InvalidInquiry("JSON の形が違います");
  const category = str(d.category, 16, "category");
  if (!Object.hasOwn(CATEGORIES, category)) throw new InvalidInquiry("category が違います");
  const title = str(d.title, LIMITS.title, "title");
  const body = str(d.body, LIMITS.body, "body");
  if (body.length < LIMITS.bodyMin) throw new InvalidInquiry("body が短すぎます");
  const appVersion = str(d.app_version, LIMITS.version, "app_version");
  if (!/^\d+(\.\d+){0,3}$/.test(appVersion)) throw new InvalidInquiry("app_version の形が違います");
  const os = str(d.os, LIMITS.os, "os", { required: false });
  const log = str(d.log, LIMITS.log, "log", { required: false });
  return { category, title, body, appVersion, os, log };
}

export function issueFor(q) {
  const cat = CATEGORIES[q.category];
  const lines = [
    "<!-- aegis-inquiry -->",
    `**種類**: ${cat.name}`,
    "",
    "### 内容",
    "",
    defuse(q.body),
    "",
    "### 動作環境",
    "",
    `- AEGIS: ${q.appVersion}`,
    `- OS: ${defuse(q.os)}`,
  ];
  if (q.log) {
    lines.push("", "<details><summary>動作の記録（末尾）</summary>", "", "```text", fence(q.log), "```", "", "</details>");
  }
  lines.push("", "---", "_アプリの問い合わせフォームから送られました。内容は利用者が書いたものです。_");
  return {
    title: `[${cat.name}] ${defuse(q.title)}`,
    body: lines.join("\n") + "\n",
    labels: ["inquiry", cat.label],
  };
}
