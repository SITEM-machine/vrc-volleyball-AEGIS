use std::fs;
use std::path::PathBuf;
use tauri::Manager;

#[tauri::command]
fn matches_parent_dir(app: tauri::AppHandle) -> Result<String, String> {
    let dir = app
        .path()
        .app_local_data_dir()
        .map_err(|e| e.to_string())?;
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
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
    fs::create_dir_all(&matches).map_err(|e| e.to_string())?;
    Ok(matches.to_string_lossy().into_owned())
}

#[tauri::command]
fn import_match_videos(
    matches_root: String,
    folder_name: String,
    overhead_src: String,
    side_src: String,
) -> Result<String, String> {
    let dest = PathBuf::from(&matches_root).join(&folder_name);
    if dest.exists() {
        return Err("同名の試合フォルダが既にあります".into());
    }
    fs::create_dir_all(&dest).map_err(|e| e.to_string())?;
    fs::copy(&overhead_src, dest.join("overhead.mp4")).map_err(|e| e.to_string())?;
    fs::copy(&side_src, dest.join("side.mp4")).map_err(|e| e.to_string())?;
    Ok(dest.to_string_lossy().into_owned())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_fs::init())
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            matches_parent_dir,
            app_settings_dir,
            ensure_matches_root,
            import_match_videos
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
