mod video;

use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use tauri::Manager;

use video::{
    bundled_ffmpeg_tools, probe_mp4, rollback_import_dir, write_parallel_import,
    write_separate_import, FfmpegTools, Mp4Probe,
};

struct ImportCancel(Mutex<Option<Arc<AtomicBool>>>);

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
    let flag = Arc::new(AtomicBool::new(false));
    if let Some(state) = app.try_state::<ImportCancel>() {
        *state.0.lock().unwrap() = Some(flag);
    }
}

#[tauri::command]
fn cancel_import_write(app: tauri::AppHandle) {
    if let Some(state) = app.try_state::<ImportCancel>() {
        if let Some(flag) = state.0.lock().unwrap().as_ref() {
            flag.store(true, Ordering::SeqCst);
        }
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

#[tauri::command]
fn import_match_videos(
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
    let cancel_flag = app
        .try_state::<ImportCancel>()
        .and_then(|s| s.0.lock().ok().and_then(|g| g.clone()));

    let dest = PathBuf::from(&matches_root).join(&folder_name);
    if !dest.exists() {
        return Err("試合フォルダがありません".into());
    }

    let cancel_ref = cancel_flag.as_deref();

    let check_cancel = || -> Result<(), String> {
        if let Some(flag) = &cancel_flag {
            if flag.load(Ordering::SeqCst) {
                rollback_import_dir(&dest);
                return Err("取り込みをキャンセルしました".to_string());
            }
        }
        Ok(())
    };

    check_cancel()?;

    let tools = ffmpeg_tools(&app)?;

    let result = match mode.as_str() {
        "parallel" => {
            let src = parallel_src.ok_or_else(|| "並列元がありません".to_string())?;
            let hw = half_width.ok_or_else(|| "分割幅がありません".to_string())?;
            write_parallel_import(
                &dest,
                &src,
                start_frame,
                end_frame,
                fps,
                hw,
                &tools.ffmpeg,
                cancel_ref,
            )
        }
        "separate" => {
            let oh = overhead_src.ok_or_else(|| "見下ろしがありません".to_string())?;
            let sd = side_src.ok_or_else(|| "横がありません".to_string())?;
            write_separate_import(
                &dest,
                &oh,
                &sd,
                start_frame,
                end_frame,
                fps,
                &tools.ffmpeg,
                cancel_ref,
            )
        }
        _ => Err("不明な取り込みモード".into()),
    };

    if let Err(e) = result {
        rollback_import_dir(&dest);
        return Err(e);
    }

    check_cancel()?;
    Ok(dest.to_string_lossy().into_owned())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .manage(ImportCancel(Mutex::new(None)))
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_fs::init())
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            matches_parent_dir,
            app_settings_dir,
            ensure_matches_root,
            probe_mp4_video,
            allow_preview_video_path,
            begin_import_write,
            cancel_import_write,
            prepare_import_dir,
            rollback_import_folder,
            import_match_videos
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
