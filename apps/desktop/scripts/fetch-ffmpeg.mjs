import { createWriteStream } from "node:fs";
import { mkdir, rm, stat, copyFile } from "node:fs/promises";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import path from "node:path";
import { fileURLToPath } from "node:url";

const VERSION = "9.0.2";
const ZIP_NAME = `ffmpeg-${VERSION}-essentials_build.zip`;
const URL = `https://github.com/GyanD/codexffmpeg/releases/download/${VERSION}/${ZIP_NAME}`;

const destDir = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "../src-tauri/resources/ffmpeg",
);

async function isBundledExe(filePath) {
  try {
    const info = await stat(filePath);
    return info.isFile() && info.size > 1_000_000;
  } catch {
    return false;
  }
}

const ffmpeg = path.join(destDir, "ffmpeg.exe");
const ffprobe = path.join(destDir, "ffprobe.exe");
if ((await isBundledExe(ffmpeg)) && (await isBundledExe(ffprobe))) {
  process.exit(0);
}

await mkdir(destDir, { recursive: true });
const tmpDir = path.join(destDir, "_download");
await rm(tmpDir, { recursive: true, force: true });
await mkdir(tmpDir, { recursive: true });
const zipPath = path.join(tmpDir, ZIP_NAME);

process.stderr.write(`FFmpeg ${VERSION} を同梱用に取得しています…\n`);
const response = await fetch(URL);
if (!response.ok || !response.body) {
  throw new Error(`FFmpeg の取得に失敗しました: ${response.status}`);
}
await pipeline(Readable.fromWeb(response.body), createWriteStream(zipPath));

const exec = promisify(execFile);
const tar =
  process.platform === "win32"
    ? path.join(process.env.SystemRoot ?? "C:\\Windows", "System32", "tar.exe")
    : "tar";
await exec(tar, ["-xf", zipPath, "-C", tmpDir]);

const extracted = path.join(
  tmpDir,
  `ffmpeg-${VERSION}-essentials_build`,
  "bin",
);
await copyFile(path.join(extracted, "ffmpeg.exe"), ffmpeg);
await copyFile(path.join(extracted, "ffprobe.exe"), ffprobe);
await rm(tmpDir, { recursive: true, force: true });
process.stderr.write("FFmpeg を同梱フォルダへ置きました。\n");
