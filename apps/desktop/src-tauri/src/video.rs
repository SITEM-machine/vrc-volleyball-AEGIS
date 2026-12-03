use serde::Serialize;
use std::io::{BufRead, BufReader};
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, PoisonError};
use std::time::{Duration, Instant};

#[derive(Serialize, Clone)]
#[serde(rename_all = "camelCase")]
pub struct Mp4Probe {
    pub width: u32,
    pub height: u32,
    pub last_frame: u32,
    pub metadata_fps: Option<f64>,
}

#[derive(Serialize, Clone)]
#[serde(rename_all = "camelCase")]
pub struct ImportWriteProgress {
    pub overall: f64,
    pub label: String,
}

pub struct FfmpegTools {
    pub ffmpeg: std::path::PathBuf,
    pub ffprobe: std::path::PathBuf,
}

/// 書き出し中の ffmpeg 子プロセス。キャンセル時に kill する。
pub struct FfmpegChildSlot(pub Mutex<Option<std::process::Child>>);

pub struct FfmpegRunControl<'a> {
    pub cancel: Option<&'a AtomicBool>,
    pub child_slot: Option<&'a FfmpegChildSlot>,
}

/// 0〜100% を 1% 刻みでだけ emit する（飛びを埋める）。
pub fn emit_import_progress_quantized(
    last_percent: &mut i32,
    progress: ImportWriteProgress,
    mut emit: impl FnMut(ImportWriteProgress),
) {
    let target = (progress.overall * 100.0).floor() as i32;
    let target = target.clamp(0, 100);
    for p in (*last_percent + 1)..=target {
        emit(ImportWriteProgress {
            overall: p as f64 / 100.0,
            label: progress.label.clone(),
        });
    }
    *last_percent = (*last_percent).max(target);
}

fn fraction_from_elapsed(elapsed_s: f64, clip_duration_s: f64) -> f64 {
    if clip_duration_s <= 0.0 {
        return 0.0;
    }
    (elapsed_s / clip_duration_s).clamp(0.0, 0.999)
}

fn fraction_to_milli(frac: f64) -> u64 {
    (frac.clamp(0.0, 1.0) * 1000.0) as u64
}

/// ADR 0158: インストーラー同梱の ffmpeg / ffprobe だけを使う。
pub fn bundled_ffmpeg_tools(resource_dir: &Path) -> Result<FfmpegTools, String> {
    let manifest_dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("resources/ffmpeg");
    let candidates = [
        resource_dir.join("ffmpeg"),
        resource_dir.join("resources/ffmpeg"),
        manifest_dir,
    ];
    for dir in candidates {
        let ffmpeg = dir.join("ffmpeg.exe");
        let ffprobe = dir.join("ffprobe.exe");
        if ffmpeg.is_file() && ffprobe.is_file() {
            return Ok(FfmpegTools { ffmpeg, ffprobe });
        }
    }
    Err("同梱の FFmpeg が見つかりません。アプリを入れ直してください。".into())
}

pub fn probe_mp4(path: &str, ffprobe: &Path) -> Result<Mp4Probe, String> {
    let out = Command::new(ffprobe)
        .args([
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,nb_frames,r_frame_rate",
            "-of",
            "json",
            path,
        ])
        .output()
        .map_err(|e| format!("ffprobe を起動できません: {e}"))?;

    if !out.status.success() {
        return Err(format!(
            "ffprobe 失敗: {}",
            String::from_utf8_lossy(&out.stderr)
        ));
    }

    let json: serde_json::Value = serde_json::from_slice(&out.stdout)
        .map_err(|e| format!("ffprobe 出力の解析に失敗: {e}"))?;
    let stream = json
        .pointer("/streams/0")
        .ok_or_else(|| "映像ストリームがありません".to_string())?;

    let width = stream
        .get("width")
        .and_then(|v| v.as_u64())
        .ok_or_else(|| "幅を読めません".to_string())? as u32;
    let height = stream
        .get("height")
        .and_then(|v| v.as_u64())
        .ok_or_else(|| "高さを読めません".to_string())? as u32;

    let nb_frames = stream
        .get("nb_frames")
        .and_then(|v| v.as_str())
        .and_then(|s| s.parse::<u32>().ok());

    let last_frame = if let Some(n) = nb_frames {
        n.saturating_sub(1)
    } else {
        probe_last_frame_by_count(path, ffprobe)?
    };

    let metadata_fps = stream
        .get("r_frame_rate")
        .and_then(|v| v.as_str())
        .and_then(parse_r_frame_rate);

    Ok(Mp4Probe {
        width,
        height,
        last_frame,
        metadata_fps,
    })
}

fn probe_last_frame_by_count(path: &str, ffprobe: &Path) -> Result<u32, String> {
    let out = Command::new(ffprobe)
        .args([
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-count_packets",
            "-show_entries",
            "stream=nb_read_packets",
            "-of",
            "csv=p=0",
            path,
        ])
        .output()
        .map_err(|e| format!("ffprobe を起動できません: {e}"))?;
    if !out.status.success() {
        return Err("フレーム数を読めません".into());
    }
    let text = String::from_utf8_lossy(&out.stdout);
    let count = text
        .trim()
        .parse::<u32>()
        .map_err(|_| "フレーム数の解析に失敗".to_string())?;
    Ok(count.saturating_sub(1))
}

fn parse_r_frame_rate(raw: &str) -> Option<f64> {
    let (num, den) = raw.split_once('/')?;
    let n: f64 = num.parse().ok()?;
    let d: f64 = den.parse().ok()?;
    if d == 0.0 {
        return None;
    }
    let fps = n / d;
    if (fps - 30.0).abs() < 0.05 {
        return Some(30.0);
    }
    if (fps - 60.0).abs() < 0.05 {
        return Some(60.0);
    }
    None
}

fn frame_to_seconds(frame: u32, fps: u32) -> f64 {
    frame as f64 / fps as f64
}

fn import_cancelled(cancel: Option<&AtomicBool>) -> Result<(), String> {
    if cancel.is_some_and(|f| f.load(Ordering::SeqCst)) {
        return Err("取り込みをキャンセルしました".to_string());
    }
    Ok(())
}

fn lock_child_slot(slot: &FfmpegChildSlot) -> Result<std::sync::MutexGuard<'_, Option<std::process::Child>>, String> {
    slot.0
        .lock()
        .map_err(|e: PoisonError<_>| e.to_string())
}

pub fn kill_active_ffmpeg(child_slot: &FfmpegChildSlot) {
    if let Ok(mut guard) = child_slot.0.lock() {
        if let Some(mut child) = guard.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

/// ffmpeg の stderr 行から `time=HH:MM:SS.xx` を秒に変換する。
pub fn parse_ffmpeg_stderr_time_seconds(line: &str) -> Option<f64> {
    let idx = line.find("time=")?;
    let rest = &line[idx + 5..];
    let end = rest
        .find(|c: char| c.is_whitespace())
        .unwrap_or(rest.len());
    parse_hms_time_seconds(rest[..end].trim())
}

fn parse_hms_time_seconds(raw: &str) -> Option<f64> {
    let (hms, frac) = match raw.split_once('.') {
        Some((hms, frac)) => (hms, frac.parse::<f64>().ok()? / 10f64.powi(frac.len() as i32)),
        None => (raw, 0.0),
    };
    let mut parts = hms.split(':');
    let hours: f64 = parts.next()?.parse().ok()?;
    let mins: f64 = parts.next()?.parse().ok()?;
    let secs: f64 = parts.next()?.parse().ok()?;
    if parts.next().is_some() {
        return None;
    }
    Some(hours * 3600.0 + mins * 60.0 + secs + frac)
}

fn consume_stderr_into_progress(
    reader: BufReader<std::process::ChildStderr>,
    clip_duration_s: f64,
    progress_milli: Arc<AtomicU64>,
    stderr_done: Arc<AtomicBool>,
) {
    for line in reader.lines() {
        if let Ok(line) = line {
            if let Some(t) = parse_ffmpeg_stderr_time_seconds(&line) {
                if clip_duration_s > 0.0 {
                    let frac = (t / clip_duration_s).clamp(0.0, 1.0);
                    progress_milli.fetch_max(fraction_to_milli(frac), Ordering::Relaxed);
                }
            }
        }
    }
    stderr_done.store(true, Ordering::SeqCst);
}

fn poll_ffmpeg_progress(
    control: &FfmpegRunControl<'_>,
    clip_duration_s: f64,
    progress_milli: &AtomicU64,
    stderr_done: &AtomicBool,
    started: Instant,
    mut on_step_fraction: impl FnMut(f64),
) -> Result<(), String> {
    while !stderr_done.load(Ordering::SeqCst) {
        import_cancelled(control.cancel)?;
        if clip_duration_s > 0.0 {
            let est = fraction_from_elapsed(started.elapsed().as_secs_f64(), clip_duration_s);
            progress_milli.fetch_max(fraction_to_milli(est), Ordering::Relaxed);
        }
        let frac = progress_milli.load(Ordering::Relaxed) as f64 / 1000.0;
        on_step_fraction(frac);
        std::thread::sleep(Duration::from_millis(100));
    }
    Ok(())
}

fn wait_ffmpeg_exit(
    control: &FfmpegRunControl<'_>,
    mut wait: impl FnMut() -> Result<std::process::ExitStatus, String>,
    mut on_step_fraction: impl FnMut(f64),
) -> Result<(), String> {
    import_cancelled(control.cancel)?;
    let status = wait()?;
    if control.cancel.is_some_and(|f| f.load(Ordering::SeqCst)) {
        return Err("取り込みをキャンセルしました".to_string());
    }
    if status.success() {
        on_step_fraction(1.0);
        Ok(())
    } else {
        Err("ffmpeg が失敗しました".into())
    }
}

fn run_ffmpeg(
    ffmpeg: &Path,
    args: &[&str],
    control: &FfmpegRunControl<'_>,
    clip_duration_s: f64,
    mut on_step_fraction: impl FnMut(f64),
) -> Result<(), String> {
    import_cancelled(control.cancel)?;

    let mut child = Command::new(ffmpeg)
        .args(args)
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("ffmpeg を起動できません: {e}"))?;

    let stderr = child
        .stderr
        .take()
        .ok_or_else(|| "ffmpeg の stderr を開けません".to_string())?;

    let progress_milli = Arc::new(AtomicU64::new(0));
    let stderr_done = Arc::new(AtomicBool::new(false));
    let started = Instant::now();

    if let Some(slot) = control.child_slot {
        let mut guard = lock_child_slot(slot)?;
        *guard = Some(child);
        drop(guard);

        let slot = control.child_slot.unwrap();
        let pm = progress_milli.clone();
        let done = stderr_done.clone();
        std::thread::scope(|s| {
            s.spawn(move || {
                consume_stderr_into_progress(BufReader::new(stderr), clip_duration_s, pm, done);
            });
            poll_ffmpeg_progress(
                control,
                clip_duration_s,
                &progress_milli,
                &stderr_done,
                started,
                &mut on_step_fraction,
            )
        })?;

        import_cancelled(control.cancel)?;

        let mut guard = lock_child_slot(slot)?;
        let mut child = guard
            .take()
            .ok_or_else(|| "ffmpeg プロセスがありません".to_string())?;
        drop(guard);

        wait_ffmpeg_exit(control, || {
            child
                .wait()
                .map_err(|e| format!("ffmpeg の終了待ちに失敗: {e}"))
        }, on_step_fraction)
    } else {
        std::thread::scope(|s| {
            s.spawn({
                let pm = progress_milli.clone();
                let done = stderr_done.clone();
                move || {
                    consume_stderr_into_progress(BufReader::new(stderr), clip_duration_s, pm, done);
                }
            });
            poll_ffmpeg_progress(
                control,
                clip_duration_s,
                &progress_milli,
                &stderr_done,
                started,
                &mut on_step_fraction,
            )
        })?;
        wait_ffmpeg_exit(control, || {
            child
                .wait()
                .map_err(|e| format!("ffmpeg の終了待ちに失敗: {e}"))
        }, on_step_fraction)
    }
}

fn remove_dir_all_if_exists(path: &Path) {
    let _ = std::fs::remove_dir_all(path);
}

pub fn write_separate_import(
    dest: &Path,
    overhead_src: &str,
    side_src: &str,
    start_frame: u32,
    end_frame: u32,
    fps: u32,
    ffmpeg: &Path,
    control: FfmpegRunControl<'_>,
    mut on_progress: impl FnMut(ImportWriteProgress),
) -> Result<(), String> {
    std::fs::create_dir_all(dest).map_err(|e| e.to_string())?;
    let start_s = frame_to_seconds(start_frame, fps);
    let end_s = frame_to_seconds(end_frame + 1, fps);
    let duration = end_s - start_s;

    let overhead_out = dest.join("overhead.mp4");
    let side_out = dest.join("side.mp4");

    on_progress(ImportWriteProgress {
        overall: 0.0,
        label: "見下ろし".into(),
    });

    import_cancelled(control.cancel)?;
    run_ffmpeg(
        ffmpeg,
        &[
            "-y",
            "-ss",
            &format!("{start_s}"),
            "-i",
            overhead_src,
            "-t",
            &format!("{duration}"),
            "-c",
            "copy",
            overhead_out.to_str().unwrap(),
        ],
        &control,
        duration,
        |step| {
            on_progress(ImportWriteProgress {
                overall: step * 0.5,
                label: "見下ろし".into(),
            });
        },
    )?;

    on_progress(ImportWriteProgress {
        overall: 0.5,
        label: "横".into(),
    });

    import_cancelled(control.cancel)?;
    run_ffmpeg(
        ffmpeg,
        &[
            "-y",
            "-ss",
            &format!("{start_s}"),
            "-i",
            side_src,
            "-t",
            &format!("{duration}"),
            "-c",
            "copy",
            side_out.to_str().unwrap(),
        ],
        &control,
        duration,
        |step| {
            on_progress(ImportWriteProgress {
                overall: 0.5 + step * 0.5,
                label: "横".into(),
            });
        },
    )?;

    on_progress(ImportWriteProgress {
        overall: 1.0,
        label: "完了".into(),
    });

    Ok(())
}

pub fn write_parallel_import(
    dest: &Path,
    parallel_src: &str,
    start_frame: u32,
    end_frame: u32,
    fps: u32,
    half_width: u32,
    ffmpeg: &Path,
    control: FfmpegRunControl<'_>,
    mut on_progress: impl FnMut(ImportWriteProgress),
) -> Result<(), String> {
    std::fs::create_dir_all(dest).map_err(|e| e.to_string())?;
    let start_s = frame_to_seconds(start_frame, fps);
    let end_s = frame_to_seconds(end_frame + 1, fps);
    let duration = end_s - start_s;

    let overhead_out = dest.join("overhead.mp4");
    let side_out = dest.join("side.mp4");

    on_progress(ImportWriteProgress {
        overall: 0.0,
        label: "見下ろし".into(),
    });

    import_cancelled(control.cancel)?;
    run_ffmpeg(
        ffmpeg,
        &[
            "-y",
            "-ss",
            &format!("{start_s}"),
            "-i",
            parallel_src,
            "-t",
            &format!("{duration}"),
            "-vf",
            &format!("crop={half_width}:ih:0:0"),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            overhead_out.to_str().unwrap(),
        ],
        &control,
        duration,
        |step| {
            on_progress(ImportWriteProgress {
                overall: step * 0.5,
                label: "見下ろし".into(),
            });
        },
    )?;

    on_progress(ImportWriteProgress {
        overall: 0.5,
        label: "横".into(),
    });

    import_cancelled(control.cancel)?;
    run_ffmpeg(
        ffmpeg,
        &[
            "-y",
            "-ss",
            &format!("{start_s}"),
            "-i",
            parallel_src,
            "-t",
            &format!("{duration}"),
            "-vf",
            &format!("crop={half_width}:ih:{half_width}:0"),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            side_out.to_str().unwrap(),
        ],
        &control,
        duration,
        |step| {
            on_progress(ImportWriteProgress {
                overall: 0.5 + step * 0.5,
                label: "横".into(),
            });
        },
    )?;

    on_progress(ImportWriteProgress {
        overall: 1.0,
        label: "完了".into(),
    });

    Ok(())
}

pub fn rollback_import_dir(dest: &Path) {
    remove_dir_all_if_exists(dest);
}

fn base64_encode(data: &[u8]) -> String {
    const TABLE: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity((data.len() + 2) / 3 * 4);
    let mut i = 0;
    while i + 3 <= data.len() {
        let n = ((data[i] as u32) << 16) | ((data[i + 1] as u32) << 8) | data[i + 2] as u32;
        out.push(TABLE[((n >> 18) & 63) as usize] as char);
        out.push(TABLE[((n >> 12) & 63) as usize] as char);
        out.push(TABLE[((n >> 6) & 63) as usize] as char);
        out.push(TABLE[(n & 63) as usize] as char);
        i += 3;
    }
    if i < data.len() {
        let rem = data.len() - i;
        let n = if rem == 1 {
            (data[i] as u32) << 16
        } else {
            ((data[i] as u32) << 16) | ((data[i + 1] as u32) << 8)
        };
        out.push(TABLE[((n >> 18) & 63) as usize] as char);
        out.push(TABLE[((n >> 12) & 63) as usize] as char);
        if rem == 2 {
            out.push(TABLE[((n >> 6) & 63) as usize] as char);
            out.push('=');
        } else {
            out.push('=');
            out.push('=');
        }
    }
    out
}

/// 横映像から 1 秒 1 枚、スコア帯を 200×32 BGR で取り出す。
pub fn extract_scoreboard_crops(
    ffmpeg: &Path,
    video: &str,
    scale: u32,
) -> Result<String, String> {
    let scale = scale.max(1);
    let filter = format!(
        "fps=1,crop={w}:{h}:{x}:{y},scale=200:32:flags=neighbor",
        w = 200 * scale,
        h = 32 * scale,
        x = 920 * scale,
        y = 486 * scale,
    );
    let output = Command::new(ffmpeg)
        .args([
            "-v",
            "error",
            "-i",
            video,
            "-vf",
            &filter,
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "pipe:1",
        ])
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .output()
        .map_err(|e| format!("ffmpeg を起動できません: {e}"))?;
    if !output.status.success() {
        let err = String::from_utf8_lossy(&output.stderr);
        return Err(format!("スコア帯の取り出しに失敗しました: {err}"));
    }
    Ok(base64_encode(&output.stdout))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_ffmpeg_time_from_stderr_line() {
        let line = "frame=  100 fps=30 q=-1.0 size=    1024kB time=00:01:23.45 bitrate= 500.0kbits/s";
        let secs = parse_ffmpeg_stderr_time_seconds(line).unwrap();
        assert!((secs - 83.45).abs() < 0.01);
    }

    #[test]
    fn parses_hms_with_hours() {
        assert!((parse_hms_time_seconds("00:01:30.5").unwrap() - 90.5).abs() < 0.01);
    }

    #[test]
    fn quantize_progress_fills_one_percent_steps() {
        let mut last = -1;
        let mut emitted: Vec<i32> = Vec::new();
        emit_import_progress_quantized(
            &mut last,
            ImportWriteProgress {
                overall: 0.03,
                label: "見下ろし".into(),
            },
            |p| emitted.push((p.overall * 100.0).round() as i32),
        );
        assert_eq!(emitted, vec![0, 1, 2, 3]);
        emit_import_progress_quantized(
            &mut last,
            ImportWriteProgress {
                overall: 0.06,
                label: "見下ろし".into(),
            },
            |p| emitted.push((p.overall * 100.0).round() as i32),
        );
        assert_eq!(emitted, vec![0, 1, 2, 3, 4, 5, 6]);
    }
}
