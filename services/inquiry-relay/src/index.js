// AEGIS の問い合わせ中継（Cloudflare Worker、ADR 0204）。
//
// アプリから POST /inquiry で JSON を受け取り、確かめてから GitHub Issue を作る。
// GitHub のトークン（Issues の読み書きだけ・このリポジトリだけ）は Worker のシークレットに置き、
// アプリには埋め込まない。送り元の IP ごとと全体で回数を絞る。
import { InvalidInquiry, issueFor, parseInquiry } from "./issue.js";

const MAX_BYTES = 16 * 1024;

function json(status, data, extra = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...extra },
  });
}

async function limited(env, ip) {
  // バインディングが無い（ローカルの試験など）ときは絞らない
  if (env.PER_IP_LIMITER) {
    const { success } = await env.PER_IP_LIMITER.limit({ key: ip });
    if (!success) return true;
  }
  if (env.GLOBAL_LIMITER) {
    const { success } = await env.GLOBAL_LIMITER.limit({ key: "all" });
    if (!success) return true;
  }
  return false;
}

export async function createIssue(env, issue, fetcher = fetch) {
  const repo = env.GITHUB_REPO;
  const res = await fetcher(`https://api.github.com/repos/${repo}/issues`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "aegis-inquiry-relay",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(issue),
  });
  if (!res.ok) {
    const text = await res.text();
    console.error("GitHub に Issue を作れませんでした", res.status, text.slice(0, 500));
    throw new Error(`github ${res.status}`);
  }
  const d = await res.json();
  return { number: d.number, url: d.html_url };
}

export async function handle(request, env, fetcher = fetch) {
  const url = new URL(request.url);
  if (url.pathname === "/health") return json(200, { ok: true });
  if (url.pathname !== "/inquiry") return json(404, { error: "not found" });
  if (request.method !== "POST") return json(405, { error: "POST だけ受け付けます" }, { Allow: "POST" });
  if (!(request.headers.get("User-Agent") || "").startsWith("AEGIS/")) return json(403, { error: "アプリから送ってください" });
  if (!env.GITHUB_TOKEN || !env.GITHUB_REPO) return json(503, { error: "中継の設定が済んでいません" });

  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  if (await limited(env, ip)) return json(429, { error: "too many requests" }, { "Retry-After": "60" });

  const len = Number(request.headers.get("Content-Length") || "0");
  if (len > MAX_BYTES) return json(413, { error: "大きすぎます" });
  const raw = await request.text();
  if (raw.length > MAX_BYTES) return json(413, { error: "大きすぎます" });

  let q;
  try {
    q = parseInquiry(JSON.parse(raw));
  } catch (e) {
    if (e instanceof InvalidInquiry) return json(400, { error: e.message });
    if (e instanceof SyntaxError) return json(400, { error: "JSON を読めません" });
    throw e;
  }
  try {
    const made = await createIssue(env, issueFor(q), fetcher);
    return json(201, made);
  } catch {
    return json(502, { error: "受け付けに失敗しました。時間をおいて送ってください" });
  }
}

export default {
  fetch: (request, env) => handle(request, env),
};
