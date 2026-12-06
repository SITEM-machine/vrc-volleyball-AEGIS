// node --test services/inquiry-relay/test
import assert from "node:assert/strict";
import { test } from "node:test";

import { handle } from "../src/index.js";
import { issueFor, parseInquiry } from "../src/issue.js";

const good = { category: "bug", title: "止まる", body: "解析が 0% のまま進みません。", app_version: "0.1.8", os: "Windows 10" };
const env = { GITHUB_TOKEN: "t", GITHUB_REPO: "o/r" };

function req(data, { ua = "AEGIS/0.1.8", method = "POST", path = "/inquiry" } = {}) {
  const body = method === "POST" ? JSON.stringify(data) : undefined;
  return new Request(`https://relay.example${path}`, { method, body, headers: { "User-Agent": ua, "Content-Type": "application/json" } });
}

function fakeGitHub(calls, status = 201) {
  return async (url, init) => {
    calls.push({ url, init, body: JSON.parse(init.body) });
    return new Response(JSON.stringify({ number: 7, html_url: "https://github.com/o/r/issues/7" }), { status });
  };
}

test("正しい問い合わせは Issue になる", async () => {
  const calls = [];
  const res = await handle(req(good), env, fakeGitHub(calls));
  assert.equal(res.status, 201);
  assert.deepEqual(await res.json(), { number: 7, url: "https://github.com/o/r/issues/7" });
  assert.equal(calls[0].url, "https://api.github.com/repos/o/r/issues");
  assert.equal(calls[0].init.headers.Authorization, "Bearer t");
  assert.deepEqual(calls[0].body.labels, ["inquiry", "bug"]);
  assert.equal(calls[0].body.title, "[不具合の報告] 止まる");
});

test("アプリ以外・GET・別の道は受け付けない", async () => {
  assert.equal((await handle(req(good, { ua: "curl/8" }), env)).status, 403);
  assert.equal((await handle(req(good, { method: "GET" }), env)).status, 405);
  assert.equal((await handle(req(good, { path: "/x" }), env)).status, 404);
});

test("形の違う問い合わせは 400", async () => {
  for (const bad of [{ ...good, category: "x" }, { ...good, body: "短" }, { ...good, title: "あ".repeat(81) }, { ...good, app_version: "1; rm" }, [1]]) {
    const res = await handle(req(bad), env, fakeGitHub([]));
    assert.equal(res.status, 400, JSON.stringify(bad));
  }
});

test("回数を超えたら 429", async () => {
  const env2 = { ...env, PER_IP_LIMITER: { limit: async () => ({ success: false }) } };
  assert.equal((await handle(req(good), env2, fakeGitHub([]))).status, 429);
});

test("GitHub が失敗したら 502", async () => {
  assert.equal((await handle(req(good), env, fakeGitHub([], 500))).status, 502);
});

test("メンションと Issue 参照、コードブロックの閉じを無害にする", () => {
  const q = parseInquiry({ ...good, body: "@octocat を呼ぶ #12 を閉じる", log: "a\n```\nb" });
  const { body } = issueFor(q);
  assert.ok(!body.includes("@octocat") && body.includes("@​octocat"));
  assert.ok(!/\s#12/.test(body));
  assert.equal(body.split("```").length - 1, 2);
});
