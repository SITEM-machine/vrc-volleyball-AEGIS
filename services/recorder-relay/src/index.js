// AEGIS の録画サーバーへの中継（Cloudflare Worker、ADR 0228）。中身は hub.js。
//
// 利用者の AEGIS（Authorization: Bearer <利用コード>）
//   GET  /status                               録画サーバーが 空き / 使用中 / 停止中 か、自分の撮影
//   POST /sessions {vrchat_name}               撮影準備を頼む（使用中なら 409、停止中なら 503）
//   GET  /sessions/:id                         進み具合（1〜2 秒おきに見に来る）
//   POST /sessions/:id/commands {command}      start / stop / finish
//   GET  /sessions/:id/recordings/:rid         録画を受け取る（Range で続きから取れる）
// 録画係（Authorization: Bearer <RECORDER_TOKEN>）
//   POST /recorder/poll                        生きている印。指示があれば受け取る
//   POST /recorder/events                      進み具合・状態
//   POST /recorder/uploads {session_id,name,size}
//   PUT  /recorder/uploads/:sid/:rid/:n        分割を上げる
//   POST /recorder/uploads/:sid/:rid/complete
import { HubCore, HubError } from "./hub.js";

const JSON_MAX = 16 * 1024;

function json(status, data, extra = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", ...extra },
  });
}

function bearer(request) {
  const m = /^Bearer\s+(\S+)$/.exec(request.headers.get("Authorization") || "");
  return m ? m[1] : "";
}

async function sha256(text) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(d), (x) => x.toString(16).padStart(2, "0")).join("");
}

// 長さや中身で比べる時間が変わらないよう、ハッシュどうしを比べる
async function same(a, b) {
  const [x, y] = await Promise.all([sha256(a), sha256(b)]);
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x.charCodeAt(i) ^ y.charCodeAt(i);
  return diff === 0;
}

// 利用コードから利用者を決める。撮影の持ち主には、コードそのものではなくハッシュを使う
export async function ownerOf(env, code) {
  if (!code || code.length < 8) return null;
  let codes;
  try {
    codes = JSON.parse(env.ACCESS_CODES || "{}");
  } catch {
    return null;
  }
  for (const known of Object.keys(codes)) {
    if (await same(known, code)) return (await sha256(`owner:${known}`)).slice(0, 32);
  }
  return null;
}

async function readJson(request) {
  const raw = await request.text();
  if (raw.length > JSON_MAX) throw new HubError(413, "大きすぎます");
  try {
    return raw ? JSON.parse(raw) : {};
  } catch {
    throw new HubError(400, "JSON を読めません");
  }
}

function recordingResponse({ object, recording }, ranged) {
  const headers = new Headers({
    "Content-Type": "application/octet-stream",
    "Accept-Ranges": "bytes",
    "Cache-Control": "private, no-store",
    "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(recording.name)}`,
  });
  const total = object.size;
  const range = ranged && object.range ? object.range : null;
  if (range) {
    const offset = range.offset ?? Math.max(0, total - (range.suffix ?? 0));
    const length = range.length ?? total - offset;
    headers.set("Content-Range", `bytes ${offset}-${offset + length - 1}/${total}`);
    headers.set("Content-Length", String(length));
    return new Response(object.body, { status: 206, headers });
  }
  headers.set("Content-Length", String(total));
  return new Response(object.body, { status: 200, headers });
}

// Durable Object の中で、道ごとに hub を呼ぶ。認証は外側（handle）で済んでいる
export async function route(hub, request, who) {
  const url = new URL(request.url);
  const p = url.pathname.split("/").filter(Boolean);
  const m = request.method;
  if (who.kind === "user") {
    const o = who.owner;
    if (m === "GET" && p.length === 1 && p[0] === "status") return json(200, await hub.status(o));
    if (p[0] === "sessions") {
      if (m === "POST" && p.length === 1) return json(201, await hub.createSession(o, await readJson(request)));
      if (m === "GET" && p.length === 2) return json(200, await hub.getSession(o, p[1]));
      if (m === "POST" && p.length === 3 && p[2] === "commands") return json(202, await hub.command(o, p[1], await readJson(request)));
      if (m === "GET" && p.length === 4 && p[2] === "recordings") {
        const ranged = request.headers.has("Range");
        return recordingResponse(await hub.download(o, p[1], p[3], ranged ? request.headers : null), ranged);
      }
    }
  } else if (p[0] === "recorder") {
    if (m === "POST" && p.length === 2 && p[1] === "poll") return json(200, await hub.recorderPoll());
    if (m === "POST" && p.length === 2 && p[1] === "events") return json(200, await hub.recorderEvent(await readJson(request)));
    if (p[1] === "uploads") {
      if (m === "POST" && p.length === 2) return json(201, await hub.uploadStart(await readJson(request)));
      if (m === "PUT" && p.length === 5) {
        const length = Number(request.headers.get("Content-Length") || "0");
        return json(200, await hub.uploadPart(p[2], p[3], Number(p[4]), request.body, length));
      }
      if (m === "POST" && p.length === 5 && p[4] === "complete") return json(200, await hub.uploadComplete(p[2], p[3]));
    }
  }
  return json(404, { error: "not found" });
}

export async function routeSafely(hub, request, who) {
  try {
    return await route(hub, request, who);
  } catch (e) {
    if (e instanceof HubError) return json(e.status, { error: e.message, ...e.extra });
    console.error("中継の中で失敗しました", e && e.stack ? e.stack : e);
    return json(500, { error: "中継の中で失敗しました" });
  }
}

export class Hub {
  constructor(state, env) {
    this.hub = new HubCore(state.storage, env.BUCKET);
  }

  async fetch(request) {
    const kind = request.headers.get("X-Aegis-Kind");
    if (kind === "cleanup") return json(200, { removed: await this.hub.cleanup() });
    const who = kind === "recorder" ? { kind } : { kind: "user", owner: request.headers.get("X-Aegis-Owner") };
    return routeSafely(this.hub, request, who);
  }
}

function stub(env) {
  return env.HUB.get(env.HUB.idFromName("main"));
}

// 認証して Durable Object へ渡す。forward は試験で差し替える
export async function handle(request, env, forward = (req) => stub(env).fetch(req)) {
  const url = new URL(request.url);
  if (url.pathname === "/health") return json(200, { ok: true });
  if (!(request.headers.get("User-Agent") || "").startsWith("AEGIS/")) return json(403, { error: "アプリから送ってください" });
  if (!env.ACCESS_CODES || !env.RECORDER_TOKEN) return json(503, { error: "中継の設定が済んでいません" });

  if (env.PER_IP_LIMITER) {
    const ip = request.headers.get("CF-Connecting-IP") || "unknown";
    const { success } = await env.PER_IP_LIMITER.limit({ key: ip });
    if (!success) return json(429, { error: "too many requests" }, { "Retry-After": "60" });
  }

  const token = bearer(request);
  const headers = new Headers(request.headers);
  headers.delete("X-Aegis-Kind");
  headers.delete("X-Aegis-Owner");
  if (url.pathname.startsWith("/recorder/")) {
    if (!token || !(await same(token, env.RECORDER_TOKEN))) return json(401, { error: "録画サーバーの合言葉が違います" });
    headers.set("X-Aegis-Kind", "recorder");
  } else {
    const owner = await ownerOf(env, token);
    if (!owner) return json(401, { error: "利用コードが違います" });
    headers.set("X-Aegis-Kind", "user");
    headers.set("X-Aegis-Owner", owner);
  }
  return forward(new Request(request, { headers }));
}

export default {
  fetch: (request, env) => handle(request, env),
  // 3 日過ぎた撮影と録画を消す
  scheduled: async (_event, env) => {
    await stub(env).fetch(new Request("https://hub/cleanup", { method: "POST", headers: { "X-Aegis-Kind": "cleanup" } }));
  },
};
