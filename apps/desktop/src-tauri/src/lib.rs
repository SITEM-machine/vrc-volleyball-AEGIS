mod video;

use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use tauri::{Emitter, Manager};

use video::{
    bundled_ffmpeg_tools, emit_import_progress_quantized, extract_scoreboard_crops,
    kill_active_ffmpeg, probe_mp4,
    rollback_import_dir, write_parallel_import, write_separate_import, FfmpegChildSlot,
    FfmpegRunControl, FfmpegTools, ImportWriteProgress, Mp4Probe,
};

struct ImportWriteSession {
    cancel: Arc<AtomicBool>,
    child_slot: Arc<FfmpegChildSlot>,
}

#[tauri::command]
fn matches_parent_dir(app: tauri::AppHandle) -> Result<String, String> {
    let dir = app
        .path()
        .app_local_data_dir()
        .map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    Ok(dir.to_string_lossy().into_owned())
}

#[tauri::command]
fn app_settings_dir(app: tauri::AppHandle) -> Result<String, String> {
    matches_parent_dir(app)
}

#[tauri::command]
fn ensure_matches_root(app: tauri::AppHandle) -> Result<String, String> {
    let parent = matches_parent_dir(app.clone())?;
    let matches = std::path::PathBuf::from(&parent).join("matches");
    std::fs::create_dir_all(&matches).map_err(|e| e.to_string())?;
    Ok(matches.to_string_lossy().into_owned())
}

fn ffmpeg_tools(app: &tauri::AppHandle) -> Result<FfmpegTools, String> {
    let resource_dir = app.path().resource_dir().map_err(|e| e.to_string())?;
    bundled_ffmpeg_tools(&resource_dir)
}

#[tauri::command]
fn extract_scoreboard_crops_b64(
    app: tauri::AppHandle,
    path: String,
    scale: u32,
) -> Result<String, String> {
    let tools = ffmpeg_tools(&app)?;
    extract_scoreboard_crops(&tools.ffmpeg, &path, scale)
}

#[tauri::command]
fn probe_mp4_video(app: tauri::AppHandle, path: String) -> Result<Mp4Probe, String> {
    let tools = ffmpeg_tools(&app)?;
    probe_mp4(&path, &tools.ffprobe)
}

/// 取り込みプレビュー用に、ユーザーが選んだ mp4 を asset プロトコルで読めるようにする。
#[tauri::command]
fn allow_preview_video_path(app: tauri::AppHandle, path: String) -> Result<(), String> {
    app.asset_protocol_scope()
        .allow_file(std::path::Path::new(&path))
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn begin_import_write(app: tauri::AppHandle) {
    if let Some(state) = app.try_state::<ImportWriteSession>() {
        state.cancel.store(false, Ordering::SeqCst);
        kill_active_ffmpeg(&state.child_slot);
    }
}

#[tauri::command]
fn cancel_import_write(app: tauri::AppHandle) {
    if let Some(state) = app.try_state::<ImportWriteSession>() {
        state.cancel.store(true, Ordering::SeqCst);
        kill_active_ffmpeg(&state.child_slot);
    }
}

#[tauri::command]
fn prepare_import_dir(matches_root: String, folder_name: String) -> Result<String, String> {
    let dest = PathBuf::from(&matches_root).join(&folder_name);
    if dest.exists() {
        return Err("同名の試合フォルダが既にあります".into());
    }
    std::fs::create_dir_all(&dest).map_err(|e| e.to_string())?;
    Ok(dest.to_string_lossy().into_owned())
}

#[tauri::command]
fn rollback_import_folder(folder_path: String) {
    rollback_import_dir(&PathBuf::from(folder_path));
}

/// ADR 0054, 0055: matches 配下の試合フォルダのみ削除
#[tauri::command]
fn delete_match_folder(app: tauri::AppHandle, folder_path: String) -> Result<(), String> {
    let matches_root = {
        let parent = matches_parent_dir(app.clone())?;
        PathBuf::from(parent).join("matches")
    };
    let folder = PathBuf::from(&folder_path);
    let folder_canon = folder
        .canonicalize()
        .map_err(|e| format!("フォルダを確認できません: {e}"))?;
    let root_canon = matches_root
        .canonicalize()
        .map_err(|e| format!("試合フォルダの親を確認できません: {e}"))?;
    if !folder_canon.starts_with(&root_canon) {
        return Err("試合フォルダの場所が不正です".into());
    }
    if !folder_canon.is_dir() {
        return Err("試合フォルダがありません".into());
    }
    std::fs::remove_dir_all(&folder_canon).map_err(|e| {
        format!(
            "フォルダを削除できませんでした（{}）: {e}",
            folder_canon.to_string_lossy()
        )
    })
}

#[tauri::command]
async fn import_match_videos(
    app: tauri::AppHandle,
    matches_root: String,
    folder_name: String,
    mode: String,
    parallel_src: Option<String>,
    overhead_src: Option<String>,
    side_src: Option<String>,
    start_frame: u32,
    end_frame: u32,
    fps: u32,
    half_width: Option<u32>,
) -> Result<String, String> {
    let dest = PathBuf::from(&matches_root).join(&folder_name);
    if !dest.exists() {
        return Err("試合フォルダがありません".into());
    }

    let cancel = app
        .try_state::<ImportWriteSession>()
        .map(|s| s.cancel.clone())
        .ok_or_else(|| "書き出しセッションがありません".to_string())?;
    let child_slot = app
        .try_state::<ImportWriteSession>()
        .map(|s| s.child_slot.clone())
        .ok_or_else(|| "書き出しセッションがありません".to_string())?;

    let tools = ffmpeg_tools(&app)?;

    let app_for_progress = app.clone();
    let dest_for_rollback = dest.clone();
    let mode_owned = mode.clone();

    let result = tauri::async_runtime::spawn_blocking(move || {
        let control = FfmpegRunControl {
            cancel: Some(cancel.as_ref()),
            child_slot: Some(child_slot.as_ref()),
        };

        let mut last_emitted_percent = -1;
        let mut emit = |progress: ImportWriteProgress| {
            emit_import_progress_quantized(&mut last_emitted_percent, progress, |p| {
                let _ = app_for_progress.emit("import-write-progress", p);
            });
        };

        let check_cancel = || -> Result<(), String> {
            if cancel.load(Ordering::SeqCst) {
                rollback_import_dir(&dest_for_rollback);
                return Err("取り込みをキャンセルしました".to_string());
            }
            Ok(())
        };

        check_cancel()?;

        let write_result = match mode_owned.as_str() {
            "parallel" => {
                let src = parallel_src.ok_or_else(|| "並列元がありません".to_string())?;
                let hw = half_width.ok_or_else(|| "分割幅がありません".to_string())?;
                write_parallel_import(
                    &dest_for_rollback,
                    &src,
                    start_frame,
                    end_frame,
                    fps,
                    hw,
                    &tools.ffmpeg,
                    control,
                    |p| emit(p),
                )
            }
            "separate" => {
                let oh = overhead_src.ok_or_else(|| "見下ろしがありません".to_string())?;
                let sd = side_src.ok_or_else(|| "横がありません".to_string())?;
                write_separate_import(
                    &dest_for_rollback,
                    &oh,
                    &sd,
                    start_frame,
                    end_frame,
                    fps,
                    &tools.ffmpeg,
                    control,
                    |p| emit(p),
                )
            }
            _ => Err("不明な取り込みモード".into()),
        };

        if let Err(e) = write_result {
            rollback_import_dir(&dest_for_rollback);
            return Err(e);
        }

        check_cancel()?;
        Ok(dest_for_rollback.to_string_lossy().into_owned())
    })
    .await
    .map_err(|e| format!("書き出しタスクの実行に失敗: {e}"))?;

    result
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .manage(ImportWriteSession {
            cancel: Arc::new(AtomicBool::new(false)),
            child_slot: Arc::new(FfmpegChildSlot(Mutex::new(None))),
        })
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_fs::init())
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            matches_parent_dir,
            app_settings_dir,
            ensure_matches_root,
            probe_mp4_video,
            extract_scoreboard_crops_b64,
            allow_preview_video_path,
            begin_import_write,
            cancel_import_write,
            prepare_import_dir,
            rollback_import_folder,
            delete_match_folder,
            import_match_videos
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
