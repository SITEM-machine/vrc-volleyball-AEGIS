// 録画サーバーへの中継の中身（ADR 0228）。Cloudflare に依存しない形で書き、node のテストで確かめる。
//
// 登場するのは 2 者。利用者の AEGIS（利用コードで確かめる）と、録画サーバーの録画係（専用の合言葉）。
// 録画係は家のルーターの内側に居るので、自分から数秒おきに poll して指示を受け取り、結果を event で返す。
// 撮影（session）は同時に 1 件だけ。使用中に別の人が頼んだら断る（順番待ちは作らない）。
// 録画は R2 に分割して上げ、頼んだ本人だけが受け取れる。終わった撮影は 3 日で録画ごと消す。

export const OFFLINE_AFTER_MS = 20_000; // 録画係の poll がこれだけ途絶えたら「停止中」
export const KEEP_MS = 3 * 24 * 3600 * 1000; // 終わった撮影と録画を残す長さ
export const MAX_LINES = 60; // 進み具合の行を持つ上限
export const MAX_RECORDINGS = 40; // 1 回の撮影で受け付ける録画の本数
export const PART_MAX_BYTES = 64 * 1024 * 1024; // 分割 1 つの上限
export const FILE_MAX_BYTES = 40 * 1024 * 1024 * 1024; // 録画 1 本の上限

const ACTIVE = new Set(["preparing", "ready", "recording"]);
const ENDED = new Set(["finished", "failed"]);
const USER_COMMANDS = new Set(["start", "stop", "finish"]);
const LEVELS = new Set(["ok", "warn", "ng", "info"]);

export class HubError extends Error {
  constructor(status, message, extra = {}) {
    super(message);
    this.status = status;
    this.extra = extra;
  }
}

function newId(prefix) {
  const b = new Uint8Array(12);
  crypto.getRandomValues(b);
  return prefix + Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}

function text(v, max) {
  if (typeof v !== "string") return "";
  return v.replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, max);
}

export class HubCore {
  // storage: Durable Object の storage と同じ形（get / put / delete / list({prefix})）
  // bucket: R2 のバケットと同じ形。now: 時刻（ミリ秒）を返す関数
  constructor(storage, bucket, now = () => Date.now()) {
    this.storage = storage;
    this.bucket = bucket;
    this.now = now;
  }

  async _session(id) {
    return typeof id === "string" && /^s_[0-9a-f]{24}$/.test(id) ? (await this.storage.get(`session:${id}`)) || null : null;
  }

  async _save(s) {
    s.rev = (s.rev || 0) + 1;
    s.updated = this.now();
    await this.storage.put(`session:${s.id}`, s);
  }

  async _active() {
    const id = await this.storage.get("active");
    if (!id) return null;
    const s = await this._session(id);
    if (!s || !ACTIVE.has(s.state)) {
      await this.storage.delete("active");
      return null;
    }
    return s;
  }

  async _recorderOnline() {
    const seen = (await this.storage.get("recorder_seen")) || 0;
    return this.now() - seen < OFFLINE_AFTER_MS;
  }

  _view(s, online) {
    return {
      id: s.id,
      state: s.state,
      rev: s.rev,
      lines: s.lines,
      error: s.error || "",
      recorder_online: online,
      recordings: s.recordings.map((r) => ({ id: r.id, name: r.name, size: r.size, ready: r.ready, uploaded: r.uploaded })),
    };
  }

  async _owned(owner, id) {
    const s = await this._session(id);
    if (!s || s.owner !== owner) throw new HubError(404, "その撮影は見つかりません");
    return s;
  }

  // ---- 利用者 ----

  async status(owner) {
    const online = await this._recorderOnline();
    const active = await this._active();
    const mine = active && active.owner === owner ? this._view(active, online) : null;
    return { recorder: !online ? "offline" : active ? "busy" : "idle", session: mine };
  }

  async createSession(owner, input) {
    const name = text(input && input.vrchat_name, 64);
    if (!name) throw new HubError(400, "VRChat の表示名を入れてください");
    if (!(await this._recorderOnline())) throw new HubError(503, "録画サーバーはいま止まっています");
    const active = await this._active();
    if (active) {
      const extra = active.owner === owner ? { session_id: active.id } : {};
      throw new HubError(409, "録画サーバーはいま使用中です", extra);
    }
    const s = {
      id: newId("s_"), owner, vrchat_name: name, state: "preparing", rev: 0, lines: [], error: "",
      recordings: [], created: this.now(), client_seen: this.now(), ended: 0,
    };
    await this._save(s);
    await this.storage.put("active", s.id);
    await this._enqueue(s.id, "prepare", { inviter: name });
    return this._view(s, true);
  }

  async getSession(owner, id) {
    const s = await this._owned(owner, id);
    if (ACTIVE.has(s.state)) {
      s.client_seen = this.now();
      await this.storage.put(`session:${s.id}`, s); // 見に来ただけなので rev は進めない
    }
    return this._view(s, await this._recorderOnline());
  }

  async command(owner, id, input) {
    const cmd = input && input.command;
    if (!USER_COMMANDS.has(cmd)) throw new HubError(400, "その指示は受け付けていません");
    const s = await this._owned(owner, id);
    if (!ACTIVE.has(s.state)) throw new HubError(409, "この撮影はもう終わっています");
    if (!(await this._recorderOnline())) {
      if (cmd !== "finish") throw new HubError(503, "録画サーバーと連絡が取れません");
      // 録画係が落ちているあいだに「撮影終了」されたら、中継の側で撮影を閉じて、次の人が頼めるようにする。
      // 録画係は戻ってきたとき、自分の撮影が無くなっているのを見て自分で片付ける（recorderPoll の session）
      s.state = "finished";
      s.ended = this.now();
      s.lines.push({ level: "warn", text: "録画サーバーと連絡が取れないまま、撮影を終えました。" });
      await this._save(s);
      await this.storage.delete("active");
      return this._view(s, false);
    }
    await this._enqueue(s.id, cmd, {});
    return this._view(s, true);
  }

  async download(owner, id, rid, rangeHeaders) {
    const s = await this._owned(owner, id);
    const r = s.recordings.find((x) => x.id === rid);
    if (!r || !r.ready) throw new HubError(404, "その録画はまだ受け取れません");
    const obj = await this.bucket.get(r.key, rangeHeaders ? { range: rangeHeaders } : {});
    if (!obj) throw new HubError(404, "その録画はもう残っていません");
    return { object: obj, recording: r };
  }

  // ---- 録画係 ----

  async _enqueue(sessionId, command, args) {
    const seq = ((await this.storage.get("seq")) || 0) + 1;
    await this.storage.put("seq", seq);
    const q = (await this.storage.get("commands")) || [];
    q.push({ seq, session_id: sessionId, command, args });
    await this.storage.put("commands", q);
  }

  async recorderPoll() {
    await this.storage.put("recorder_seen", this.now());
    const active = await this._active();
    const q = (await this.storage.get("commands")) || [];
    if (q.length) await this.storage.put("commands", []);
    return {
      session: active ? active.id : null,
      // 利用者の AEGIS が最後に見に来てからの時間。長く途絶えたら録画係が自分で片付ける
      client_idle_ms: active ? this.now() - active.client_seen : 0,
      commands: active ? q.filter((c) => c.session_id === active.id) : [],
    };
  }

  async recorderEvent(input) {
    const s = await this._session(input && input.session_id);
    if (!s) throw new HubError(404, "その撮影は見つかりません");
    if (ENDED.has(s.state)) throw new HubError(409, "この撮影はもう終わっています");
    for (const ln of Array.isArray(input.lines) ? input.lines.slice(0, 20) : []) {
      const t = text(ln && ln.text, 300);
      if (t) s.lines.push({ level: LEVELS.has(ln.level) ? ln.level : "info", text: t });
    }
    if (s.lines.length > MAX_LINES) s.lines = s.lines.slice(-MAX_LINES);
    if (input.state !== undefined) {
      if (!ACTIVE.has(input.state) && !ENDED.has(input.state)) throw new HubError(400, "状態の名前が違います");
      s.state = input.state;
    }
    if (input.error !== undefined) s.error = text(input.error, 500);
    if (ENDED.has(s.state)) {
      s.ended = this.now();
      if ((await this.storage.get("active")) === s.id) await this.storage.delete("active");
    }
    await this._save(s);
    return { ok: true, rev: s.rev };
  }

  async uploadStart(input) {
    const s = await this._session(input && input.session_id);
    if (!s) throw new HubError(404, "その撮影は見つかりません");
    if (s.ended && this.now() - s.ended > 6 * 3600 * 1000) throw new HubError(409, "この撮影はもう締め切りました");
    if (s.recordings.length >= MAX_RECORDINGS) throw new HubError(409, "録画の本数が多すぎます");
    const size = Number(input.size);
    if (!Number.isInteger(size) || size <= 0 || size > FILE_MAX_BYTES) throw new HubError(400, "録画の大きさが違います");
    const name = text(input.name, 120).replace(/[\\/:*?"<>|]/g, "_") || "recording.mp4";
    const rid = newId("r_");
    const key = `${s.id}/${rid}`;
    const up = await this.bucket.createMultipartUpload(key);
    s.recordings.push({ id: rid, name, size, key, upload_id: up.uploadId, parts: [], uploaded: 0, ready: false });
    await this._save(s);
    return { recording_id: rid };
  }

  async _recording(sessionId, rid) {
    const s = await this._session(sessionId);
    const r = s && s.recordings.find((x) => x.id === rid);
    if (!r) throw new HubError(404, "その録画は見つかりません");
    if (r.ready) throw new HubError(409, "その録画はもう上げ終わっています");
    return { s, r };
  }

  async uploadPart(sessionId, rid, number, body, length) {
    const { s, r } = await this._recording(sessionId, rid);
    if (!Number.isInteger(number) || number < 1 || number > 10000) throw new HubError(400, "分割の番号が違います");
    if (!Number.isInteger(length) || length <= 0 || length > PART_MAX_BYTES) throw new HubError(413, "分割が大きすぎます");
    const up = this.bucket.resumeMultipartUpload(r.key, r.upload_id);
    const part = await up.uploadPart(number, body);
    r.parts = r.parts.filter((p) => p.partNumber !== number); // 送り直しは置き換え
    r.parts.push({ partNumber: part.partNumber, etag: part.etag, size: length });
    r.uploaded = r.parts.reduce((a, p) => a + p.size, 0);
    await this._save(s);
    return { ok: true, uploaded: r.uploaded };
  }

  async uploadComplete(sessionId, rid) {
    const { s, r } = await this._recording(sessionId, rid);
    if (r.uploaded !== r.size) throw new HubError(409, `録画がまだ全部届いていません（${r.uploaded} / ${r.size}）`);
    const up = this.bucket.resumeMultipartUpload(r.key, r.upload_id);
    const parts = [...r.parts].sort((a, b) => a.partNumber - b.partNumber).map(({ partNumber, etag }) => ({ partNumber, etag }));
    await up.complete(parts);
    r.ready = true;
    r.parts = [];
    await this._save(s);
    return { ok: true };
  }

  // ---- 後片付け（定期実行）----

  async cleanup() {
    const all = await this.storage.list({ prefix: "session:" });
    let removed = 0;
    for (const [key, s] of all) {
      // 終わっていない撮影でも、ずっと動きが無ければ（録画係が戻らなかった等）終わったものとして扱う
      const ended = s.ended || (this.now() - s.updated > KEEP_MS ? s.updated : 0);
      if (!ended || this.now() - ended < KEEP_MS) continue;
      for (const r of s.recordings) {
        if (!r.ready) {
          try { await this.bucket.resumeMultipartUpload(r.key, r.upload_id).abort(); } catch { /* もう無い */ }
        }
        await this.bucket.delete(r.key);
      }
      if ((await this.storage.get("active")) === s.id) await this.storage.delete("active");
      await this.storage.delete(key);
      removed += 1;
    }
    return removed;
  }
}
