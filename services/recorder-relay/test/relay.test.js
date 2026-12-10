// node --test services/recorder-relay/test
import assert from "node:assert/strict";
import { test } from "node:test";

import { HubCore, KEEP_MS, OFFLINE_AFTER_MS } from "../src/hub.js";
import { handle, ownerOf, routeSafely } from "../src/index.js";

class FakeStorage {
  constructor() { this.m = new Map(); }
  async get(k) { const v = this.m.get(k); return v === undefined ? undefined : structuredClone(v); }
  async put(k, v) { this.m.set(k, structuredClone(v)); }
  async delete(k) { this.m.delete(k); }
  async list({ prefix }) { return new Map([...this.m].filter(([k]) => k.startsWith(prefix)).map(([k, v]) => [k, structuredClone(v)])); }
}

function setup() {
  const clock = { t: 1_000_000 };
  const hub = new HubCore(new FakeStorage(), () => clock.t);
  return { hub, clock };
}

const env = { ACCESS_CODES: JSON.stringify({ "code-aaaa-1111": "白金", "code-bbbb-2222": "別の人" }), RECORDER_TOKEN: "recorder-secret" };

function req(path, { method = "GET", body, token = "code-aaaa-1111", ua = "AEGIS/0.2.0", headers = {} } = {}) {
  const init = { method, headers: { "User-Agent": ua, Authorization: `Bearer ${token}`, ...headers } };
  if (body !== undefined) { init.body = body instanceof Uint8Array ? body : JSON.stringify(body); }
  return new Request(`https://relay.example${path}`, init);
}

// handle の認証を通して、Durable Object の代わりに同じ hub へ渡す
function app(hub) {
  const forward = (r) => {
    const kind = r.headers.get("X-Aegis-Kind");
    return routeSafely(hub, r, kind === "recorder" ? { kind } : { kind: "user", owner: r.headers.get("X-Aegis-Owner") });
  };
  return (path, opts) => handle(req(path, opts), env, forward);
}

const REC = { token: "recorder-secret" };

test("録画係が居なければ停止中、居れば空き、頼むと使用中", async () => {
  const { hub, clock } = setup();
  const call = app(hub);
  assert.equal((await (await call("/status")).json()).recorder, "offline");
  assert.equal((await call("/sessions", { method: "POST", body: { vrchat_name: "はっきん" } })).status, 503);

  await call("/recorder/poll", { method: "POST", ...REC });
  assert.equal((await (await call("/status")).json()).recorder, "idle");

  const made = await call("/sessions", { method: "POST", body: { vrchat_name: "はっきん" } });
  assert.equal(made.status, 201);
  const s = await made.json();
  assert.equal(s.state, "preparing");
  assert.equal((await (await call("/status")).json()).recorder, "busy");

  // 別の人には断る。自分の撮影は見えない
  const other = await call("/sessions", { method: "POST", body: { vrchat_name: "x" }, token: "code-bbbb-2222" });
  assert.equal(other.status, 409);
  assert.equal((await other.json()).session_id, undefined);
  assert.equal((await call(`/sessions/${s.id}`, { token: "code-bbbb-2222" })).status, 404);
  // 本人がもう一度頼んだら、続きに戻れるよう撮影の id を返す
  const again = await call("/sessions", { method: "POST", body: { vrchat_name: "はっきん" } });
  assert.equal((await again.json()).session_id, s.id);

  clock.t += OFFLINE_AFTER_MS + 1;
  assert.equal((await (await call("/status")).json()).recorder, "offline");
});

test("指示は録画係に 1 度だけ渡り、進み具合が利用者に見える", async () => {
  const { hub } = setup();
  const call = app(hub);
  await call("/recorder/poll", { method: "POST", ...REC });
  const s = await (await call("/sessions", { method: "POST", body: { vrchat_name: "はっきん" } })).json();

  const p1 = await (await call("/recorder/poll", { method: "POST", ...REC })).json();
  assert.equal(p1.session, s.id);
  assert.deepEqual(p1.commands.map((c) => [c.command, c.args]), [["prepare", { inviter: "はっきん" }]]);
  assert.deepEqual((await (await call("/recorder/poll", { method: "POST", ...REC })).json()).commands, []);

  await call("/recorder/events", { method: "POST", ...REC, body: { session_id: s.id, state: "ready", lines: [{ level: "ok", text: "準備ができました" }] } });
  const seen = await (await call(`/sessions/${s.id}`)).json();
  assert.equal(seen.state, "ready");
  assert.deepEqual(seen.lines, [{ level: "ok", text: "準備ができました" }]);

  assert.equal((await call(`/sessions/${s.id}/commands`, { method: "POST", body: { command: "start" } })).status, 202);
  assert.equal((await call(`/sessions/${s.id}/commands`, { method: "POST", body: { command: "prepare" } })).status, 400);
  const p2 = await (await call("/recorder/poll", { method: "POST", ...REC })).json();
  assert.deepEqual(p2.commands.map((c) => c.command), ["start"]);

  await call("/recorder/events", { method: "POST", ...REC, body: { session_id: s.id, state: "finished" } });
  assert.equal((await (await call("/status")).json()).recorder, "idle");
  assert.equal((await call(`/sessions/${s.id}/commands`, { method: "POST", body: { command: "start" } })).status, 409);
});

test("録画係が落ちているあいだの撮影終了は、中継が撮影を閉じる", async () => {
  const { hub, clock } = setup();
  const call = app(hub);
  await call("/recorder/poll", { method: "POST", ...REC });
  const s = await (await call("/sessions", { method: "POST", body: { vrchat_name: "はっきん" } })).json();
  clock.t += OFFLINE_AFTER_MS + 1;
  assert.equal((await call(`/sessions/${s.id}/commands`, { method: "POST", body: { command: "start" } })).status, 503);
  const done = await (await call(`/sessions/${s.id}/commands`, { method: "POST", body: { command: "finish" } })).json();
  assert.equal(done.state, "finished");
  // 戻ってきた録画係には、撮影がもう無いことが伝わる
  assert.equal((await (await call("/recorder/poll", { method: "POST", ...REC })).json()).session, null);
});

test("録画の場所は、上げ終わってから本人にだけ見える", async () => {
  const { hub } = setup();
  const call = app(hub);
  await call("/recorder/poll", { method: "POST", ...REC });
  const s = await (await call("/sessions", { method: "POST", body: { vrchat_name: "はっきん" } })).json();
  const up = await (await call("/recorder/recordings", { method: "POST", ...REC, body: { session_id: s.id, name: "試合 1.mp4", size: 1500 } })).json();
  const base = `/recorder/recordings/${s.id}/${up.recording_id}`;
  assert.equal((await call(base, { method: "POST", ...REC, body: { uploaded: 1000 } })).status, 200);
  assert.equal((await call(base, { method: "POST", ...REC, body: { uploaded: 2000 } })).status, 400);
  let view = await (await call(`/sessions/${s.id}`)).json();
  assert.deepEqual(view.recordings, [{ id: up.recording_id, name: "試合 1.mp4", size: 1500, ready: false, uploaded: 1000, file_id: "" }]);

  assert.equal((await call(base, { method: "POST", ...REC, body: { file_id: "../x" } })).status, 400);
  assert.equal((await call(base, { method: "POST", ...REC, body: { file_id: "1AbC_dEf-GhIjKlMnOpQrStUv" } })).status, 200);
  assert.equal((await call(base, { method: "POST", ...REC, body: { uploaded: 10 } })).status, 409); // 上げ終わったあとは変えない
  view = await (await call(`/sessions/${s.id}`)).json();
  assert.deepEqual(view.recordings, [{ id: up.recording_id, name: "試合 1.mp4", size: 1500, ready: true, uploaded: 1500, file_id: "1AbC_dEf-GhIjKlMnOpQrStUv" }]);

  assert.equal((await call(`/sessions/${s.id}`, { token: "code-bbbb-2222" })).status, 404); // ほかの人には撮影ごと見えない
  assert.equal((await call(base, { method: "POST", body: { file_id: "1AbC_dEf-GhIjKlMnOpQrStUv" } })).status, 401); // 利用者は録画を登録できない
  assert.equal((await call(`/sessions/${s.id}/recordings/${up.recording_id}`)).status, 404); // 録画そのものは中継に無い
});

test("終わって 3 日過ぎた撮影の記録は消える", async () => {
  const { hub, clock } = setup();
  const call = app(hub);
  await call("/recorder/poll", { method: "POST", ...REC });
  const s = await (await call("/sessions", { method: "POST", body: { vrchat_name: "はっきん" } })).json();
  await call("/recorder/events", { method: "POST", ...REC, body: { session_id: s.id, state: "finished" } });

  clock.t += KEEP_MS - 1000;
  assert.equal(await hub.cleanup(), 0);
  clock.t += 2000;
  assert.equal(await hub.cleanup(), 1);
  assert.equal((await call(`/sessions/${s.id}`)).status, 404);
});

test("合言葉の無い・違う相手は通さない", async () => {
  const { hub } = setup();
  const call = app(hub);
  assert.equal((await call("/status", { token: "wrong-code-0000" })).status, 401);
  assert.equal((await call("/status", { ua: "curl/8" })).status, 403);
  assert.equal((await call("/recorder/poll", { method: "POST" })).status, 401); // 利用コードでは録画係になれない
  assert.equal((await call("/status", { ...REC })).status, 401); // 録画係の合言葉では利用者になれない
  assert.equal((await handle(req("/status"), {})).status, 503);
  assert.equal((await handle(req("/health"), {})).status, 200);
  // 外から持ち主を名乗っても、認証で決めた持ち主に置き換わる
  const res = await call("/status", { headers: { "X-Aegis-Owner": "someone", "X-Aegis-Kind": "recorder" } });
  assert.equal(res.status, 200);
  assert.equal(await ownerOf(env, "short"), null);
});
