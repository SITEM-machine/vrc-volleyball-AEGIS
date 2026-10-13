use serde::Serialize;
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};

#[derive(Serialize, Clone)]
#[serde(rename_all = "camelCase")]
pub struct Mp4Probe {
    pub width: u32,
    pub height: u32,
    pub last_frame: u32,
    pub metadata_fps: Option<f64>,
}

fn ffprobe_path() -> &'static str {
    "ffprobe"
}

fn ffmpeg_path() -> &'static str {
    "ffmpeg"
}

pub fn probe_mp4(path: &str) -> Result<Mp4Probe, String> {
    let out = Command::new(ffprobe_path())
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
        probe_last_frame_by_count(path)?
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

fn probe_last_frame_by_count(path: &str) -> Result<u32, String> {
    let out = Command::new(ffprobe_path())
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

fn run_ffmpeg(args: &[&str]) -> Result<(), String> {
    let status = Command::new(ffmpeg_path())
        .args(args)
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .status()
        .map_err(|e| format!("ffmpeg を起動できません: {e}"))?;
    if status.success() {
        Ok(())
    } else {
        Err("ffmpeg が失敗しました".into())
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
    cancel: Option<&AtomicBool>,
) -> Result<(), String> {
    std::fs::create_dir_all(dest).map_err(|e| e.to_string())?;
    let start_s = frame_to_seconds(start_frame, fps);
    let end_s = frame_to_seconds(end_frame + 1, fps);
    let duration = end_s - start_s;

    let overhead_out = dest.join("overhead.mp4");
    let side_out = dest.join("side.mp4");

    import_cancelled(cancel)?;
    run_ffmpeg(&[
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
    ])?;

    import_cancelled(cancel)?;
    run_ffmpeg(&[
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
    ])?;

    Ok(())
}

pub fn write_parallel_import(
    dest: &Path,
    parallel_src: &str,
    start_frame: u32,
    end_frame: u32,
    fps: u32,
    half_width: u32,
    cancel: Option<&AtomicBool>,
) -> Result<(), String> {
    std::fs::create_dir_all(dest).map_err(|e| e.to_string())?;
    let start_s = frame_to_seconds(start_frame, fps);
    let end_s = frame_to_seconds(end_frame + 1, fps);
    let duration = end_s - start_s;

    let overhead_out = dest.join("overhead.mp4");
    let side_out = dest.join("side.mp4");

    import_cancelled(cancel)?;
    run_ffmpeg(&[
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
    ])?;

    import_cancelled(cancel)?;
    run_ffmpeg(&[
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
    ])?;

    Ok(())
}

pub fn rollback_import_dir(dest: &Path) {
    remove_dir_all_if_exists(dest);
}
