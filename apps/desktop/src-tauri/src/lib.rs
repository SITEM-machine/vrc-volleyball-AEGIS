use std::fs;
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

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_fs::init())
        .invoke_handler(tauri::generate_handler![
            matches_parent_dir,
            app_settings_dir,
            ensure_matches_root
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
